"""Universal freeze / unfreeze across windows, 3D models, callouts, and snapshots."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from steam_frame_mcp import dashboard_cdp as cdp
from steam_frame_mcp import tools
from steam_frame_mcp.daemon_client import DaemonClient
from steam_frame_mcp.dashboard_cdp import PARENT_HEAD, PARENT_RIGHT_HAND
from steam_frame_mcp.freeze import is_window_frozen, reset_window_freezes
from steam_frame_mcp.snapshots import FrozenSnapshot, reset_store, set_store
from steam_frame_mcp.spatial import WORLD_POSE_PARENT_TIMES_LOCAL, WORLD_POSE_UNCHANGED
from tests.mock_daemon import MockDaemon
from tests.test_dashboard_cdp import MockCDPServer

OVERLAY_KEY = "gamescope.gamescope-0.window.3"

# 90° yaw HMD: local -Z (ahead) is world -X.
_YAWED_HMD = [
    [0.0, 0.0, 1.0, 0.0],
    [0.0, 1.0, 0.0, 1.6],
    [-1.0, 0.0, 0.0, 0.0],
]
_LOCAL_XF = {
    "translation": {"x": 0.1, "y": -0.2, "z": -0.9},
    "rotation": {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0},
    "scale": {"x": 1.0, "y": 1.0, "z": 1.0},
}


def _start(tmp_path: Path) -> MockDaemon:
    sock = str(tmp_path / "freeze.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    return daemon


def _snapshot(tmp_path: Path, snapshot_id: str = "snap-freeze1") -> FrozenSnapshot:
    snap = FrozenSnapshot(
        snapshot_id=snapshot_id,
        created_at=1.0,
        source="vr_screenshot",
        preview_path=str(tmp_path / "preview.png"),
        stereo_path=None,
        width=8,
        height=8,
        hmd_pose={"position": {"x": 0.0, "y": 1.6, "z": 0.0}},
        pose_before={},
        pose_after={},
        motion={"moved": False},
        vfov_deg=85.0,
        hfov_deg=85.0,
        baseline_m=0.06956,
        stereo_layout="mono",
        has_stereo=False,
    )
    reset_store(tmp_path / "snaps").put(snap, persist=False)
    return snap


def test_freeze_unfreeze_3d_model(tmp_path: Path) -> None:
    daemon = _start(tmp_path)
    try:
        spawned = tools.spawn_3d_model(
            "unit_cube",
            x=0.0,
            y=1.2,
            z=-0.8,
            physics=True,
            velocity=[0.1, 0.4, 0.0],
            move_cursor=False,
        )
        assert spawned["ok"] is True
        model_id = spawned["id"]
        froze = tools.freeze(model_id, kind="model")
        assert froze["ok"] is True
        assert froze["frozen"] is True
        assert froze["kind"] == "model"
        assert daemon.models[model_id]["frozen"] is True
        assert daemon.models[model_id]["velocity"] == [0.0, 0.0, 0.0]
        state = tools.get_spatial_state()
        listed = next(item for item in state["models"] if item["id"] == model_id)
        assert listed["frozen"] is True
        tossed = tools.apply_impulse(model_id, [0.0, 3.0, 0.0])
        assert tossed["ok"] is False
        assert "frozen" in tossed["error"]
        physics = tools.set_object_physics(model_id, velocity=[0.0, 1.0, 0.0])
        assert physics["ok"] is False
        frozen = tools.list_frozen()
        assert frozen["ok"] is True
        assert any(item["id"] == model_id for item in frozen["models"])
        thawed = tools.unfreeze(model_id, kind="model")
        assert thawed["ok"] is True
        assert thawed["frozen"] is False
        assert daemon.models[model_id]["frozen"] is False
        tossed = tools.apply_impulse(model_id, [0.0, 3.0, 0.0])
        assert tossed["ok"] is True
        assert tossed["velocity"][1] == 3.0
    finally:
        tools.set_client(None)
        daemon.stop()


def test_freeze_unfreeze_callout(tmp_path: Path) -> None:
    daemon = _start(tmp_path)
    try:
        callout = tools.draw_callout("Stay", "put", move_cursor=False)
        assert callout["ok"] is True
        drawing_id = callout["id"]
        froze = tools.freeze(drawing_id, kind="callout")
        assert froze["ok"] is True
        assert froze["frozen"] is True
        assert daemon.drawings[drawing_id]["frozen"] is True
        state = tools.get_spatial_state()
        listed = next(item for item in state["drawings"] if item["id"] == drawing_id)
        assert listed["frozen"] is True
        frozen = tools.list_frozen()
        assert any(item.get("id") == drawing_id for item in frozen["callouts"])
        thawed = tools.unfreeze(target=drawing_id, kind="callout")
        assert thawed["frozen"] is False
        assert daemon.drawings[drawing_id]["frozen"] is False
    finally:
        tools.set_client(None)
        daemon.stop()


def test_freeze_unfreeze_snapshot(tmp_path: Path) -> None:
    daemon = _start(tmp_path)
    try:
        snap = _snapshot(tmp_path)
        listed = tools.list_spatial_snapshots()
        assert listed["snapshots"][0]["frozen"] is False
        froze = tools.freeze(snap.snapshot_id, kind="snapshot")
        assert froze["ok"] is True
        assert froze["frozen"] is True
        assert froze["persistent"] is True
        assert tools.list_spatial_snapshots()["snapshots"][0]["frozen"] is True
        frozen = tools.list_frozen()
        assert any(item["id"] == snap.snapshot_id for item in frozen["snapshots"])
        thawed = tools.unfreeze(snap.snapshot_id)
        assert thawed["frozen"] is False
        assert tools.list_spatial_snapshots()["snapshots"][0]["frozen"] is False
        assert tools.list_spatial_snapshots()["snapshots"][0]["persistent"] is True
    finally:
        tools.set_client(None)
        daemon.stop()
        set_store(None)


def test_freeze_unfreeze_window_clears_parent(monkeypatch) -> None:
    reset_window_freezes()
    detached: list[tuple[str, str]] = []

    def fake_follow(overlay_key: str, mode: str, **kwargs):
        detached.append((overlay_key, mode))
        return {"ok": True, "sParentDevice": "", "follow": mode}

    monkeypatch.setattr(tools, "apply_window_follow", fake_follow)
    windows = [
        {
            "window_id": 3,
            "overlay_key": "gamescope.gamescope-0.window.3",
            "title": "Term",
        }
    ]
    monkeypatch.setattr(tools, "_listed_windows", lambda: windows)
    monkeypatch.setattr(tools, "list_windows_impl", lambda: windows)
    froze = tools.freeze("gamescope.gamescope-0.window.3", kind="window")
    assert froze["ok"] is True
    assert froze["frozen"] is True
    assert froze["sParentDevice"] == ""
    assert detached == [("gamescope.gamescope-0.window.3", "world")]
    assert is_window_frozen("gamescope.gamescope-0.window.3")
    listed = tools.list_windows()
    assert listed["windows"][0]["frozen"] is True
    moved = tools.move_floating_window("gamescope.gamescope-0.window.3", follow="hmd")
    assert moved["ok"] is False
    assert moved["frozen"] is True
    frozen = tools.list_frozen()
    assert frozen["windows"][0]["overlay_key"] == "gamescope.gamescope-0.window.3"
    thawed = tools.unfreeze(window_id=3)
    assert thawed["frozen"] is False
    assert not is_window_frozen("gamescope.gamescope-0.window.3")
    assert tools.list_windows()["windows"][0]["frozen"] is False


def test_freeze_all_and_unknown_id(tmp_path: Path, monkeypatch) -> None:
    daemon = _start(tmp_path)
    try:
        monkeypatch.setattr(tools, "_listed_windows", lambda: [])
        monkeypatch.setattr(
            tools,
            "apply_window_follow",
            lambda *a, **k: {"ok": True, "sParentDevice": ""},
        )
        spawned = tools.spawn_3d_model("unit_cube", x=0.1, y=1.1, z=-0.6, move_cursor=False)
        callout = tools.draw_callout("Card", move_cursor=False)
        snap = _snapshot(tmp_path)
        all_frozen = tools.freeze(kind="all")
        assert all_frozen["ok"] is True
        assert all_frozen["count"] >= 3
        assert daemon.models[spawned["id"]]["frozen"] is True
        assert daemon.drawings[callout["id"]]["frozen"] is True
        assert tools.list_spatial_snapshots()["snapshots"][0]["frozen"] is True
        missing = tools.freeze("no-such-id")
        assert missing["ok"] is False
        thawed = tools.unfreeze(id="all")
        assert thawed["ok"] is True
        assert daemon.models[spawned["id"]]["frozen"] is False
        assert snap.snapshot_id
    finally:
        tools.set_client(None)
        daemon.stop()
        set_store(None)


def test_shutter_muted_by_default_during_pytest() -> None:
    muted = tools.play_shutter_sound()
    assert muted["played"] is False
    assert muted.get("muted") is True


def _window_row() -> list[dict[str, Any]]:
    return [{"window_id": 3, "overlay_key": OVERLAY_KEY, "title": "Term"}]


def _hmd_state(*, valid: bool = True, overlays: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "hmd": {
            "valid": valid,
            "position": {"x": 0.0, "y": 1.6, "z": 0.0},
            "orientation": {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0},
            "matrix": _YAWED_HMD,
        },
        "controllers": {
            "left": {"connected": False, "valid": False, "role": "left"},
            "right": {
                "connected": True,
                "valid": True,
                "role": "right",
                "pose": {
                    "valid": True,
                    "position": {"x": 0.3, "y": 1.5, "z": -0.2},
                    "orientation": {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0},
                    "matrix": [
                        [1.0, 0.0, 0.0, 0.3],
                        [0.0, 1.0, 0.0, 1.5],
                        [0.0, 0.0, 1.0, -0.2],
                    ],
                },
            },
        },
        "overlays": list(overlays or []),
    }


def test_freeze_hmd_pinned_snapshots_world_pose(monkeypatch) -> None:
    reset_window_freezes()
    written: dict[str, Any] = {}

    monkeypatch.setattr(
        tools,
        "inspect_floating_window",
        lambda key: {"ok": True, "xf": dict(_LOCAL_XF), "sParentDevice": PARENT_HEAD},
    )

    def fake_follow(overlay_key: str, mode: str, **kwargs):
        written["overlay_key"] = overlay_key
        written["mode"] = mode
        written["kwargs"] = kwargs
        xf = {
            "translation": kwargs.get("translation"),
            "rotation": kwargs.get("rotation"),
            "scale": kwargs.get("scale") or _LOCAL_XF["scale"],
        }
        return {"ok": True, "sParentDevice": "", "follow": mode, "xfTransform": xf}

    monkeypatch.setattr(tools, "apply_window_follow", fake_follow)
    monkeypatch.setattr(
        tools, "_daemon_call", lambda method, *a, **k: _hmd_state()
    )
    monkeypatch.setattr(tools, "_listed_windows", lambda: _window_row())
    monkeypatch.setattr(tools, "list_windows_impl", lambda: _window_row())

    froze = tools.freeze(OVERLAY_KEY, kind="window", status="")
    assert froze["ok"] is True
    assert froze["frozen"] is True
    assert froze["sParentDevice"] == ""
    assert froze["previous_parent_device"] == PARENT_HEAD
    assert froze["world_pose_snapshotted"] is True
    assert froze["world_pose_source"] == WORLD_POSE_PARENT_TIMES_LOCAL
    assert froze["world_position"]["x"] == pytest.approx(-0.9)
    assert froze["world_position"]["y"] == pytest.approx(1.4)
    assert froze["world_position"]["z"] == pytest.approx(-0.1)
    assert written["mode"] == "world"
    trans = written["kwargs"]["translation"]
    assert trans["x"] == pytest.approx(-0.9)
    assert trans["y"] == pytest.approx(1.4)
    assert trans["z"] == pytest.approx(-0.1)
    assert trans != _LOCAL_XF["translation"]


def test_freeze_hand_pinned_and_parent_unavailable_fallback(monkeypatch) -> None:
    reset_window_freezes()
    written: dict[str, Any] = {}
    local = {
        "translation": {"x": 0.0, "y": 0.0, "z": -0.3},
        "rotation": {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0},
        "scale": {"x": 1.0, "y": 1.0, "z": 1.0},
    }

    monkeypatch.setattr(
        tools,
        "inspect_floating_window",
        lambda key: {"ok": True, "xf": local, "sParentDevice": PARENT_RIGHT_HAND},
    )

    def fake_follow(overlay_key: str, mode: str, **kwargs):
        written["kwargs"] = kwargs
        return {
            "ok": True,
            "sParentDevice": "",
            "follow": mode,
            "xfTransform": {
                "translation": kwargs.get("translation") or local["translation"],
                "rotation": kwargs.get("rotation") or local["rotation"],
                "scale": kwargs.get("scale") or local["scale"],
            },
        }

    monkeypatch.setattr(tools, "apply_window_follow", fake_follow)
    monkeypatch.setattr(tools, "_daemon_call", lambda method, *a, **k: _hmd_state())
    monkeypatch.setattr(tools, "_listed_windows", lambda: _window_row())

    froze = tools.freeze(OVERLAY_KEY, kind="window", status="")
    assert froze["ok"] is True
    assert froze["previous_parent_device"] == PARENT_RIGHT_HAND
    assert froze["world_pose_snapshotted"] is True
    assert froze["world_position"]["x"] == pytest.approx(0.3)
    assert froze["world_position"]["y"] == pytest.approx(1.5)
    assert froze["world_position"]["z"] == pytest.approx(-0.5)
    assert written["kwargs"]["translation"]["z"] == pytest.approx(-0.5)

    reset_window_freezes()
    written.clear()
    monkeypatch.setattr(
        tools,
        "inspect_floating_window",
        lambda key: {"ok": True, "xf": dict(_LOCAL_XF), "sParentDevice": PARENT_HEAD},
    )
    monkeypatch.setattr(
        tools,
        "_daemon_call",
        lambda method, *a, **k: {"hmd": {"valid": False}, "overlays": [], "controllers": {}},
    )
    missing = tools.freeze(OVERLAY_KEY, kind="window", status="")
    assert missing["ok"] is True
    assert missing["sParentDevice"] == ""
    assert missing["world_pose_snapshotted"] is False
    assert missing["detach_warning"]
    assert "translation" not in written["kwargs"]


def test_freeze_world_space_leaves_xf_untouched(monkeypatch) -> None:
    reset_window_freezes()
    world_xf = {
        "translation": {"x": 0.2, "y": 1.2, "z": -0.8},
        "rotation": {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0},
        "scale": {"x": 1.5, "y": 1.5, "z": 1.5},
    }
    follow_calls: list[tuple] = []
    monkeypatch.setattr(
        tools,
        "inspect_floating_window",
        lambda key: {"ok": True, "xf": world_xf, "sParentDevice": ""},
    )

    def fake_follow(*args, **kwargs):
        follow_calls.append((args, kwargs))
        return {"ok": True, "sParentDevice": "", "follow": "world"}

    monkeypatch.setattr(tools, "apply_window_follow", fake_follow)
    monkeypatch.setattr(tools, "_daemon_call", lambda *a, **k: _hmd_state())
    monkeypatch.setattr(tools, "_listed_windows", lambda: _window_row())

    froze = tools.freeze(OVERLAY_KEY, kind="window", status="")
    assert froze["ok"] is True
    assert froze["sParentDevice"] == ""
    assert froze["previous_parent_device"] == ""
    assert froze["world_pose_snapshotted"] is False
    assert froze["world_pose_source"] == WORLD_POSE_UNCHANGED
    assert froze["xfTransform"]["translation"] == world_xf["translation"]
    assert froze["xfTransform"]["scale"] == world_xf["scale"]
    assert follow_calls == []


def test_freeze_hmd_pinned_via_mock_cdp(monkeypatch) -> None:
    reset_window_freezes()
    server = MockCDPServer()
    server.start()
    monkeypatch.setenv(cdp.ENV_PORT, str(server.port))
    server.existing_parent = PARENT_HEAD
    server.existing_xf = dict(_LOCAL_XF)
    monkeypatch.setattr(tools, "_daemon_call", lambda method, *a, **k: _hmd_state())
    monkeypatch.setattr(tools, "_listed_windows", lambda: _window_row())
    monkeypatch.setattr(tools, "_avatar_glide", lambda *a, **k: None)
    try:
        froze = tools.freeze(OVERLAY_KEY, kind="window", status="")
        assert froze["ok"] is True
        assert froze["sParentDevice"] == ""
        assert froze["previous_parent_device"] == PARENT_HEAD
        assert froze["world_pose_snapshotted"] is True
        assert server.existing_parent == ""
        trans = server.existing_xf["translation"]
        assert trans["x"] == pytest.approx(-0.9)
        assert trans["y"] == pytest.approx(1.4)
        assert trans["z"] == pytest.approx(-0.1)
        parent_payloads = [p for p in server.payloads if "parentDevice" in p]
        assert parent_payloads[-1]["parentDevice"] == ""
        assert parent_payloads[-1]["translation"]["x"] == pytest.approx(-0.9)
    finally:
        server.stop()
        reset_window_freezes()
