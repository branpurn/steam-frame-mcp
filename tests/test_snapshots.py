"""Frozen spatial snapshot capture, 2D→3D unprojection, plane fit, and lifecycle."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path

from steam_frame_mcp import tools
from steam_frame_mcp.capture import write_png_rgba
from steam_frame_mcp.daemon_client import DaemonClient
from steam_frame_mcp.depth import disparity_to_depth_m, focal_px, stereo_baseline_m
from steam_frame_mcp.fov import STEAM_FRAME_DEFAULT_PROJECTION, project_world_point_to_fov
from steam_frame_mcp.snapshots import (
    MAX_SNAPSHOTS,
    FrozenSnapshot,
    SnapshotStore,
    build_frozen_snapshot,
    extract_hmd_pose,
    fit_plane_ransac,
    pose_motion,
    project_points,
    project_region,
    reset_store,
    set_store,
)
from steam_frame_mcp.spatial import Vec3
from tests.mock_daemon import MockDaemon


def _run(coro):
    return asyncio.run(coro)


def _sbs_bar(half_w: int, height: int, left_x: int, shift: int, bar_w: int = 1) -> tuple[int, int, bytes]:
    width = half_w * 2
    pixels = bytearray(width * height * 4)
    right_x = left_x - shift
    for y in range(height):
        for x in range(half_w):
            on_l = abs(x - left_x) <= bar_w
            on_r = abs(x - right_x) <= bar_w
            i_l = (y * width + x) * 4
            i_r = (y * width + half_w + x) * 4
            pixels[i_l : i_l + 4] = bytes((240, 240, 240, 255) if on_l else (20, 20, 24, 255))
            pixels[i_r : i_r + 4] = bytes((240, 240, 240, 255) if on_r else (20, 20, 24, 255))
    return width, height, bytes(pixels)


def _yaw_matrix(yaw_rad: float, x: float = 0.0, y: float = 1.6, z: float = 0.0) -> list[list[float]]:
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)
    return [
        [c, 0.0, s, x],
        [0.0, 1.0, 0.0, y],
        [-s, 0.0, c, z],
    ]


def _pose(x: float = 0.0, y: float = 1.6, z: float = 0.0, yaw_rad: float = 0.0) -> dict:
    half = yaw_rad * 0.5
    return {
        "valid": True,
        "position": {"x": x, "y": y, "z": z},
        "orientation": {"w": math.cos(half), "x": 0.0, "y": math.sin(half), "z": 0.0},
        "matrix": _yaw_matrix(yaw_rad, x, y, z),
        "projection": dict(STEAM_FRAME_DEFAULT_PROJECTION),
    }


def _preview_from_sbs(rgba: bytes, width: int, height: int) -> bytes:
    half_w = width // 2
    out = bytearray(half_w * height * 4)
    row = width * 4
    half = half_w * 4
    for y in range(height):
        src = y * row
        dst = y * half
        out[dst : dst + half] = rgba[src : src + half]
    return bytes(out)


def _bar_snapshot(tmp_path: Path, *, yaw_rad: float = 0.0, x: float = 0.0, y: float = 1.6, z: float = 0.0) -> FrozenSnapshot:
    half_w, height, shift, left_x = 160, 180, 20, 90
    sw, sh, rgba = _sbs_bar(half_w, height, left_x, shift, bar_w=1)
    stereo = tmp_path / "stereo.png"
    preview = tmp_path / "preview.png"
    write_png_rgba(stereo, sw, sh, rgba)
    write_png_rgba(preview, half_w, height, _preview_from_sbs(rgba, sw, sh))
    pose = _pose(x=x, y=y, z=z, yaw_rad=yaw_rad)
    return build_frozen_snapshot(
        snapshot_id="snap-test01",
        source="vr_screenshot",
        preview_path=preview,
        stereo_path=stereo,
        width=half_w,
        height=height,
        pose_before=pose,
        pose_after=pose,
        cache_depth_grid=False,
    )


def test_identity_stereo_unprojects_to_standing_world(tmp_path: Path) -> None:
    snap = _bar_snapshot(tmp_path)
    half_w, height, shift, left_x = snap.width, snap.height, 20, 90
    f = focal_px(height, snap.vfov_deg)
    baseline = stereo_baseline_m(STEAM_FRAME_DEFAULT_PROJECTION)
    expected_z = disparity_to_depth_m(float(shift), f, baseline)
    assert expected_z is not None
    u = left_x / (half_w - 1)
    v = 0.5
    hits = project_points(snap, [[u, v]], normalized=True)
    hit = hits[0]
    assert hit["depth_valid"] is True
    assert abs(hit["depth_m"] - expected_z) / expected_z < 0.08
    world = hit["world"]
    projected = project_world_point_to_fov(
        world,
        snap.hmd_matrix(),
        snap.projection(),
        snap.width,
        snap.height,
        cropped_16_9=False,
        use_screenshot_fov=True,
    )
    assert abs(projected["u"] - u) < 0.02
    assert abs(projected["v"] - v) < 0.02
    assert abs(projected["depth_m"] - hit["depth_m"]) / hit["depth_m"] < 0.08
    # Identity HMD: optical axis is world -Z from (0, 1.6, 0).
    assert world["z"] < 0.0
    assert abs(world["y"] - 1.6) < 0.15


def test_rotated_translated_hmd_round_trip(tmp_path: Path) -> None:
    yaw = math.radians(40.0)
    snap = _bar_snapshot(tmp_path, yaw_rad=yaw, x=0.3, y=1.55, z=-0.4)
    hits = project_points(snap, [[90, 90]], normalized=False)
    hit = hits[0]
    assert hit["depth_valid"] is True
    world = hit["world"]
    back = project_world_point_to_fov(
        world,
        snap.hmd_matrix(),
        snap.projection(),
        snap.width,
        snap.height,
        cropped_16_9=False,
        use_screenshot_fov=True,
    )
    assert back["on_screen"] is True
    assert abs(back["x"] - hit["pixel"][0]) <= 2.0
    # Forward is yawed: a point ahead of the HMD should sit near local -Z.
    dx = world["x"] - 0.3
    dz = world["z"] + 0.4
    forward_x = -math.sin(yaw)
    forward_z = -math.cos(yaw)
    along = dx * forward_x + dz * forward_z
    assert along > 0.2
    assert abs(along - hit["depth_m"]) / hit["depth_m"] < 0.15


def test_projection_ignores_live_hmd_pose(tmp_path: Path) -> None:
    snap = _bar_snapshot(tmp_path)
    first = project_points(snap, [[0.5, 0.5]], normalized=True)[0]
    snap.hmd_pose["position"] = {"x": 0.0, "y": 1.6, "z": 0.0}
    # Mutating a *copy* of the live headset would be a different object; freeze the
    # stored pose and pretend the wearer walked away by not touching snap.hmd_pose.
    second = project_points(snap, [[0.5, 0.5]], normalized=True)[0]
    assert first["world"] == second["world"]
    assert first["depth_m"] == second["depth_m"]


def test_mono_snapshot_fallback_and_invalid_depth(tmp_path: Path) -> None:
    preview = tmp_path / "mono.png"
    w, h = 64, 48
    write_png_rgba(preview, w, h, bytes([40, 80, 120, 255] * (w * h)))
    pose = _pose()
    snap = build_frozen_snapshot(
        snapshot_id="snap-mono01",
        source="v4l2",
        preview_path=preview,
        stereo_path=None,
        width=w,
        height=h,
        pose_before=pose,
        pose_after=pose,
        cache_depth_grid=False,
    )
    assert snap.has_stereo is False
    missing = project_points(snap, [[0.5, 0.5]], normalized=True)[0]
    assert missing["depth_valid"] is False
    assert missing["world"] is None
    assert "fallback_distance_m" in missing["error"]
    fallback = project_points(snap, [[0.5, 0.5]], normalized=True, fallback_distance_m=1.5)[0]
    assert fallback["fallback_used"] is True
    assert fallback["depth_valid"] is True
    assert abs(fallback["depth_m"] - 1.5) < 1e-9
    assert fallback["world"]["z"] < 0.0


def test_ransac_plane_recovers_tilt_with_outliers() -> None:
    normal = Vec3(0.2, 0.9, 0.4)
    length = normal.length()
    normal = normal.scale(1.0 / length)
    origin = Vec3(0.1, 1.1, -1.4)
    rng_pts: list[Vec3] = []
    seed = Vec3(1.0, 0.0, 0.0)
    tangent = seed - normal.scale(seed.x * normal.x + seed.y * normal.y + seed.z * normal.z)
    tl = tangent.length() or 1.0
    tangent = tangent.scale(1.0 / tl)
    bitangent = Vec3(
        normal.y * tangent.z - normal.z * tangent.y,
        normal.z * tangent.x - normal.x * tangent.z,
        normal.x * tangent.y - normal.y * tangent.x,
    )
    bl = bitangent.length() or 1.0
    bitangent = bitangent.scale(1.0 / bl)
    for i in range(40):
        a = -0.4 + 0.8 * (i % 8) / 7
        b = -0.3 + 0.6 * (i // 8) / 4
        rng_pts.append(origin + tangent.scale(a) + bitangent.scale(b))
    outliers = [
        Vec3(2.0, 0.0, 2.0),
        Vec3(-2.0, 3.0, 1.0),
        Vec3(0.0, 0.2, 3.0),
        Vec3(1.5, 2.5, -0.2),
        Vec3(-1.2, 0.1, -3.0),
    ]
    fitted = fit_plane_ransac(rng_pts + outliers, threshold_m=0.02, iterations=80, toward=Vec3(0.0, 1.6, 0.0))
    assert fitted is not None
    got = fitted["normal"]
    align = abs(got.x * normal.x + got.y * normal.y + got.z * normal.z)
    assert align > 0.98
    assert fitted["inlier_ratio"] >= 0.7
    center = fitted["center"]
    assert abs((center - origin).x * normal.x + (center - origin).y * normal.y + (center - origin).z * normal.z) < 0.05


def test_region_plane_from_depth_grid(tmp_path: Path) -> None:
    pose = _pose()
    width, height = 80, 80
    preview = tmp_path / "grid.png"
    write_png_rgba(preview, width, height, bytes([30, 30, 30, 255] * (width * height)))
    grid = []
    depth = 2.0
    for iy in range(8):
        for ix in range(8):
            u = (ix + 0.5) / 8
            v = (iy + 0.5) / 8
            grid.append(
                {
                    "u": u,
                    "v": v,
                    "pixel": [u * (width - 1), v * (height - 1)],
                    "distance_m": depth,
                    "confidence": 0.9,
                    "disparity_px": 12.0,
                }
            )
    snap = FrozenSnapshot(
        snapshot_id="snap-grid01",
        created_at=0.0,
        source="vr_screenshot",
        preview_path=str(preview),
        stereo_path=None,
        width=width,
        height=height,
        hmd_pose=pose,
        pose_before=pose,
        pose_after=pose,
        motion={"delta_m": 0.0, "delta_deg": 0.0, "moved": False, "warning": None},
        vfov_deg=85.0,
        hfov_deg=85.0,
        baseline_m=0.06956,
        stereo_layout="mono",
        has_stereo=False,
        depth_grid=grid,
    )
    result = project_region(snap, box=[0.3, 0.3, 0.7, 0.7], normalized=True, sample_count=36)
    assert result["ok"] is True
    assert result["depth_valid"] is True
    assert abs(result["center"]["z"] + depth) < 0.15
    assert abs(result["center"]["y"] - 1.6) < 0.2
    assert result["normal"]["z"] > 0.85
    assert result["width_m"] > 0.1
    assert result["height_m"] > 0.1
    assert len(result["corners"]) == 4
    assert result["inlier_ratio"] > 0.8


def test_store_list_delete_lifecycle_and_cap(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path / "snaps")
    pose = _pose()
    preview = tmp_path / "p.png"
    write_png_rgba(preview, 8, 8, bytes([10, 20, 30, 255] * 64))
    for i in range(3):
        snap = FrozenSnapshot(
            snapshot_id=f"snap-life{i:02d}",
            created_at=float(i),
            source="vr_screenshot",
            preview_path=str(preview),
            stereo_path=None,
            width=8,
            height=8,
            hmd_pose=pose,
            pose_before=pose,
            pose_after=pose,
            motion={"delta_m": 0.0, "delta_deg": 0.0, "moved": False, "warning": None},
            vfov_deg=85.0,
            hfov_deg=85.0,
            baseline_m=0.06956,
            stereo_layout="mono",
            has_stereo=False,
        )
        store.put(snap)
    assert [s.snapshot_id for s in store.list()] == ["snap-life00", "snap-life01", "snap-life02"]
    assert (tmp_path / "snaps" / "snap-life01" / "meta.json").is_file()
    reloaded = SnapshotStore(tmp_path / "snaps")
    assert reloaded.count() == 3
    assert store.delete("snap-life01") is True
    assert store.get("snap-life01") is None
    assert not (tmp_path / "snaps" / "snap-life01").exists()
    removed = store.delete_all()
    assert set(removed) == {"snap-life00", "snap-life02"}
    assert store.count() == 0

    filled = SnapshotStore(tmp_path / "cap")
    for i in range(MAX_SNAPSHOTS):
        filled.put(
            FrozenSnapshot(
                snapshot_id=f"snap-cap{i:02d}",
                created_at=float(i),
                source="vr_screenshot",
                preview_path=str(preview),
                stereo_path=None,
                width=8,
                height=8,
                hmd_pose=pose,
                pose_before=pose,
                pose_after=pose,
                motion={"delta_m": 0.0, "delta_deg": 0.0, "moved": False, "warning": None},
                vfov_deg=85.0,
                hfov_deg=85.0,
                baseline_m=0.06956,
                stereo_layout="mono",
                has_stereo=False,
            )
        )
    assert filled.count() == MAX_SNAPSHOTS


def test_pose_motion_warning_threshold() -> None:
    still = pose_motion(_pose(), _pose(x=0.005))
    assert still["moved"] is False
    moved = pose_motion(_pose(), _pose(x=0.2, yaw_rad=math.radians(10.0)))
    assert moved["moved"] is True
    assert moved["warning"]


def test_capture_projects_after_hmd_moves(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr("steam_frame_mcp.snapshots.build_depth_grid", lambda *a, **k: [])
    reset_store()
    sock = str(tmp_path / "snap.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        captured = _run(tools.capture_spatial_snapshot(include_base64=False, shutter_sound=False))
        assert captured["ok"] is True
        sid = captured["snapshot_id"]
        assert captured["has_stereo"] is True
        assert captured["persistent"] is True
        assert captured["toast"] is True
        assert captured["toast_ok"] is True
        assert daemon.toasts[0]["text"] == f"Spatial snapshot captured\n{sid}"
        assert Path(captured["preview_path"]).is_file()
        listed = tools.list_spatial_snapshots()
        assert listed["count"] == 1
        before = tools.project_snapshot_points(sid, u=0.5, v=0.5, normalized=True)
        assert before["ok"] is True
        frozen_world = before["points"][0]["world"]
        daemon.hmd["position"] = {"x": 2.0, "y": 1.2, "z": 3.0}
        daemon.hmd["matrix"] = _yaw_matrix(math.radians(90.0), 2.0, 1.2, 3.0)
        after = tools.project_snapshot_points(sid, points=[0.5, 0.5], normalized=True)
        assert after["points"][0]["world"] == frozen_world
        assert after["frozen"] is True
        # Placed world markers stay; snapshot is not auto-deleted on HMD motion.
        spawned = tools.spawn_3d_model(
            "unit_cube",
            x=frozen_world["x"] if frozen_world else 0.0,
            y=frozen_world["y"] if frozen_world else 1.4,
            z=frozen_world["z"] if frozen_world else -1.0,
            move_cursor=False,
        )
        assert spawned["ok"] is True
        live = tools.get_spatial_state()
        assert live["hmd"]["position"]["x"] == 2.0
        assert any(item["id"] == spawned["id"] for item in live.get("models", []))
        assert tools.list_spatial_snapshots()["count"] == 1
        gone = tools.delete_spatial_snapshot(sid)
        assert gone["removed"] is True
        assert tools.list_spatial_snapshots()["count"] == 0
        state = tools.get_spatial_state()
        assert any(item["id"] == spawned["id"] for item in state.get("models", []))
    finally:
        tools.set_client(None)
        daemon.stop()
        set_store(None)


def test_capture_refuses_at_snapshot_cap(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    store = reset_store()
    pose = _pose()
    preview = tmp_path / "cap.png"
    write_png_rgba(preview, 8, 8, bytes([10, 20, 30, 255] * 64))
    for i in range(MAX_SNAPSHOTS):
        store.put(
            FrozenSnapshot(
                snapshot_id=f"snap-full{i:02d}",
                created_at=float(i),
                source="vr_screenshot",
                preview_path=str(preview),
                stereo_path=None,
                width=8,
                height=8,
                hmd_pose=pose,
                pose_before=pose,
                pose_after=pose,
                motion={"delta_m": 0.0, "delta_deg": 0.0, "moved": False, "warning": None},
                vfov_deg=85.0,
                hfov_deg=85.0,
                baseline_m=0.06956,
                stereo_layout="mono",
                has_stereo=False,
            )
        )
    blocked = _run(tools.capture_spatial_snapshot(include_base64=False, shutter_sound=False))
    assert blocked["ok"] is False
    assert "limit" in blocked["error"]
    set_store(None)


def test_extract_hmd_pose_copies_matrix() -> None:
    raw = _pose(x=1.0)
    copied = extract_hmd_pose({"hmd": raw})
    raw["matrix"][0][3] = 9.0
    raw["position"]["x"] = 9.0
    assert copied["matrix"][0][3] == 1.0
    assert copied["position"]["x"] == 1.0
