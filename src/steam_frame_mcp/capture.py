"""Screen capture via gamescopectl, with xwd fallback and a tiny PNG writer."""

from __future__ import annotations

import base64
import os
import struct
import time
import zlib
from pathlib import Path

from steam_frame_mcp.runtime import run_cmd, which, xdg_runtime_dir


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def write_png_rgba(path: Path, width: int, height: int, rgba: bytes) -> None:
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", ihdr)
    png += _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += _png_chunk(b"IEND", b"")
    path.write_bytes(png)


def xwd_to_png(xwd_path: Path, png_path: Path) -> None:
    data = xwd_path.read_bytes()
    if len(data) < 100:
        raise ValueError("xwd too small")
    header_size = struct.unpack(">I", data[0:4])[0]
    width = struct.unpack(">I", data[16:20])[0]
    height = struct.unpack(">I", data[20:24])[0]
    bits_per_pixel = struct.unpack(">I", data[44:48])[0]
    bytes_per_line = struct.unpack(">I", data[48:52])[0]
    ncolors = struct.unpack(">I", data[76:80])[0]
    offset = header_size + ncolors * 12
    pixels = data[offset:]
    rgba = bytearray(width * height * 4)
    bpp = max(1, bits_per_pixel // 8)
    for y in range(height):
        row = pixels[y * bytes_per_line : (y + 1) * bytes_per_line]
        for x in range(width):
            src = x * bpp
            dst = (y * width + x) * 4
            if bpp >= 3:
                b, g, r = row[src], row[src + 1], row[src + 2]
                a = row[src + 3] if bpp >= 4 else 255
            else:
                v = row[src] if src < len(row) else 0
                r = g = b = v
                a = 255
            rgba[dst : dst + 4] = bytes((r, g, b, a))
    write_png_rgba(png_path, width, height, bytes(rgba))


def default_capture_path() -> Path:
    folder = xdg_runtime_dir() / "steam-frame-mcp"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "capture.png"


def wait_for_png(
    path: Path,
    timeout_s: float = 3.0,
    interval_s: float = 0.1,
) -> bool:
    """Poll until a PNG exists and has a stable non-empty size (gamescopectl writes async)."""
    deadline = time.time() + timeout_s
    last_size = -1
    while time.time() < deadline:
        try:
            size = path.stat().st_size if path.exists() else 0
        except OSError:
            size = 0
        if size > 0 and size == last_size:
            return True
        last_size = size
        time.sleep(interval_s)
    try:
        return path.exists() and path.stat().st_size > 0
    except OSError:
        return False


def capture_screen(
    path: str | None = None, include_base64: bool = False
) -> dict[str, object]:
    out = Path(path) if path else default_capture_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    gamescope = which("gamescopectl")
    method = None
    notes: list[str] = []
    if gamescope:
        env = os.environ.copy()
        env.setdefault("WAYLAND_DISPLAY", "gamescope-0")
        proc = run_cmd([gamescope, "screenshot", str(out)], timeout_s=10.0, env=env)
        if proc.returncode == 0 and wait_for_png(out):
            method = "gamescopectl"
        else:
            notes.append(proc.stderr.strip() or "gamescopectl screenshot failed")
    if method is None:
        xwd = which("xwd")
        if not xwd:
            return {
                "ok": False,
                "path": str(out),
                "method": None,
                "notes": notes + ["neither gamescopectl nor xwd is available"],
            }
        xwd_path = out.with_suffix(".xwd")
        proc = run_cmd(
            [xwd, "-root", "-out", str(xwd_path)],
            timeout_s=10.0,
            env={"DISPLAY": ":0"},
        )
        if proc.returncode != 0 or not xwd_path.exists():
            return {
                "ok": False,
                "path": str(out),
                "method": None,
                "notes": notes + [proc.stderr.strip() or "xwd failed"],
            }
        xwd_to_png(xwd_path, out)
        method = "xwd"
    payload: dict[str, object] = {
        "ok": True,
        "path": str(out),
        "method": method,
        "notes": notes,
    }
    if include_base64 and out.exists():
        payload["image_base64"] = base64.b64encode(out.read_bytes()).decode("ascii")
        payload["mime_type"] = "image/png"
    return payload
