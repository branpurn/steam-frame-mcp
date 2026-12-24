"""Screen capture via gamescopectl, with xwd fallback and a tiny PNG writer."""

from __future__ import annotations

import asyncio
import base64
import os
import struct
import time
import zlib
from pathlib import Path
from typing import Any

from steam_frame_mcp.runtime import run_cmd, which, xdg_runtime_dir


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def read_png_rgba(path: Path) -> tuple[int, int, bytes]:
    """Decode an 8-bit non-interlaced RGB/RGBA/gray PNG into packed RGBA."""
    data = Path(path).read_bytes()
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a png")
    pos = 8
    width = height = bit_depth = color_type = interlace = None
    idat = bytearray()
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filter, interlace = struct.unpack(
                ">IIBBBBB", chunk[:13]
            )
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    if width is None or height is None or bit_depth != 8 or interlace:
        raise ValueError("unsupported png")
    if color_type not in (0, 2, 4, 6):
        raise ValueError("unsupported png color type")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    expected = height * (stride + 1)
    if len(raw) < expected:
        raise ValueError("truncated png idat")

    def _paeth(a: int, b: int, c: int) -> int:
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        if pa <= pb and pa <= pc:
            return a
        if pb <= pc:
            return b
        return c

    rows: list[bytearray] = []
    offset = 0
    prev = bytearray(stride)
    for _ in range(height):
        ftype = raw[offset]
        filt = bytearray(raw[offset + 1 : offset + 1 + stride])
        offset += stride + 1
        recon = bytearray(stride)
        for i, val in enumerate(filt):
            a = recon[i - channels] if i >= channels else 0
            b = prev[i]
            c = prev[i - channels] if i >= channels else 0
            if ftype == 0:
                recon[i] = val
            elif ftype == 1:
                recon[i] = (val + a) & 255
            elif ftype == 2:
                recon[i] = (val + b) & 255
            elif ftype == 3:
                recon[i] = (val + ((a + b) // 2)) & 255
            elif ftype == 4:
                recon[i] = (val + _paeth(a, b, c)) & 255
            else:
                raise ValueError("unsupported png filter")
        rows.append(recon)
        prev = recon

    rgba = bytearray(width * height * 4)
    for y, row in enumerate(rows):
        for x in range(width):
            src = x * channels
            dst = (y * width + x) * 4
            if color_type == 6:
                rgba[dst : dst + 4] = row[src : src + 4]
            elif color_type == 2:
                rgba[dst : dst + 3] = row[src : src + 3]
                rgba[dst + 3] = 255
            elif color_type == 0:
                rgba[dst : dst + 3] = bytes((row[src], row[src], row[src]))
                rgba[dst + 3] = 255
            else:
                rgba[dst : dst + 3] = bytes((row[src], row[src], row[src]))
                rgba[dst + 3] = row[src + 1]
    return width, height, bytes(rgba)


def png_is_blank(path: Path, threshold: int = 10) -> bool:
    """True when the PNG is missing, tiny, or a single flat color (black/navy idle)."""
    try:
        width, height, rgba = read_png_rgba(path)
    except (OSError, ValueError, zlib.error):
        return True
    if width <= 0 or height <= 0:
        return True
    r0, g0, b0 = rgba[0], rgba[1], rgba[2]
    rmin = rmax = r0
    gmin = gmax = g0
    bmin = bmax = b0
    n = width * height
    for i in range(n):
        off = i * 4
        r, g, b = rgba[off], rgba[off + 1], rgba[off + 2]
        if r < rmin:
            rmin = r
        elif r > rmax:
            rmax = r
        if g < gmin:
            gmin = g
        elif g > gmax:
            gmax = g
        if b < bmin:
            bmin = b
        elif b > bmax:
            bmax = b
        if (rmax - rmin) > threshold or (gmax - gmin) > threshold or (bmax - bmin) > threshold:
            return False
    return True


def downscale_rgba(rgba: bytes, width: int, height: int, max_width: int) -> tuple[int, int, bytes]:
    """Box-average downscale when wider than max_width. No-op if max_width <= 0 or already small."""
    if max_width <= 0 or width <= max_width or width <= 0 or height <= 0:
        return width, height, rgba
    new_w = max_width
    new_h = max(1, round(height * max_width / width))
    out = bytearray(new_w * new_h * 4)
    for y in range(new_h):
        y0 = y * height // new_h
        y1 = max(y0 + 1, (y + 1) * height // new_h)
        for x in range(new_w):
            x0 = x * width // new_w
            x1 = max(x0 + 1, (x + 1) * width // new_w)
            rs = gs = bs = ac = count = 0
            for yy in range(y0, y1):
                row = yy * width
                for xx in range(x0, x1):
                    i = (row + xx) * 4
                    rs += rgba[i]
                    gs += rgba[i + 1]
                    bs += rgba[i + 2]
                    ac += rgba[i + 3]
                    count += 1
            dst = (y * new_w + x) * 4
            out[dst] = rs // count
            out[dst + 1] = gs // count
            out[dst + 2] = bs // count
            out[dst + 3] = ac // count
    return new_w, new_h, bytes(out)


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


DEFAULT_V4L2_DEVICE = "/dev/video99"
V4L2_WAKE_FRAMES = 12


def default_fov_path() -> Path:
    folder = xdg_runtime_dir() / "steam-frame-mcp"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "fov.png"


async def capture_v4l2_png(
    video_device: str = DEFAULT_V4L2_DEVICE,
    path: str | Path | None = None,
    frames: int = V4L2_WAKE_FRAMES,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Grab ~10-15 V4L2 frames so steamvr-v4l2cam wakes system.HeadsetView, keep the last."""
    out = Path(path) if path else default_fov_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        return {
            "ok": False,
            "path": str(out),
            "source": "v4l2",
            "method": "v4l2",
            "notes": ["ffmpeg is not available"],
        }
    nframes = max(1, int(frames))
    proc = await asyncio.create_subprocess_exec(
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "v4l2",
        "-i",
        video_device,
        "-frames:v",
        str(nframes),
        "-update",
        "1",
        str(out),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    notes: list[str] = []
    try:
        _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        return {
            "ok": False,
            "path": str(out),
            "source": "v4l2",
            "method": "v4l2",
            "notes": ["ffmpeg v4l2 capture timed out"],
        }
    err_text = (stderr or b"").decode("utf-8", "replace").strip()
    if err_text:
        notes.append(err_text)
    if proc.returncode != 0 or not out.exists() or out.stat().st_size <= 0:
        notes.append("ffmpeg v4l2 capture failed")
        return {
            "ok": False,
            "path": str(out),
            "source": "v4l2",
            "method": "v4l2",
            "notes": notes,
        }
    if png_is_blank(out):
        notes.append("v4l2 frame is blank")
        return {
            "ok": False,
            "path": str(out),
            "source": "v4l2",
            "method": "v4l2",
            "notes": notes,
            "non_blank": False,
        }
    return {
        "ok": True,
        "path": str(out),
        "source": "v4l2",
        "method": "v4l2",
        "notes": notes,
        "non_blank": True,
    }
