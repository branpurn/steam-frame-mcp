"""Universal freeze / unfreeze across windows, 3D models, callouts, and snapshots."""

from __future__ import annotations

from pathlib import Path

from steam_frame_mcp import tools
from steam_frame_mcp.daemon_client import DaemonClient
from steam_frame_mcp.freeze import is_window_frozen, reset_window_freezes
from steam_frame_mcp.snapshots import FrozenSnapshot, reset_store, set_store
from tests.mock_daemon import MockDaemon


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
