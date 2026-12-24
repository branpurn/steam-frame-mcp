from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from steam_frame_mcp import tools
from steam_frame_mcp.daemon_client import DaemonClient
from steam_frame_mcp.triggers import (
    dispatch_trigger_webhooks,
    post_trigger_webhook,
    resolve_webhook_url,
    validate_webhook_url,
)
from tests.mock_daemon import MockDaemon

ROOT = Path(__file__).resolve().parents[1]


def _parse_unit(path: Path) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    current = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
            sections.setdefault(current, {})
            continue
        if current and "=" in line:
            key, value = line.split("=", 1)
            sections[current][key] = value
    return sections


def test_systemd_units_have_no_default_target_ordering_cycle() -> None:
    daemon = _parse_unit(ROOT / "systemd" / "frame-vr-daemon.service")
    mcp = _parse_unit(ROOT / "systemd" / "steam-frame-mcp.service")

    daemon_after = daemon["Unit"]["After"].split()
    mcp_after = mcp["Unit"]["After"].split()

    assert "default.target" not in daemon_after
    assert "default.target" not in mcp_after
    assert "graphical-session-pre.target" in daemon_after
    assert "pipewire.service" in daemon_after
    assert daemon["Unit"]["Wants"] == "pipewire.service"
    assert daemon["Install"]["WantedBy"] == "default.target"
    assert daemon["Service"]["Restart"] == "on-failure"
    assert daemon["Service"]["RestartSec"] == "3"

    assert "network.target" in mcp_after
    assert "frame-vr-daemon.service" in mcp_after
    assert mcp["Unit"]["Wants"] == "frame-vr-daemon.service"
    assert mcp["Install"]["WantedBy"] == "default.target"
    assert mcp["Service"]["Restart"] == "on-failure"
    assert mcp["Service"]["RestartSec"] == "3"


@pytest.fixture
def mock_client(tmp_path: Path):
    sock = str(tmp_path / "triggers.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    client = DaemonClient(socket_path=sock)
    tools.set_client(client)
    try:
        yield daemon
    finally:
        tools.set_client(None)
        daemon.stop()


def test_poll_headset_triggers_ack(mock_client: MockDaemon) -> None:
    mock_client.push_trigger(id="ptt-1", duration_s=0.5)
    first = tools.poll_headset_triggers(unacknowledged_only=True, acknowledge=True, limit=10)
    assert first["ok"] is True
    assert len(first["triggers"]) == 1
    assert first["triggers"][0]["id"] == "ptt-1"
    assert first["preferences"]["chord"] == "both_grips"
    second = tools.poll_headset_triggers(unacknowledged_only=True, acknowledge=True)
    assert second["triggers"] == []


def test_set_trigger_preferences(mock_client: MockDaemon) -> None:
    result = tools.set_trigger_preferences(
        enabled=True,
        chord="left_grip_trigger",
        hold_s=0.4,
        max_s=12.0,
        webhook_url="http://127.0.0.1:9/trigger",
    )
    assert result["ok"] is True
    prefs = result["preferences"]
    assert prefs["chord"] == "left_grip_trigger"
    assert prefs["hold_s"] == 0.4
    assert prefs["max_s"] == 12.0
    assert prefs["webhook_url"] == "http://127.0.0.1:9/trigger"
    state = tools.get_spatial_state()
    assert state["trigger"]["chord"] == "left_grip_trigger"
    assert tools.set_trigger_preferences(chord="system_button")["ok"] is False


def test_webhook_url_validation() -> None:
    ok, text, err = validate_webhook_url("https://example.com/hooks/ptt")
    assert ok is True
    assert text == "https://example.com/hooks/ptt"
    assert err == ""
    assert validate_webhook_url("")[0] is True
    assert validate_webhook_url(None)[0] is True
    bad = validate_webhook_url("file:///tmp/out")
    assert bad[0] is False
    assert "http" in bad[2]
    assert tools.set_trigger_preferences(webhook_url="ftp://example.com/x")["ok"] is False


def test_webhook_dispatch_mocked(mock_client: MockDaemon) -> None:
    tools.set_trigger_preferences(webhook_url="http://127.0.0.1:9/trigger")
    mock_client.push_trigger(id="ptt-hook")
    with patch("steam_frame_mcp.triggers.urllib.request.urlopen") as urlopen:
        urlopen.return_value = MagicMock()
        urlopen.return_value.__enter__.return_value = MagicMock()
        urlopen.return_value.__exit__.return_value = False
        with patch("steam_frame_mcp.triggers.threading.Thread") as thread_cls:
            def _run_inline(target=None, daemon=None):  # noqa: ARG001
                mock = MagicMock()
                mock.start.side_effect = lambda: target() if target else None
                return mock

            thread_cls.side_effect = _run_inline
            result = tools.poll_headset_triggers()
        assert result["ok"] is True
        urlopen.assert_called_once()
        request = urlopen.call_args[0][0]
        assert request.full_url == "http://127.0.0.1:9/trigger"


def test_post_trigger_webhook_skips_invalid() -> None:
    with patch("steam_frame_mcp.triggers.urllib.request.urlopen") as urlopen:
        post_trigger_webhook("not-a-url", {"id": "ptt-1"})
        urlopen.assert_not_called()


def test_resolve_webhook_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_TRIGGER_WEBHOOK_URL", "https://example.com/env")
    assert resolve_webhook_url({"webhook_url": ""}) == "https://example.com/env"
    assert resolve_webhook_url({"webhook_url": "https://example.com/stored"}) == (
        "https://example.com/stored"
    )


def test_dispatch_noops_without_url() -> None:
    with patch("steam_frame_mcp.triggers.post_trigger_webhook") as post:
        dispatch_trigger_webhooks("", [{"id": "ptt-1"}])
        post.assert_not_called()
