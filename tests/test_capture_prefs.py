import asyncio
from pathlib import Path

import pytest

from steam_frame_mcp import settings, tools
from steam_frame_mcp.daemon_client import DaemonClient
from steam_frame_mcp.shutter import play_shutter_sound, shutter_wav_path
from steam_frame_mcp.snapshots import reset_store
from tests.mock_daemon import MockDaemon


def _run(coro):
    return asyncio.run(coro)


def test_settings_persist_and_env_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_SHUTTER_SOUND", raising=False)
    monkeypatch.delenv("STEAM_FRAME_MCP_TOAST", raising=False)

    stored = settings.stored_capture_preferences()
    assert stored.shutter_sound is True
    assert stored.shutter_haptic is True
    assert stored.toast is True
    assert stored.auto_cursor is True
    assert stored.auto_bubble is True

    tools.set_capture_preferences(shutter_sound=False, shutter_haptic=False, toast=False)
    path = tmp_path / "settings.json"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert "shutter_sound" in text
    assert "toast" in text
    reloaded = settings.stored_capture_preferences()
    assert reloaded.shutter_sound is False
    assert reloaded.shutter_haptic is False
    assert reloaded.toast is False

    resolved = settings.resolve_capture_preferences()
    assert resolved.shutter_sound is False
    assert resolved.toast is False

    monkeypatch.setenv("STEAM_FRAME_MCP_SHUTTER_SOUND", "1")
    monkeypatch.setenv("STEAM_FRAME_MCP_TOAST", "1")
    assert settings.resolve_capture_preferences().shutter_sound is True
    assert settings.resolve_capture_preferences().toast is True
    assert settings.resolve_capture_preferences(shutter_sound=False).shutter_sound is False
    assert settings.resolve_capture_preferences(toast=False).toast is False

    tools.set_capture_preferences(shutter_sound=True, toast=True)
    assert settings.stored_capture_preferences().shutter_sound is True
    assert settings.stored_capture_preferences().shutter_haptic is False
    assert settings.stored_capture_preferences().toast is True

    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_CURSOR", raising=False)
    assert settings.resolve_auto_cursor() is True
    tools.set_capture_preferences(auto_cursor=False)
    assert settings.stored_capture_preferences().auto_cursor is False
    assert settings.resolve_auto_cursor() is False
    monkeypatch.setenv("STEAM_FRAME_MCP_AUTO_CURSOR", "1")
    assert settings.resolve_auto_cursor() is True
    assert settings.resolve_auto_cursor(False) is False
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_CURSOR", raising=False)
    tools.set_capture_preferences(auto_cursor=True)
    assert settings.resolve_auto_cursor() is True

    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    assert settings.resolve_auto_bubble() is True
    tools.set_capture_preferences(auto_bubble=False)
    assert settings.stored_capture_preferences().auto_bubble is False
    assert settings.resolve_auto_bubble() is False
    monkeypatch.setenv("STEAM_FRAME_MCP_AUTO_BUBBLE", "1")
    assert settings.resolve_auto_bubble() is True
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    tools.set_capture_preferences(auto_bubble=True)
    assert settings.resolve_auto_bubble() is True


@pytest.mark.real_shutter_sound
def test_shutter_sound_noop_when_missing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_SHUTTER_WAV", str(tmp_path / "missing.wav"))
    result = play_shutter_sound()
    assert result["played"] is False
    assert shutter_wav_path() == tmp_path / "missing.wav"


@pytest.mark.real_shutter_sound
def test_shutter_sound_uses_pw_play(tmp_path: Path, monkeypatch) -> None:
    wav = tmp_path / "camera1.wav"
    wav.write_bytes(b"RIFF")
    monkeypatch.setenv("STEAM_FRAME_MCP_SHUTTER_WAV", str(wav))
    monkeypatch.setattr("steam_frame_mcp.shutter.shutter_player", lambda: "/usr/bin/pw-play")
    called: list[list[str]] = []

    class FakeProc:
        pass

    def fake_popen(cmd, **kwargs):
        called.append(list(cmd))
        assert kwargs.get("start_new_session") is True
        return FakeProc()

    monkeypatch.setattr("steam_frame_mcp.shutter.subprocess.Popen", fake_popen)
    result = play_shutter_sound()
    assert result["played"] is True
    assert called == [["/usr/bin/pw-play", str(wav)]]


def test_capture_fov_shutter_and_haptic(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_SHUTTER_SOUND", raising=False)
    monkeypatch.delenv("STEAM_FRAME_MCP_TOAST", raising=False)
    sock = str(tmp_path / "fov.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    played = {"n": 0}

    def fake_play():
        played["n"] += 1
        return {"played": True, "player": "pw-play", "path": "camera1.wav"}

    monkeypatch.setattr("steam_frame_mcp.tools.play_shutter_sound", fake_play)
    try:
        out = tmp_path / "fov.png"
        result = _run(tools.capture_fov(path=str(out), annotate_laser=False, max_width=1920))
        assert result["ok"] is True
        assert result["shutter_sound"] is True
        assert result["shutter_haptic"] is True
        assert result["haptic_ok"] is True
        assert result["toast"] is True
        assert result["toast_ok"] is True
        assert played["n"] == 1
        assert daemon.haptics
        assert daemon.haptics[0]["duration_us"] == 2500
        assert daemon.toasts
        assert daemon.toasts[0]["text"] == "Screenshot captured"

        tools.set_capture_preferences(shutter_sound=False, shutter_haptic=False, toast=False)
        muted = _run(tools.capture_fov(path=str(out), annotate_laser=False, max_width=1920))
        assert muted["shutter_sound"] is False
        assert muted["shutter_haptic"] is False
        assert muted["toast"] is False
        assert muted["toast_ok"] is False
        assert played["n"] == 1
        assert len(daemon.haptics) == 1
        assert len(daemon.toasts) == 1

        forced = _run(
            tools.capture_fov(
                path=str(out),
                annotate_laser=False,
                max_width=1920,
                shutter_sound=True,
                toast=True,
            )
        )
        assert forced["shutter_sound"] is True
        assert forced["toast"] is True
        assert forced["toast_ok"] is True
        assert played["n"] == 2
        assert len(daemon.toasts) == 2
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_toast_failure_does_not_fail_capture(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_TOAST", raising=False)
    sock = str(tmp_path / "fov-toast.sock")
    daemon = MockDaemon(sock)
    daemon.toast_ok = False
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                path=str(out), annotate_laser=False, max_width=1920, shutter_sound=False
            )
        )
        assert result["ok"] is True
        assert result["toast"] is True
        assert result["toast_ok"] is False
        assert daemon.toasts
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_spatial_snapshot_toast(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.delenv("STEAM_FRAME_MCP_TOAST", raising=False)
    monkeypatch.setattr("steam_frame_mcp.snapshots.build_depth_grid", lambda *a, **k: [])
    reset_store()
    sock = str(tmp_path / "snap-toast.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        captured = _run(
            tools.capture_spatial_snapshot(include_base64=False, shutter_sound=False)
        )
        assert captured["ok"] is True
        assert captured["toast"] is True
        assert captured["toast_ok"] is True
        assert daemon.toasts
        text = daemon.toasts[0]["text"]
        assert text.startswith("Spatial snapshot captured")
        assert captured["snapshot_id"] in text
        assert "\n" in text
    finally:
        tools.set_client(None)
        daemon.stop()
