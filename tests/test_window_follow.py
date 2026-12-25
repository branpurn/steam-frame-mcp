"""Floating-window HMD follow controller: pose math, skip, and auto-stop."""

from __future__ import annotations

from typing import Any

import pytest

from steam_frame_mcp.spatial import Vec3
from steam_frame_mcp.window_follow import (
    DEFAULT_HMD_OFFSET,
    FOLLOW_HMD,
    FOLLOW_HMD_LAZY,
    FOLLOW_WORLD,
    FollowSession,
    WindowFollowController,
    compute_follow_pose,
    follow_controller,
    normalize_follow,
    resolve_head_offset,
    should_skip_delta,
    step_lazy_follow,
    xf_moved_externally,
)


def _hmd(x: float = 0.0, y: float = 1.6, z: float = 0.0, yaw: float = 0.0) -> dict[str, Any]:
    import math

    c = math.cos(yaw)
    s = math.sin(yaw)
    return {
        "valid": True,
        "position": {"x": x, "y": y, "z": z},
        "orientation": {"w": math.cos(yaw / 2.0), "x": 0.0, "y": math.sin(yaw / 2.0), "z": 0.0},
        "matrix": [
            [c, 0.0, -s, x],
            [0.0, 1.0, 0.0, y],
            [s, 0.0, c, z],
        ],
    }


def test_normalize_follow_and_offset() -> None:
    assert normalize_follow(None) == FOLLOW_WORLD
    assert normalize_follow("HMD") == FOLLOW_HMD
    assert normalize_follow("head") == FOLLOW_HMD
    with pytest.raises(ValueError, match="follow"):
        normalize_follow("belt")
    assert resolve_head_offset() == DEFAULT_HMD_OFFSET
    off = resolve_head_offset(offset_z=-0.9)
    assert off.x == pytest.approx(DEFAULT_HMD_OFFSET.x)
    assert off.z == pytest.approx(-0.9)


def test_hmd_follow_is_parent_times_offset() -> None:
    pose = compute_follow_pose(FOLLOW_HMD, _hmd(), DEFAULT_HMD_OFFSET)
    assert pose is not None
    trans, rot, _state = pose
    assert trans["x"] == pytest.approx(0.0, abs=1e-6)
    assert trans["y"] == pytest.approx(1.6 + DEFAULT_HMD_OFFSET.y, abs=1e-6)
    assert trans["z"] == pytest.approx(DEFAULT_HMD_OFFSET.z, abs=1e-6)
    assert rot["w"] == pytest.approx(1.0, abs=1e-6)


def test_hmd_lazy_deadzone_skips_small_yaw() -> None:
    offset = DEFAULT_HMD_OFFSET
    first = compute_follow_pose(FOLLOW_HMD_LAZY, _hmd(), offset)
    assert first is not None
    trans0, _rot0, state = first
    import math

    small = compute_follow_pose(
        FOLLOW_HMD_LAZY,
        _hmd(yaw=math.radians(8.0)),
        offset,
        state,
        dt=0.04,
    )
    assert small is not None
    trans1, _rot1, _state1 = small
    assert trans1["x"] == pytest.approx(trans0["x"], abs=0.02)
    assert trans1["z"] == pytest.approx(trans0["z"], abs=0.02)


def test_hmd_lazy_eases_after_deadzone() -> None:
    import math

    offset = DEFAULT_HMD_OFFSET
    first = compute_follow_pose(FOLLOW_HMD_LAZY, _hmd(), offset)
    assert first is not None
    trans0, _rot0, state = first
    yawed = _hmd(yaw=math.radians(40.0))
    stepped = step_lazy_follow(
        state,
        {
            "position": Vec3(0.0, 1.6, 0.0),
            "matrix": yawed["matrix"],
            "orientation": yawed["orientation"],
        },
        offset,
        dt=0.2,
    )
    trans1, _rot1, _st = stepped
    assert abs(trans1["x"] - trans0["x"]) > 0.05


def test_should_skip_tiny_deltas() -> None:
    t0 = {"x": 0.0, "y": 1.4, "z": -1.2}
    r0 = {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}
    t1 = {"x": 0.002, "y": 1.4, "z": -1.201}
    assert should_skip_delta(t0, r0, t1, r0)
    t2 = {"x": 0.2, "y": 1.4, "z": -1.2}
    assert not should_skip_delta(t0, r0, t2, r0)
    assert not should_skip_delta(None, None, t0, r0)


def test_session_skips_then_writes_and_stops_on_world() -> None:
    writes: list[tuple[str, dict[str, float]]] = []

    def move(key: str, trans: dict[str, float], rot: dict[str, float]) -> dict[str, Any]:
        writes.append((key, dict(trans)))
        return {"ok": True, "new_xf": {"translation": trans, "rotation": rot}}

    session = FollowSession(
        "gamescope.gamescope-0.window.9",
        FOLLOW_HMD,
        DEFAULT_HMD_OFFSET,
        get_hmd=lambda: _hmd(),
        move_fn=move,
        inspect_fn=lambda _k: {"ok": True, "xf": {"translation": session.last_translation or {}}, "dock_location": 4},
        exists_fn=lambda _k: True,
    )
    assert session.tick(0.04) is None
    assert session.writes == 1
    assert session.tick(0.04) is None
    assert session.skips >= 1
    assert len(writes) == 1
    session.stop("world")
    assert session.tick(0.04) == "world"


