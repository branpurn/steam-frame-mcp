"""Focused tests for native SteamVR toggle_curvature (docked + floating)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from steam_frame_mcp import dashboard_cdp as cdp
from steam_frame_mcp import tools
from steam_frame_mcp.daemon_client import DaemonClient
from steam_frame_mcp.server import mcp
from tests.mock_daemon import MockDaemon
from tests.test_dashboard_cdp import SPAWNED_KEY, MockCDPServer


def _windows() -> list[dict]:
    return [{"window_id": 4242, "overlay_key": SPAWNED_KEY, "title": "Term"}]


@pytest.fixture
def mock_cdp():
    server = MockCDPServer()
    server.start()
    try:
        yield server
    finally:
        server.stop()


def test_toggle_curvature_tool_is_registered() -> None:
    listed = asyncio.run(mcp.list_tools())
    names = {tool.name for tool in listed}
    assert "toggle_curvature" in names
    tool = next(item for item in listed if item.name == "toggle_curvature")
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "parameters", None) or {}
    if hasattr(schema, "model_dump"):
        schema = schema.model_dump()
    elif not isinstance(schema, dict):
        schema = {}
    props = schema.get("properties") or {}
    assert "overlay_key" in props
    assert "window_id" in props
    assert "curved" in props
    assert "reset" in props
    assert "status" in props


def test_curvature_js_finds_docked_and_floating_frames() -> None:
    expression = cdp._build_curvature_expression(SPAWNED_KEY)
    guards = cdp.curvature_js_guards(expression)
    assert guards["memoized_props"] > 0
    assert guards["state_node_props"] > 0
    assert guards["toggle"] > 0
    assert guards["clear"] > 0
    assert guards["associated_keys"] > 0
    assert guards["overlay_key_fallback"] > 0
    assert guards["xf_transform_gate"] == -1
    assert "'xfTransform' in sn.state" not in expression
    payload = {"targetKey": SPAWNED_KEY, "curved": None, "reset": False}
    assert json.dumps(payload, separators=(",", ":")) in expression


def test_cdp_toggle_curvature(mock_cdp) -> None:
    mock_cdp.curve_default = True
    mock_cdp.curve_override = None
    toggled = cdp.toggle_window_curvature(SPAWNED_KEY, port=mock_cdp.port)
    assert toggled["ok"] is True
    assert toggled["overlay_key"] == SPAWNED_KEY
    assert toggled["before"] is True
    assert toggled["after"] is False
    assert toggled["curved"] is False
    assert toggled["toggled"] is True
    assert mock_cdp.curvature_actions == ["ToggleCurvature"]
    payload = mock_cdp.payloads[-1]
    assert payload["targetKey"] == SPAWNED_KEY
    assert payload["curved"] is None
    assert payload["reset"] is False
    expr = mock_cdp.evaluated[-1]
    assert "ToggleCurvature" in expr
    assert "'xfTransform' in sn.state" not in expr


def test_cdp_curved_true_false_idempotent(mock_cdp) -> None:
    mock_cdp.curve_default = False
    forced = cdp.toggle_window_curvature(SPAWNED_KEY, curved=True, port=mock_cdp.port)
    assert forced["ok"] is True
    assert forced["before"] is False
    assert forced["after"] is True
    assert forced["toggled"] is True
    assert mock_cdp.curvature_actions == ["ToggleCurvature"]

    again = cdp.toggle_window_curvature(SPAWNED_KEY, curved=True, port=mock_cdp.port)
    assert again["before"] is True
    assert again["after"] is True
    assert again["toggled"] is False
    assert again["curved"] is True
    assert mock_cdp.curvature_actions == ["ToggleCurvature"]

    flattened = cdp.toggle_window_curvature(SPAWNED_KEY, curved=False, port=mock_cdp.port)
    assert flattened["before"] is True
    assert flattened["after"] is False
    assert flattened["toggled"] is True
    assert mock_cdp.curvature_actions[-1] == "ToggleCurvature"

    already_flat = cdp.toggle_window_curvature(SPAWNED_KEY, curved=False, port=mock_cdp.port)
    assert already_flat["toggled"] is False
    assert already_flat["after"] is False
    assert mock_cdp.curvature_actions.count("ToggleCurvature") == 2


def test_cdp_reset_clears_override(mock_cdp) -> None:
    mock_cdp.curve_default = True
    mock_cdp.curve_override = False
    reset = cdp.toggle_window_curvature(SPAWNED_KEY, reset=True, port=mock_cdp.port)
    assert reset["ok"] is True
    assert reset["before"] is False
    assert reset["after"] is True
    assert reset["toggled"] is True
    assert mock_cdp.curvature_actions == ["ClearCurveOverride"]
    assert mock_cdp.curve_override is None
    payload = mock_cdp.payloads[-1]
    assert payload["reset"] is True

    again = cdp.toggle_window_curvature(SPAWNED_KEY, reset=True, port=mock_cdp.port)
    assert again["before"] is True
    assert again["after"] is True
    assert again["toggled"] is False
    assert mock_cdp.curvature_actions[-1] == "ClearCurveOverride"


def test_cdp_missing_frame(mock_cdp) -> None:
    mock_cdp.missing_curvature_frame = True
    result = cdp.toggle_window_curvature(SPAWNED_KEY, port=mock_cdp.port)
    assert result["ok"] is False
    assert "frame" in result["error"]


def test_cdp_overlay_key_required() -> None:
    result = cdp.toggle_window_curvature("")
    assert result["ok"] is False
    assert result["error"] == "overlay_key is required"


def test_toggle_curvature_by_overlay_key(mock_cdp, monkeypatch) -> None:
    monkeypatch.setenv(cdp.ENV_PORT, str(mock_cdp.port))
    monkeypatch.setattr(tools, "_listed_windows", lambda: _windows())
    out = tools.toggle_curvature(overlay_key=SPAWNED_KEY, status="")
    assert out["ok"] is True
    assert out["overlay_key"] == SPAWNED_KEY
    assert out["window_id"] == 4242
    assert out["toggled"] is True
    assert "status" not in out
    assert mock_cdp.curvature_actions == ["ToggleCurvature"]


def test_toggle_curvature_by_window_id(mock_cdp, monkeypatch) -> None:
    monkeypatch.setenv(cdp.ENV_PORT, str(mock_cdp.port))
    monkeypatch.setattr(tools, "_listed_windows", lambda: _windows())
    mock_cdp.curve_default = False
    out = tools.toggle_curvature(window_id=4242, curved=True, status="")
    assert out["ok"] is True
    assert out["overlay_key"] == SPAWNED_KEY
    assert out["window_id"] == 4242
    assert out["after"] is True
    assert out["toggled"] is True
    payload = mock_cdp.payloads[-1]
    assert payload["targetKey"] == SPAWNED_KEY
    assert payload["curved"] is True


def test_toggle_curvature_missing_window(monkeypatch) -> None:
    monkeypatch.setattr(tools, "_listed_windows", lambda: [])
    out = tools.toggle_curvature(window_id=99, status="")
    assert out["ok"] is False
    assert "not found" in out["error"]
    assert out["window_id"] == 99
    missing_args = tools.toggle_curvature(status="")
    assert missing_args["ok"] is False
    assert "overlay_key" in missing_args["error"]


def test_toggle_curvature_missing_frame(mock_cdp, monkeypatch) -> None:
    monkeypatch.setenv(cdp.ENV_PORT, str(mock_cdp.port))
    monkeypatch.setattr(tools, "_listed_windows", lambda: _windows())
    mock_cdp.missing_curvature_frame = True
    out = tools.toggle_curvature(overlay_key=SPAWNED_KEY, status="")
    assert out["ok"] is False
    assert "frame" in out["error"]
    assert out["overlay_key"] == SPAWNED_KEY


def test_toggle_curvature_status_and_auto_bubble(tmp_path: Path, monkeypatch, mock_cdp) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    monkeypatch.setenv(cdp.ENV_PORT, str(mock_cdp.port))
    monkeypatch.setattr(tools, "_listed_windows", lambda: _windows())
    sock = str(tmp_path / "curve-bubble.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        toggled = tools.toggle_curvature(overlay_key=SPAWNED_KEY)
        assert toggled["ok"] is True
        assert toggled["status"] == "Toggling curvature"
        assert any(item["text"] == "Toggling curvature" for item in daemon.bubbles)

        set_curved = tools.toggle_curvature(overlay_key=SPAWNED_KEY, curved=True)
        assert set_curved["status"] == "Setting curvature"
        assert any(item["text"] == "Setting curvature" for item in daemon.bubbles)

        reset = tools.toggle_curvature(overlay_key=SPAWNED_KEY, reset=True)
        assert reset["status"] == "Setting curvature"

        custom = tools.toggle_curvature(
            overlay_key=SPAWNED_KEY, curved=False, status="Flattening window"
        )
        assert custom["status"] == "Flattening window"
        assert any(item["text"] == "Flattening window" for item in daemon.bubbles)

        quiet = tools.toggle_curvature(overlay_key=SPAWNED_KEY, status="")
        assert "status" not in quiet
        assert quiet.get("bubbles") is None

        tools.set_capture_preferences(auto_bubble=False)
        off = tools.toggle_curvature(overlay_key=SPAWNED_KEY)
        assert "status" not in off
        assert off.get("bubbles") is None
    finally:
        tools.set_client(None)
        daemon.stop()
