import asyncio
import signal
import subprocess
from pathlib import Path

import pytest

from steam_frame_mcp import capture, tools
from steam_frame_mcp.daemon_client import DaemonClient
from tests.mock_daemon import MockDaemon


@pytest.fixture(autouse=True)
def _reset_record_lock() -> None:
    capture._RECORD_LOCK = asyncio.Lock()
    yield
    capture._RECORD_LOCK = asyncio.Lock()


def _run(coro):
    return asyncio.run(coro)


def _device(tmp_path: Path) -> Path:
    device = tmp_path / "video99"
    device.write_bytes(b"")
    return device


def _fake_which(*names: str):
    available = set(names)

    def which(name: str) -> str | None:
        if name in available:
            return f"/usr/bin/{name}"
        return None

    return which


def _install_ffmpeg(monkeypatch, captured: list | None = None, *, write: bool = True, returncode: int = 0, stderr: bytes = b""):
    captured = captured if captured is not None else []

    class Proc:
        def __init__(self, argv: tuple[str, ...]) -> None:
            self.returncode = returncode
            captured.append(list(argv))
            if write:
                Path(argv[-1]).write_bytes(b"fake-mp4")

        async def communicate(self):
            return b"", stderr

        def send_signal(self, sig: int) -> None:
            pass

        def kill(self) -> None:
            self.returncode = -9

    async def fake_exec(*argv, **_kwargs):
        return Proc(argv)

    monkeypatch.setattr("steam_frame_mcp.capture.asyncio.create_subprocess_exec", fake_exec)
    return captured


def test_record_clip_default_args(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    captured: list[list[str]] = []
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))
    monkeypatch.setattr("steam_frame_mcp.capture.xdg_runtime_dir", lambda: tmp_path)
    monkeypatch.setattr("steam_frame_mcp.capture.time.strftime", lambda *_a, **_k: "20260101-120000")
    _install_ffmpeg(monkeypatch, captured)

    result = _run(capture.record_clip(device=str(device)))
    assert result["ok"] is True
    assert result["duration_s"] == 10.0
    assert result["fps"] == 30
    assert result["max_width"] == 1280
    assert result["audio"] is False
    assert result["device"] == str(device)
    assert result["headset_view_shown"] is True
    assert result["elapsed_s"] >= 0
    expected = tmp_path / "steam-frame-mcp" / "clips" / "clip-20260101-120000.mp4"
    assert result["path"] == str(expected)
    assert result["size_bytes"] == expected.stat().st_size
    argv = captured[0]
    assert argv[:9] == [
        "/usr/bin/ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "v4l2",
        "-i",
        str(device),
    ]
    assert argv[argv.index("-t") + 1] == "10"
    assert argv[argv.index("-r") + 1] == "30"
    assert "scale='min(1280,iw)':-2" in argv
    assert argv[argv.index("-c:v") + 1] == "libx264"
    assert argv[argv.index("-preset") + 1] == "ultrafast"
    assert argv[argv.index("-crf") + 1] == "23"
    assert argv[argv.index("-pix_fmt") + 1] == "yuv420p"
    assert argv[argv.index("-movflags") + 1] == "+faststart"
    assert "pulse" not in argv
    assert "-c:a" not in argv


def test_record_clip_custom_path(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out = tmp_path / "nested" / "clip.mp4"
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))
    _install_ffmpeg(monkeypatch)

    result = _run(capture.record_clip(path=str(out), device=str(device), duration_s=4.0, fps=24))
    assert result["ok"] is True
    assert result["path"] == str(out)
    assert out.exists()
    assert result["duration_s"] == 4.0
    assert result["fps"] == 24


def test_record_clip_audio_uses_pactl_monitor(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out = tmp_path / "clip.mp4"
    captured: list[list[str]] = []
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg", "pactl"))
    monkeypatch.setattr(
        "steam_frame_mcp.capture.run_cmd",
        lambda args, timeout_s=5.0, env=None, input_bytes=None: subprocess.CompletedProcess(
            list(args), 0, "test_sink\n", ""
        ),
    )
    _install_ffmpeg(monkeypatch, captured)

    result = _run(capture.record_clip(path=str(out), device=str(device), audio=True))
    assert result["ok"] is True
    assert result["audio"] is True
    argv = captured[0]
    pulse_at = argv.index("pulse")
    assert argv[pulse_at - 1] == "-f"
    assert argv[pulse_at + 1] == "-i"
    assert argv[pulse_at + 2] == "test_sink.monitor"
    assert argv[argv.index("-c:a") + 1] == "aac"
    assert argv[argv.index("-b:a") + 1] == "128k"


def test_record_clip_audio_falls_back_when_pactl_has_no_sink(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out = tmp_path / "clip.mp4"
    captured: list[list[str]] = []
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg", "pactl"))
    monkeypatch.setattr(
        "steam_frame_mcp.capture.run_cmd",
        lambda args, timeout_s=5.0, env=None, input_bytes=None: subprocess.CompletedProcess(
            list(args), 1, "", "no default sink"
        ),
    )
    _install_ffmpeg(monkeypatch, captured)

    result = _run(capture.record_clip(path=str(out), device=str(device), audio=True))
    assert result["ok"] is True
    assert result["audio"] is False
    assert any("pulse" in note for note in result["notes"])
    assert "pulse" not in captured[0]


def test_record_clip_audio_retries_without_pulse_on_ffmpeg_failure(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out = tmp_path / "clip.mp4"
    captured: list[list[str]] = []
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))

    class Proc:
        def __init__(self, argv: tuple[str, ...]) -> None:
            captured.append(list(argv))
            self.argv = argv
            if "pulse" in argv:
                self.returncode = 1
            else:
                self.returncode = 0
                Path(argv[-1]).write_bytes(b"fake-mp4")

        async def communicate(self):
            return b"", b"pulse input failed" if "pulse" in self.argv else b""

        def send_signal(self, sig: int) -> None:
            pass

        def kill(self) -> None:
            self.returncode = -9

    async def fake_exec(*argv, **_kwargs):
        return Proc(argv)

    monkeypatch.setattr("steam_frame_mcp.capture.asyncio.create_subprocess_exec", fake_exec)

    result = _run(capture.record_clip(path=str(out), device=str(device), audio=True))
    assert result["ok"] is True
    assert result["audio"] is False
    assert len(captured) == 2
    assert "pulse" in captured[0]
    assert "pulse" not in captured[1]
    assert any("retrying" in note for note in result["notes"])


def test_record_clip_clamps_bounds(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out = tmp_path / "clip.mp4"
    captured: list[list[str]] = []
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))
    _install_ffmpeg(monkeypatch, captured)

    low = _run(
        capture.record_clip(
            path=str(out),
            device=str(device),
            duration_s=0.1,
            fps=1,
            max_width=10,
        )
    )
    assert low["duration_s"] == 1.0
    assert low["fps"] == 5
    assert low["max_width"] == 320
    assert captured[0][captured[0].index("-t") + 1] == "1"
    assert captured[0][captured[0].index("-r") + 1] == "5"
    assert "scale='min(320,iw)':-2" in captured[0]

    high = _run(
        capture.record_clip(
            path=str(out),
            device=str(device),
            duration_s=99,
            fps=240,
            max_width=8000,
        )
    )
    assert high["duration_s"] == 30.0
    assert high["fps"] == 60
    assert high["max_width"] == 1920
    assert "scale='min(1920,iw)':-2" in captured[1]


