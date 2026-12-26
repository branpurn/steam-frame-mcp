"""Focused tests for toast/haptic/update pass-throughs, MCP instructions, and auto_bubble."""

from __future__ import annotations

from pathlib import Path

from steam_frame_mcp import settings, tools
from steam_frame_mcp.daemon_client import DaemonClient
from steam_frame_mcp.server import mcp
from tests.mock_daemon import MockDaemon


def test_mcp_instructions_nudge_live_status() -> None:
    text = str(mcp.instructions or "")
    assert "cursor_bubble" in text
    assert "show_toast" in text
    assert "status" in text
    assert "never leave the wearer in the dark" in text.lower() or "in the dark" in text


def test_show_toast_trigger_haptic_and_update_3d_model(tmp_path: Path) -> None:
    sock = str(tmp_path / "passthrough.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        toast = tools.show_toast("Headset ready")
        assert toast["ok"] is True
        assert toast["notification_id"] >= 1
        assert daemon.toasts[0]["text"] == "Headset ready"

        missing = tools.show_toast("")
        assert missing["ok"] is False

        keyed = tools.show_toast("Ping", overlay_key="steam.frame.mcp.toast")
        assert keyed["ok"] is True
        assert daemon.toasts[-1]["overlay_key"] == "steam.frame.mcp.toast"

        pulse = tools.trigger_haptic(hand="right", duration_us=2500)
        assert pulse["ok"] is True
        assert pulse["fired"] is True
        assert pulse["hand"] == "right"
        assert pulse["duration_us"] == 2500
        assert daemon.haptics[-1] == {"hand": "right", "duration_us": 2500}

        spawned = tools.spawn_3d_model(
            "unit_cube", x=0.1, y=1.2, z=-0.7, color="#38bdf8", move_cursor=False, status=""
        )
        assert spawned["ok"] is True
        updated = tools.update_3d_model(
            spawned["id"],
            x=0.4,
            y=1.1,
            z=-0.5,
            scale=0.3,
            color="#cc3333",
            wireframe=True,
            move_cursor=False,
            status="",
        )
        assert updated["ok"] is True
        assert updated["id"] == spawned["id"]
        model = updated["model"]
        assert model["x"] == 0.4
        assert model["y"] == 1.1
        assert model["z"] == -0.5
        assert model["scale"] == [0.3, 0.3, 0.3]
        assert model["color"] == "#cc3333"
        assert model["wireframe"] is True
        unknown = tools.update_3d_model("missing-id", x=0.0, y=1.0, z=-1.0, status="")
        assert unknown["ok"] is False
        assert "unknown" in unknown["error"]
    finally:
        tools.set_client(None)
        daemon.stop()


def test_explicit_status_piggybacks_cursor_bubble(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    sock = str(tmp_path / "status-bubble.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        spawned = tools.spawn_3d_model(
            "unit_cube",
            x=0.1,
            y=1.2,
            z=-0.7,
            move_cursor=False,
            status="Placing cube",
        )
        assert spawned["ok"] is True
        assert spawned["status"] == "Placing cube"
        texts = [item["text"] for item in spawned.get("bubbles") or []]
        assert "Placing cube" in texts
        assert any(item["text"] == "Placing cube" for item in daemon.bubbles)

        updated = tools.update_3d_model(
            spawned["id"], x=0.2, y=1.2, z=-0.7, move_cursor=False, status="Nudging cube"
        )
        assert updated["ok"] is True
        assert updated["status"] == "Nudging cube"
        assert any(item["text"] == "Nudging cube" for item in daemon.bubbles)

        callout = tools.draw_callout("Note", move_cursor=False, status="Annotating")
        assert callout["ok"] is True
        assert callout["status"] == "Annotating"
        assert any(item["text"] == "Annotating" for item in daemon.bubbles)
    finally:
        tools.set_client(None)
        daemon.stop()


def test_auto_bubble_default_on_and_configured_off(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    sock = str(tmp_path / "auto-bubble.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        prefs = tools.get_capture_preferences()
        assert prefs["ok"] is True
        assert prefs["auto_bubble"] is True
        assert prefs["auto_cursor"] is True

        spawned = tools.spawn_3d_model("unit_sphere", x=0.0, y=1.3, z=-0.8, move_cursor=False)
        assert spawned["ok"] is True
        assert spawned["status"] == "Spawning unit_sphere"
        assert any(item["text"] == "Spawning unit_sphere" for item in daemon.bubbles)

        updated = tools.update_3d_model(spawned["id"], x=0.1, y=1.3, z=-0.8, move_cursor=False)
        assert updated["status"] == "Updating model"
        assert any(item["text"] == "Updating model" for item in daemon.bubbles)

        tools.set_capture_preferences(auto_bubble=False)
        stored = settings.stored_capture_preferences()
        assert stored.auto_bubble is False
        assert tools.get_capture_preferences()["auto_bubble"] is False

        before = list(daemon.bubbles)
        quiet = tools.spawn_3d_model("unit_cube", x=0.2, y=1.1, z=-0.6, move_cursor=False)
        assert quiet["ok"] is True
        assert "status" not in quiet
        assert quiet.get("bubbles") is None
        assert daemon.bubbles == before

        silenced = tools.update_3d_model(quiet["id"], y=1.0, move_cursor=False)
        assert silenced["ok"] is True
        assert "status" not in silenced
        assert daemon.bubbles == before

        forced = tools.remove_3d_model(quiet["id"], move_cursor=False, status="Taking it away")
        assert forced["ok"] is True
        assert forced["status"] == "Taking it away"
        assert any(item["text"] == "Taking it away" for item in daemon.bubbles)

        monkeypatch.setenv("STEAM_FRAME_MCP_AUTO_BUBBLE", "1")
        assert settings.resolve_auto_bubble() is True
        monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
        assert settings.resolve_auto_bubble() is False
    finally:
        tools.set_client(None)
        daemon.stop()


def test_freeze_unfreeze_status_bubbles(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    sock = str(tmp_path / "freeze-bubble.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        spawned = tools.spawn_3d_model(
            "unit_cube", x=0.0, y=1.2, z=-0.7, move_cursor=False, status=""
        )
        locked = tools.freeze(spawned["id"], kind="model", status="Freezing cube")
        assert locked["ok"] is True
        assert locked["status"] == "Freezing cube"
        assert any(item["text"] == "Freezing cube" for item in daemon.bubbles)
        released = tools.unfreeze(spawned["id"], kind="model")
        assert released["ok"] is True
        assert released["status"] == "Unfreezing item"
        assert any(item["text"] == "Unfreezing item" for item in daemon.bubbles)
    finally:
        tools.set_client(None)
        daemon.stop()


def test_empty_status_suppresses_auto_bubble(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    sock = str(tmp_path / "empty-status.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        spawned = tools.spawn_3d_model(
            "unit_cube", x=0.0, y=1.2, z=-0.7, move_cursor=False, status=""
        )
        assert spawned["ok"] is True
        assert "status" not in spawned
        assert spawned.get("bubbles") is None
        assert daemon.bubbles == []
    finally:
        tools.set_client(None)
        daemon.stop()


def test_status_bubble_error_does_not_break_action(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    sock = str(tmp_path / "bubble-fail.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))

    def boom(*_args, **_kwargs):
        raise RuntimeError("bubble overlay down")

    monkeypatch.setattr(tools, "cursor_bubble", boom)
    try:
        spawned = tools.spawn_3d_model(
            "unit_cube", x=0.0, y=1.2, z=-0.7, move_cursor=False, status="Still spawning"
        )
        assert spawned["ok"] is True
        assert spawned["id"]
        assert spawned["status"] == "Still spawning"
        assert spawned.get("bubbles") is None
    finally:
        tools.set_client(None)
        daemon.stop()