def test_session_stops_when_window_missing() -> None:
    session = FollowSession(
        "gamescope.gamescope-0.window.gone",
        FOLLOW_HMD,
        DEFAULT_HMD_OFFSET,
        get_hmd=lambda: _hmd(),
        move_fn=lambda *_a: {"ok": True},
        exists_fn=lambda _k: False,
    )
    assert session.tick(0.04) == "closed"


def test_session_stops_on_manual_move() -> None:
    written = {"x": 0.0, "y": 1.45, "z": -1.2}

    def inspect(_key: str) -> dict[str, Any]:
        return {
            "ok": True,
            "dock_location": 4,
            "xf": {"translation": {"x": 0.5, "y": 1.0, "z": -0.2}, "rotation": {"w": 1, "x": 0, "y": 0, "z": 0}},
        }

    session = FollowSession(
        "gamescope.gamescope-0.window.9",
        FOLLOW_HMD,
        DEFAULT_HMD_OFFSET,
        get_hmd=lambda: _hmd(),
        move_fn=lambda *_a: {"ok": True},
        inspect_fn=inspect,
        exists_fn=lambda _k: True,
    )
    session.last_translation = written
    session.last_rotation = {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}
    assert xf_moved_externally(session.last_translation, session.last_rotation, inspect("k"))
    assert session.tick(0.04) == "manual_move"


def test_controller_replace_and_world_stop() -> None:
    ctrl = WindowFollowController()
    moves: list[str] = []
    ctrl.set_hooks(
        get_hmd=lambda: _hmd(),
        move_fn=lambda key, trans, rot: moves.append(key) or {"ok": True},
        inspect_fn=lambda _k: {"ok": True, "dock_location": 4, "xf": {}},
        exists_fn=lambda _k: True,
    )
    started = ctrl.start("gamescope.gamescope-0.window.1", FOLLOW_HMD, threaded=False)
    assert started["ok"] is True
    assert started["follow"] == FOLLOW_HMD
    session = ctrl.session("gamescope.gamescope-0.window.1")
    assert session is not None
    session.tick(0.04)
    assert moves
    replaced = ctrl.start("gamescope.gamescope-0.window.1", FOLLOW_HMD_LAZY, threaded=False)
    assert replaced["follow"] == FOLLOW_HMD_LAZY
    assert session.stop_event.is_set()
    stopped = ctrl.start("gamescope.gamescope-0.window.1", FOLLOW_WORLD, threaded=False)
    assert stopped["follow"] == FOLLOW_WORLD
    assert stopped["stopped"] is True
    assert ctrl.session("gamescope.gamescope-0.window.1") is None
    ctrl.stop_all()
    ctrl.clear_hooks()


def test_session_stops_on_redock() -> None:
    session = FollowSession(
        "gamescope.gamescope-0.window.9",
        FOLLOW_HMD,
        DEFAULT_HMD_OFFSET,
        get_hmd=lambda: _hmd(),
        move_fn=lambda *_a: {"ok": True},
        inspect_fn=lambda _k: {"ok": True, "dock_location": 2, "xf": {}},
        exists_fn=lambda _k: True,
    )
    assert session.tick(0.04) == "redocked"


def test_tools_move_follow_world_stops(monkeypatch) -> None:
    from steam_frame_mcp import tools

    follow_controller.stop_all()
    follow_controller.set_hooks(
        get_hmd=lambda: _hmd(),
        move_fn=lambda *_a, **_k: {"ok": True},
        inspect_fn=lambda _k: {"ok": True, "dock_location": 4},
        exists_fn=lambda _k: True,
    )
    started = tools.move_floating_window("gamescope.gamescope-0.window.3", follow="hmd")
    assert started["ok"] is True
    assert started["follow"] == FOLLOW_HMD
    monkeypatch.setattr(tools, "_daemon_call", lambda *_a, **_k: {"overlays": []})
    monkeypatch.setattr(tools, "_listed_windows", lambda: [])
    monkeypatch.setattr(
        tools,
        "move_floating_window_cdp",
        lambda *_a, **_k: {"ok": True, "old_xf": {}, "new_xf": {"translation": {"x": 0.2, "y": 1.2, "z": -0.8}}},
    )
    stopped = tools.move_floating_window(
        "gamescope.gamescope-0.window.3", follow="world", x=0.2, y=1.2, z=-0.8
    )
    assert stopped.get("follow") == FOLLOW_WORLD
    assert follow_controller.session("gamescope.gamescope-0.window.3") is None
    follow_controller.stop_all()
    follow_controller.clear_hooks()