def test_record_clip_busy_lock(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out1 = tmp_path / "a.mp4"
    out2 = tmp_path / "b.mp4"
    started = asyncio.Event()
    release = asyncio.Event()
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))

    class SlowProc:
        returncode = 0

        def __init__(self, argv: tuple[str, ...]) -> None:
            self.argv = argv

        async def communicate(self):
            started.set()
            await release.wait()
            Path(self.argv[-1]).write_bytes(b"fake-mp4")
            return b"", b""

        def send_signal(self, sig: int) -> None:
            pass

        def kill(self) -> None:
            self.returncode = -9

    async def fake_exec(*argv, **_kwargs):
        return SlowProc(argv)

    monkeypatch.setattr("steam_frame_mcp.capture.asyncio.create_subprocess_exec", fake_exec)

    async def both():
        first_task = asyncio.create_task(
            capture.record_clip(path=str(out1), device=str(device), duration_s=1.0)
        )
        await started.wait()
        busy = await capture.record_clip(path=str(out2), device=str(device), duration_s=1.0)
        release.set()
        first = await first_task
        return first, busy

    first, busy = _run(both())
    assert first["ok"] is True
    assert busy["ok"] is False
    assert busy["busy"] is True
    assert "already in progress" in busy["error"]


def test_record_clip_missing_device(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))
    missing = tmp_path / "missing-video"
    result = _run(capture.record_clip(device=str(missing), path=str(tmp_path / "clip.mp4")))
    assert result["ok"] is False
    assert "not found" in result["error"]
    assert result["device"] == str(missing)


def test_record_clip_missing_ffmpeg(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which())
    result = _run(capture.record_clip(device=str(device), path=str(tmp_path / "clip.mp4")))
    assert result["ok"] is False
    assert "ffmpeg" in result["error"]


def test_record_clip_ffmpeg_failure(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out = tmp_path / "clip.mp4"
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))
    _install_ffmpeg(monkeypatch, write=False, returncode=1, stderr=b"libx264 failed")
    result = _run(capture.record_clip(device=str(device), path=str(out)))
    assert result["ok"] is False
    assert result["error"] == "ffmpeg recording failed"
    assert any("libx264 failed" in note for note in result["notes"])


def test_run_ffmpeg_sigint_on_timeout(monkeypatch, tmp_path: Path) -> None:
    out = tmp_path / "clip.mp4"
    seen: list[int] = []

    class SlowProc:
        def __init__(self) -> None:
            self.returncode = None

        async def communicate(self):
            if self.returncode is not None:
                out.write_bytes(b"finalized")
                return b"", b""
            await asyncio.sleep(30)
            return b"", b""

        def send_signal(self, sig: int) -> None:
            seen.append(sig)
            self.returncode = 255

        def kill(self) -> None:
            self.returncode = -9

    proc = SlowProc()

    async def fake_exec(*_argv, **_kwargs):
        return proc

    monkeypatch.setattr("steam_frame_mcp.capture.asyncio.create_subprocess_exec", fake_exec)
    rc, _err = _run(capture._run_ffmpeg(["/usr/bin/ffmpeg", str(out)], timeout_s=0.05))
    assert seen[0] == signal.SIGINT
    assert rc == 255
    assert out.exists()


def test_tools_record_clip_sets_cursor_status(monkeypatch, tmp_path: Path) -> None:
    device = _device(tmp_path)
    out = tmp_path / "clip.mp4"
    sock = str(tmp_path / "record.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    client = DaemonClient(socket_path=sock)
    tools.set_client(client)
    monkeypatch.setattr("steam_frame_mcp.capture.which", _fake_which("ffmpeg"))
    _install_ffmpeg(monkeypatch)
    try:
        result = _run(tools.record_clip(path=str(out), device=str(device), duration_s=1.0))
        assert result["ok"] is True
        assert result["cursor"]["status"] == "recording"
        assert any(item.get("status") == "recording" for item in daemon.glides)
    finally:
        tools.set_client(None)
        daemon.stop()
