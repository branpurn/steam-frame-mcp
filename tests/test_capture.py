import subprocess
import threading
import time
from pathlib import Path

from steam_frame_mcp.capture import capture_screen, wait_for_png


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
