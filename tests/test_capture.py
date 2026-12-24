import subprocess
import threading
import time
from pathlib import Path

from steam_frame_mcp.capture import (
    capture_screen,
    downscale_rgba,
    png_is_blank,
    read_png_rgba,
    wait_for_png,
    write_png_rgba,
)


def test_wait_for_png_polls_until_async_write(tmp_path: Path) -> None:
    path = tmp_path / "shot.png"

    def writer() -> None:
        time.sleep(0.2)
        path.write_bytes(b"\x89PNG\r\n" + b"x" * 32)

    threading.Thread(target=writer, daemon=True).start()
    assert wait_for_png(path, timeout_s=2.0, interval_s=0.05) is True


def test_wait_for_png_times_out_when_missing(tmp_path: Path) -> None:
    assert wait_for_png(tmp_path / "missing.png", timeout_s=0.2, interval_s=0.05) is False


def test_capture_screen_waits_for_async_png(monkeypatch, tmp_path: Path) -> None:
    out = tmp_path / "capture.png"

    def fake_which(name: str) -> str | None:
        if name == "gamescopectl":
            return "/usr/bin/gamescopectl"
        return None

    def fake_run(args, timeout_s=5.0, env=None, input_bytes=None):
        def writer() -> None:
            time.sleep(0.2)
            out.write_bytes(b"\x89PNG" + b"12345")

        threading.Thread(target=writer, daemon=True).start()
        return subprocess.CompletedProcess(list(args), 0, "", "")

    monkeypatch.setattr("steam_frame_mcp.capture.which", fake_which)
    monkeypatch.setattr("steam_frame_mcp.capture.run_cmd", fake_run)
    result = capture_screen(str(out))
    assert result["ok"] is True
    assert result["method"] == "gamescopectl"
    assert Path(str(result["path"])).exists()


def test_capture_screen_falls_back_when_png_never_appears(monkeypatch, tmp_path: Path) -> None:
    out = tmp_path / "capture.png"

    def fake_which(name: str) -> str | None:
        if name == "gamescopectl":
            return "/usr/bin/gamescopectl"
        return None

    def fake_run(args, timeout_s=5.0, env=None, input_bytes=None):
        return subprocess.CompletedProcess(list(args), 0, "", "")

    monkeypatch.setattr("steam_frame_mcp.capture.which", fake_which)
    monkeypatch.setattr("steam_frame_mcp.capture.run_cmd", fake_run)
    monkeypatch.setattr(
        "steam_frame_mcp.capture.wait_for_png", lambda *_args, **_kwargs: False
    )
    result = capture_screen(str(out))
    assert result["ok"] is False
    assert result["method"] is None


def test_png_roundtrip_and_blank_detection(tmp_path: Path) -> None:
    path = tmp_path / "grad.png"
    width, height = 32, 16
    pixels = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            i = (y * width + x) * 4
            pixels[i] = x * 8
            pixels[i + 1] = y * 16
            pixels[i + 2] = 90
            pixels[i + 3] = 255
    write_png_rgba(path, width, height, bytes(pixels))
    rw, rh, decoded = read_png_rgba(path)
    assert (rw, rh) == (width, height)
    assert decoded == bytes(pixels)
    assert png_is_blank(path) is False

    flat = tmp_path / "flat.png"
    write_png_rgba(flat, 8, 8, bytes([8, 16, 48, 255] * 64))
    assert png_is_blank(flat) is True
    new_w, new_h, scaled = downscale_rgba(bytes(pixels), width, height, 16)
    assert new_w == 16
    assert new_h == 8
    assert len(scaled) == 16 * 8 * 4


def test_downscale_rgba_does_not_upscale() -> None:
    width, height = 960, 10
    rgba = bytes([12, 24, 48, 255] * (width * height))
    new_w, new_h, scaled = downscale_rgba(rgba, width, height, 1280)
    assert (new_w, new_h) == (width, height)
    assert scaled == rgba
