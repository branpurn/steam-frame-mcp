"""Native HMD parenting for floating windows: 1-call sParentDevice attach."""

from __future__ import annotations

import pytest

from steam_frame_mcp import dashboard_cdp as cdp
from steam_frame_mcp import tools
from steam_frame_mcp.dashboard_cdp import PARENT_HEAD
from steam_frame_mcp.window_follow import (
    DEFAULT_HMD_OFFSET,
    FOLLOW_HMD,
    FOLLOW_WORLD,
    apply_window_follow,
    normalize_follow,
    resolve_head_offset,
)
from tests.test_dashboard_cdp import MockCDPServer


@pytest.fixture
def mock_cdp(monkeypatch):
    server = MockCDPServer()
    server.start()
    monkeypatch.setenv(cdp.ENV_PORT, str(server.port))
    try:
        yield server
    finally:
        server.stop()


def test_normalize_follow_and_offset() -> None:
    assert normalize_follow(None) == FOLLOW_WORLD
    assert normalize_follow("HMD") == FOLLOW_HMD
    assert normalize_follow("head") == FOLLOW_HMD
    assert normalize_follow("hmd_lazy") == FOLLOW_HMD
    with pytest.raises(ValueError, match="follow"):
        normalize_follow("belt")
    assert resolve_head_offset() == DEFAULT_HMD_OFFSET
    off = resolve_head_offset(offset_z=-0.9)
    assert off.x == pytest.approx(DEFAULT_HMD_OFFSET.x)
    assert off.z == pytest.approx(-0.9)


def test_apply_window_follow_hmd_one_call(mock_cdp) -> None:
    attached = apply_window_follow(
        "gamescope.gamescope-0.window.3",
        "hmd",
        offset=resolve_head_offset(offset_x=0.1, offset_y=-0.2, offset_z=-0.9),
    )
    assert attached["ok"] is True
    assert attached["follow"] == FOLLOW_HMD
    assert attached["sParentDevice"] == PARENT_HEAD
    xf = attached["xfTransform"]
    assert xf["translation"] == {"x": 0.1, "y": -0.2, "z": -0.9}
    assert xf["rotation"] == {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}
    assert xf["scale"] == {"x": 1.0, "y": 1.0, "z": 1.0}
    parent_evals = [e for e in mock_cdp.evaluated if "sParentDevice" in e and "setState" in e]
    assert len(parent_evals) == 1


def test_apply_window_follow_hmd_lazy_maps_to_native_hmd(mock_cdp) -> None:
    attached = apply_window_follow("gamescope.gamescope-0.window.3", "hmd_lazy")
    assert attached["ok"] is True
    assert attached["follow"] == FOLLOW_HMD
    assert attached["sParentDevice"] == PARENT_HEAD
    assert attached["follow_offset"]["z"] == pytest.approx(DEFAULT_HMD_OFFSET.z)


def test_apply_window_follow_world_clears_parent(mock_cdp) -> None:
    apply_window_follow("gamescope.gamescope-0.window.3", "hmd")
    cleared = apply_window_follow(
        "gamescope.gamescope-0.window.3",
        "world",
        translation={"x": 0.2, "y": 1.2, "z": -0.8},
    )
    assert cleared["ok"] is True
    assert cleared["follow"] == FOLLOW_WORLD
    assert cleared["sParentDevice"] == ""
    assert cleared["xfTransform"]["translation"] == {"x": 0.2, "y": 1.2, "z": -0.8}
    assert cleared["xfTransform"]["scale"] == {"x": 1.0, "y": 1.0, "z": 1.0}
    assert mock_cdp.payloads[-1]["parentDevice"] == ""


def test_tools_move_follow_hmd_and_world(mock_cdp, monkeypatch) -> None:
    monkeypatch.setenv(cdp.ENV_PORT, str(mock_cdp.port))
    monkeypatch.setattr(tools, "_avatar_glide", lambda *a, **k: None)
    started = tools.move_floating_window(
        "gamescope.gamescope-0.window.3", follow="hmd", move_cursor=False
    )
    assert started["ok"] is True
    assert started["follow"] == FOLLOW_HMD
    assert started["sParentDevice"] == PARENT_HEAD
    assert started["xfTransform"]["translation"]["z"] == pytest.approx(DEFAULT_HMD_OFFSET.z)
    assert started["xfTransform"]["scale"] == {"x": 1.0, "y": 1.0, "z": 1.0}

    monkeypatch.setattr(tools, "_daemon_call", lambda *_a, **_k: {"overlays": []})
    monkeypatch.setattr(tools, "_listed_windows", lambda: [])
    stopped = tools.move_floating_window(
        "gamescope.gamescope-0.window.3",
        follow="world",
        x=0.2,
        y=1.2,
        z=-0.8,
        move_cursor=False,
    )
    assert stopped.get("follow") == FOLLOW_WORLD
    assert stopped["sParentDevice"] == ""
    assert stopped["xfTransform"]["translation"] == {"x": 0.2, "y": 1.2, "z": -0.8}
    assert stopped["xfTransform"]["scale"]["x"] == pytest.approx(1.0)


def test_tools_move_follow_world_without_pose_preserves_xf(mock_cdp, monkeypatch) -> None:
    monkeypatch.setenv(cdp.ENV_PORT, str(mock_cdp.port))
    monkeypatch.setattr(tools, "_avatar_glide", lambda *a, **k: None)
    mock_cdp.existing_xf["scale"] = {"x": 2.0, "y": 2.0, "z": 2.0}
    mock_cdp.existing_parent = PARENT_HEAD
    stopped = tools.move_floating_window(
        "gamescope.gamescope-0.window.3", follow="world", move_cursor=False
    )
    assert stopped["ok"] is True
    assert stopped["sParentDevice"] == ""
    assert stopped["xfTransform"]["scale"] == {"x": 2.0, "y": 2.0, "z": 2.0}
    assert stopped["xfTransform"]["translation"]["z"] == pytest.approx(-0.06)
