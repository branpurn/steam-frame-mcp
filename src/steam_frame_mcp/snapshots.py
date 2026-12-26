"""Frozen spatial snapshots: shutter-time pose + stereo depth, persistent until deleted.

A snapshot is a mixed-reality still (typically ``IVRScreenshots`` SBS stereo) plus the
HMD 6DoF pose sampled around shutter time. 2D pixels and boxes project into SteamVR
Standing world coordinates from that frozen pose, independent of where the headset
is now. Snapshots and world-space markers placed from them are never auto-removed
on head movement.
"""

from __future__ import annotations

import json
import math
import random
import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from steam_frame_mcp.capture import read_png_rgba
from steam_frame_mcp.depth import (
    build_depth_grid,
    focal_px,
    nearest_grid_depth,
    sample_stereo_depth,
    split_sbs,
    stereo_baseline_m,
)
from steam_frame_mcp.fov import (
    STEAM_FRAME_DEFAULT_PROJECTION,
    cropped_16_9_for_source,
    fov_ray_world,
    resolve_image_uv,
    screenshot_pinhole_bounds,
    unproject_fov_to_world,
    uses_screenshot_fov,
)
from steam_frame_mcp.runtime import xdg_runtime_dir
from steam_frame_mcp.spatial import Vec3, matrix_from_pose

MAX_SNAPSHOTS = 24
MOTION_POS_WARN_M = 0.025
MOTION_ANG_WARN_DEG = 3.0
DEFAULT_DEPTH_GRID = (8, 8)
DEFAULT_REGION_SAMPLES = 64
DEFAULT_RANSAC_ITERS = 96
DEFAULT_RANSAC_THRESH_M = 0.03
DEPTH_NEIGHBOR_PX = 2


def snapshots_root() -> Path:
    folder = xdg_runtime_dir() / "steam-frame-mcp" / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def new_snapshot_id() -> str:
    return "snap-" + uuid.uuid4().hex[:8]


def extract_hmd_pose(state: Mapping[str, Any] | None) -> dict[str, Any]:
    """Copy the HMD 6DoF payload used as a frozen shutter pose."""
    hmd = state.get("hmd") if isinstance(state, Mapping) else None
    if not isinstance(hmd, Mapping):
        hmd = {}
    position = hmd.get("position") if isinstance(hmd.get("position"), Mapping) else {}
    orientation = hmd.get("orientation") if isinstance(hmd.get("orientation"), Mapping) else {}
    raw_matrix = hmd.get("matrix") if isinstance(hmd.get("matrix"), list) else matrix_from_pose(dict(hmd))
    matrix = [list(row) for row in raw_matrix] if raw_matrix else None
    projection = hmd.get("projection") if isinstance(hmd.get("projection"), Mapping) else None
    copied_proj: dict[str, Any]
    if isinstance(projection, Mapping):
        copied_proj = {}
        for key, value in projection.items():
            copied_proj[str(key)] = dict(value) if isinstance(value, Mapping) else value
    else:
        copied_proj = dict(STEAM_FRAME_DEFAULT_PROJECTION)
    return {
        "valid": bool(hmd.get("valid", True)),
        "position": {
            "x": float(position.get("x", 0.0)),
            "y": float(position.get("y", 1.6)),
            "z": float(position.get("z", 0.0)),
        },
        "orientation": {
            "w": float(orientation.get("w", 1.0)),
            "x": float(orientation.get("x", 0.0)),
            "y": float(orientation.get("y", 0.0)),
            "z": float(orientation.get("z", 0.0)),
        },
        "matrix": matrix,
        "projection": copied_proj,
    }


def _quat_angle_deg(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    dot = abs(
        float(a.get("w", 1.0)) * float(b.get("w", 1.0))
        + float(a.get("x", 0.0)) * float(b.get("x", 0.0))
        + float(a.get("y", 0.0)) * float(b.get("y", 0.0))
        + float(a.get("z", 0.0)) * float(b.get("z", 0.0))
    )
    dot = min(1.0, max(0.0, dot))
    return math.degrees(2.0 * math.acos(dot))


def pose_motion(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    p0 = before.get("position") if isinstance(before.get("position"), Mapping) else {}
    p1 = after.get("position") if isinstance(after.get("position"), Mapping) else {}
    dx = float(p1.get("x", 0.0)) - float(p0.get("x", 0.0))
    dy = float(p1.get("y", 0.0)) - float(p0.get("y", 0.0))
    dz = float(p1.get("z", 0.0)) - float(p0.get("z", 0.0))
    delta_m = math.sqrt(dx * dx + dy * dy + dz * dz)
    q0 = before.get("orientation") if isinstance(before.get("orientation"), Mapping) else {}
    q1 = after.get("orientation") if isinstance(after.get("orientation"), Mapping) else {}
    delta_deg = _quat_angle_deg(q0, q1)
    moved = delta_m >= MOTION_POS_WARN_M or delta_deg >= MOTION_ANG_WARN_DEG
    return {
        "delta_m": delta_m,
        "delta_deg": delta_deg,
        "moved": moved,
        "warning": "head moved during capture" if moved else None,
    }


def screenshot_hfov_deg(projection: Mapping[str, Any] | None, width: int, height: int) -> float:
    bounds = screenshot_pinhole_bounds(projection, width, height)
    return math.degrees(2.0 * math.atan(float(bounds["right"])))


def _vec(value: Mapping[str, Any] | Sequence[float] | Vec3) -> Vec3:
    if isinstance(value, Vec3):
        return value
    if isinstance(value, Mapping):
        return Vec3(float(value.get("x", 0.0)), float(value.get("y", 0.0)), float(value.get("z", 0.0)))
    return Vec3(float(value[0]), float(value[1]), float(value[2]))


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return Vec3(
        a.y * b.z - a.z * b.y,
        a.z * b.x - a.x * b.z,
        a.x * b.y - a.y * b.x,
    )


def _dot(a: Vec3, b: Vec3) -> float:
    return a.x * b.x + a.y * b.y + a.z * b.z


def _normalize(v: Vec3) -> Vec3 | None:
    length = v.length()
    if length < 1e-8:
        return None
    return v.scale(1.0 / length)


def _solve3(mat: list[list[float]], rhs: list[float]) -> list[float] | None:
    """Gaussian elimination for a 3x3 system. Returns None if singular."""
    a = [row[:] + [rhs[i]] for i, row in enumerate(mat)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None
        a[col], a[pivot] = a[pivot], a[col]
        div = a[col][col]
        for j in range(col, 4):
            a[col][j] /= div
        for row in range(3):
            if row == col:
                continue
            factor = a[row][col]
            for j in range(col, 4):
                a[row][j] -= factor * a[col][j]
    return [a[0][3], a[1][3], a[2][3]]


def _smallest_eigenvector(cov: list[list[float]]) -> Vec3 | None:
    """Inverse iteration for the smallest eigenvector of a 3x3 covariance."""
    vec = [1.0, 1.0, 1.0]
    for _ in range(24):
        solved = _solve3(cov, vec)
        if solved is None:
            return None
        length = math.sqrt(sum(c * c for c in solved))
        if length < 1e-12:
            return None
        vec = [c / length for c in solved]
    return Vec3(vec[0], vec[1], vec[2])


def fit_plane_ransac(
    points: Sequence[Vec3],
    *,
    threshold_m: float = DEFAULT_RANSAC_THRESH_M,
    iterations: int = DEFAULT_RANSAC_ITERS,
    rng: random.Random | None = None,
    toward: Vec3 | None = None,
) -> dict[str, Any] | None:
    """Fit a 3D plane. Returns center, unit normal, inlier ratio, and inliers."""
    pts = list(points)
    if len(pts) < 3:
        return None
    rng = rng or random.Random(0)
    thresh = max(1e-4, float(threshold_m))
    best_inliers: list[Vec3] = []
    best_normal: Vec3 | None = None
    n_pts = len(pts)
    n_iter = max(8, int(iterations))
    for _ in range(n_iter):
        i0, i1, i2 = rng.sample(range(n_pts), 3)
        p0, p1, p2 = pts[i0], pts[i1], pts[i2]
        normal = _normalize(_cross(p1 - p0, p2 - p0))
        if normal is None:
            continue
        d = _dot(normal, p0)
        inliers = [p for p in pts if abs(_dot(normal, p) - d) <= thresh]
        if len(inliers) > len(best_inliers):
            best_inliers = inliers
            best_normal = normal
            if len(best_inliers) == n_pts:
                break
    if len(best_inliers) < 3 or best_normal is None:
        return None

    cx = sum(p.x for p in best_inliers) / len(best_inliers)
    cy = sum(p.y for p in best_inliers) / len(best_inliers)
    cz = sum(p.z for p in best_inliers) / len(best_inliers)
    center = Vec3(cx, cy, cz)
    cov = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    for p in best_inliers:
        dx, dy, dz = p.x - cx, p.y - cy, p.z - cz
        cov[0][0] += dx * dx
        cov[0][1] += dx * dy
        cov[0][2] += dx * dz
        cov[1][0] += dy * dx
        cov[1][1] += dy * dy
        cov[1][2] += dy * dz
        cov[2][0] += dz * dx
        cov[2][1] += dz * dy
        cov[2][2] += dz * dz
    # Ridge so a perfectly flat inlier set is not a singular 3x3.
    cov[0][0] += 1e-8
    cov[1][1] += 1e-8
    cov[2][2] += 1e-8
    refined = _smallest_eigenvector(cov)
    normal = _normalize(refined) if refined is not None else best_normal
    if normal is None:
        normal = best_normal
    if normal is None:
        return None
    if toward is not None and _dot(normal, toward - center) < 0.0:
        normal = normal.scale(-1.0)
    d = _dot(normal, center)
    inliers = [p for p in pts if abs(_dot(normal, p) - d) <= thresh]
    if len(inliers) >= 3:
        cx = sum(p.x for p in inliers) / len(inliers)
        cy = sum(p.y for p in inliers) / len(inliers)
        cz = sum(p.z for p in inliers) / len(inliers)
        center = Vec3(cx, cy, cz)
        d = _dot(normal, center)
        best_inliers = inliers
    ratio = len(best_inliers) / n_pts
    return {
        "center": center,
        "normal": normal,
        "offset": d,
        "inliers": best_inliers,
        "inlier_ratio": ratio,
        "confidence": max(0.0, min(1.0, ratio)),
        "sampled": n_pts,
    }


def plane_axes(normal: Vec3) -> tuple[Vec3, Vec3]:
    """Orthonormal (width, height) axes on the plane. Height prefers world +Y."""
    n = _normalize(normal)
    if n is None:
        n = Vec3(0.0, 0.0, 1.0)
    world_up = Vec3(0.0, 1.0, 0.0)
    height = world_up - n.scale(_dot(world_up, n))
    height_n = _normalize(height)
    if height_n is None:
        fallback = Vec3(1.0, 0.0, 0.0) if abs(n.y) > 0.9 else world_up
        height_n = _normalize(fallback - n.scale(_dot(fallback, n))) or Vec3(1.0, 0.0, 0.0)
    width_n = _normalize(_cross(height_n, n)) or Vec3(1.0, 0.0, 0.0)
    height_n = _normalize(_cross(n, width_n)) or height_n
    return width_n, height_n


def ray_plane_intersect(origin: Vec3, direction: Vec3, normal: Vec3, offset: float) -> Vec3 | None:
    denom = _dot(normal, direction)
    if abs(denom) < 1e-8:
        return None
    t = (offset - _dot(normal, origin)) / denom
    if t <= 1e-6:
        return None
    return origin + direction.scale(t)


def _point_in_polygon(x: float, y: float, polygon: Sequence[Sequence[float]]) -> bool:
    inside = False
    n = len(polygon)
    if n < 3:
        return True
    j = n - 1
    for i in range(n):
        xi, yi = float(polygon[i][0]), float(polygon[i][1])
        xj, yj = float(polygon[j][0]), float(polygon[j][1])
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def sample_uv_grid(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    count: int = DEFAULT_REGION_SAMPLES,
    polygon: Sequence[Sequence[float]] | None = None,
) -> list[tuple[float, float]]:
    n = max(4, int(count))
    side = max(2, int(math.ceil(math.sqrt(n))))
    lo_x, hi_x = (x0, x1) if x0 <= x1 else (x1, x0)
    lo_y, hi_y = (y0, y1) if y0 <= y1 else (y1, y0)
    pts: list[tuple[float, float]] = []
    for iy in range(side):
        ty = (iy + 0.5) / side
        y = lo_y + (hi_y - lo_y) * ty
        for ix in range(side):
            tx = (ix + 0.5) / side
            x = lo_x + (hi_x - lo_x) * tx
            if polygon is not None and not _point_in_polygon(x, y, polygon):
                continue
            pts.append((x, y))
    return pts


@dataclass
class FrozenSnapshot:
    snapshot_id: str
    created_at: float
    source: str
    preview_path: str
    stereo_path: str | None
    width: int
    height: int
    hmd_pose: dict[str, Any]
    pose_before: dict[str, Any]
    pose_after: dict[str, Any]
    motion: dict[str, Any]
    vfov_deg: float
    hfov_deg: float
    baseline_m: float
    stereo_layout: str
    has_stereo: bool
    notes: list[str] = field(default_factory=list)
    depth_grid: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: float = 0.0
    frozen: bool = False
    left_rgba: bytes | None = field(default=None, repr=False)
    right_rgba: bytes | None = field(default=None, repr=False)
    eye_width: int = 0
    eye_height: int = 0
    _depth_cache: dict[tuple[int, int], dict[str, Any] | None] = field(default_factory=dict, repr=False)

    def projection(self) -> Mapping[str, Any]:
        proj = self.hmd_pose.get("projection")
        return proj if isinstance(proj, Mapping) else STEAM_FRAME_DEFAULT_PROJECTION

    def hmd_matrix(self) -> list[list[float]] | None:
        matrix = self.hmd_pose.get("matrix")
        if isinstance(matrix, list) and matrix:
            return matrix
        return matrix_from_pose(self.hmd_pose)

    def use_screenshot_fov(self) -> bool:
        return uses_screenshot_fov(self.source, self.projection())

    def cropped_16_9(self) -> bool:
        return cropped_16_9_for_source(self.source)

    def ensure_stereo_buffers(self) -> bool:
        if self.left_rgba is not None and self.right_rgba is not None:
            return True
        if not self.stereo_path:
            return False
        path = Path(self.stereo_path)
        if not path.is_file():
            return False
        try:
            width, height, rgba = read_png_rgba(path)
        except (OSError, ValueError):
            return False
        split = split_sbs(rgba, width, height)
        if split is None:
            return False
        left, right, half_w, half_h = split
        self.left_rgba = left
        self.right_rgba = right
        self.eye_width = half_w
        self.eye_height = half_h
        return True

    def to_meta(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "created_at": self.created_at,
            "source": self.source,
            "preview_path": self.preview_path,
            "stereo_path": self.stereo_path,
            "width": self.width,
            "height": self.height,
            "hmd_pose": self.hmd_pose,
            "pose_before": self.pose_before,
            "pose_after": self.pose_after,
            "motion": self.motion,
            "vfov_deg": self.vfov_deg,
            "hfov_deg": self.hfov_deg,
            "baseline_m": self.baseline_m,
            "stereo_layout": self.stereo_layout,
            "has_stereo": self.has_stereo,
            "notes": list(self.notes),
            "depth_grid": list(self.depth_grid),
            "latency_ms": self.latency_ms,
            "eye_width": self.eye_width,
            "eye_height": self.eye_height,
            "frozen": bool(self.frozen),
        }

    def public_dict(self) -> dict[str, Any]:
        pos = self.hmd_pose.get("position") or {}
        return {
            "snapshot_id": self.snapshot_id,
            "created_at": self.created_at,
            "source": self.source,
            "preview_path": self.preview_path,
            "stereo_path": self.stereo_path,
            "width": self.width,
            "height": self.height,
            "has_stereo": self.has_stereo,
            "depth_available": bool(self.has_stereo and (self.depth_grid or self.stereo_path)),
            "stereo_layout": self.stereo_layout,
            "vfov_deg": self.vfov_deg,
            "hfov_deg": self.hfov_deg,
            "baseline_m": self.baseline_m,
            "focal_px": focal_px(self.eye_height or self.height, self.vfov_deg),
            "hmd_position": pos,
            "motion": self.motion,
            "notes": list(self.notes),
            "latency_ms": self.latency_ms,
            "persistent": True,
            "frozen": bool(self.frozen),
        }


def snapshot_from_meta(meta: Mapping[str, Any], folder: Path | None = None) -> FrozenSnapshot:
    preview = str(meta.get("preview_path") or (folder / "preview.png" if folder else ""))
    stereo = meta.get("stereo_path")
    snap = FrozenSnapshot(
        snapshot_id=str(meta.get("snapshot_id") or (folder.name if folder else new_snapshot_id())),
        created_at=float(meta.get("created_at") or time.time()),
        source=str(meta.get("source") or "vr_screenshot"),
        preview_path=preview,
        stereo_path=str(stereo) if stereo else None,
        width=int(meta.get("width") or 0),
        height=int(meta.get("height") or 0),
        hmd_pose=dict(meta.get("hmd_pose") or {}),
        pose_before=dict(meta.get("pose_before") or {}),
        pose_after=dict(meta.get("pose_after") or {}),
        motion=dict(meta.get("motion") or {}),
        vfov_deg=float(meta.get("vfov_deg") or 85.0),
        hfov_deg=float(meta.get("hfov_deg") or 85.0),
        baseline_m=float(meta.get("baseline_m") or 0.064),
        stereo_layout=str(meta.get("stereo_layout") or "mono"),
        has_stereo=bool(meta.get("has_stereo")),
        notes=list(meta.get("notes") or []),
        depth_grid=list(meta.get("depth_grid") or []),
        latency_ms=float(meta.get("latency_ms") or 0.0),
        eye_width=int(meta.get("eye_width") or 0),
        eye_height=int(meta.get("eye_height") or 0),
        frozen=bool(meta.get("frozen", False)),
    )
    return snap


class SnapshotStore:
    """Session cache plus JSON/PNG files under the runtime snapshots dir."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else snapshots_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self._items: dict[str, FrozenSnapshot] = {}
        self.reload()

    def reload(self) -> None:
        self._items.clear()
        if not self.root.is_dir():
            return
        for folder in sorted(self.root.iterdir()):
            meta_path = folder / "meta.json"
            if not folder.is_dir() or not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(meta, dict):
                continue
            snap = snapshot_from_meta(meta, folder)
            self._items[snap.snapshot_id] = snap

    def count(self) -> int:
        return len(self._items)

    def get(self, snapshot_id: str) -> FrozenSnapshot | None:
        return self._items.get(str(snapshot_id))

    def list(self) -> list[FrozenSnapshot]:
        return sorted(self._items.values(), key=lambda s: s.created_at)

    def put(self, snap: FrozenSnapshot, persist: bool = True) -> FrozenSnapshot:
        self._items[snap.snapshot_id] = snap
        if persist:
            folder = self.root / snap.snapshot_id
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "meta.json").write_text(
                json.dumps(snap.to_meta(), indent=2) + "\n", encoding="utf-8"
            )
        return snap

    def delete(self, snapshot_id: str) -> bool:
        sid = str(snapshot_id)
        existed = sid in self._items
        self._items.pop(sid, None)
        folder = self.root / sid
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            existed = True
        return existed

    def delete_all(self) -> list[str]:
        ids = list(self._items)
        for sid in ids:
            self.delete(sid)
        return ids


_STORE: SnapshotStore | None = None


def get_store() -> SnapshotStore:
    global _STORE
    if _STORE is None:
        _STORE = SnapshotStore()
    return _STORE


def set_store(store: SnapshotStore | None) -> None:
    global _STORE
    _STORE = store


def reset_store(root: Path | None = None) -> SnapshotStore:
    store = SnapshotStore(root)
    set_store(store)
    return store


def build_frozen_snapshot(
    *,
    snapshot_id: str | None = None,
    source: str,
    preview_path: Path | str,
    stereo_path: Path | str | None,
    width: int,
    height: int,
    pose_before: Mapping[str, Any],
    pose_after: Mapping[str, Any],
    notes: Sequence[str] | None = None,
    latency_ms: float = 0.0,
    cache_depth_grid: bool = True,
) -> FrozenSnapshot:
    """Assemble a snapshot, decode stereo, and optionally cache a sparse depth grid."""
    sid = snapshot_id or new_snapshot_id()
    frozen = dict(pose_before)
    motion = pose_motion(pose_before, pose_after)
    proj = frozen.get("projection") if isinstance(frozen.get("projection"), Mapping) else STEAM_FRAME_DEFAULT_PROJECTION
    vfov = float(proj.get("screenshot_fov_v_deg", 85.0)) if isinstance(proj, Mapping) else 85.0
    hfov = screenshot_hfov_deg(proj if isinstance(proj, Mapping) else None, width, height)
    stereo = Path(stereo_path) if stereo_path else None
    left = right = None
    eye_w = eye_h = 0
    has_stereo = False
    layout = "mono"
    grid: list[dict[str, Any]] = []
    baseline = stereo_baseline_m(proj if isinstance(proj, Mapping) else None)
    if stereo is not None and stereo.is_file():
        try:
            sw, sh, rgba = read_png_rgba(stereo)
            split = split_sbs(rgba, sw, sh)
        except (OSError, ValueError):
            split = None
        if split is not None:
            left, right, eye_w, eye_h = split
            has_stereo = True
            layout = "sbs"
            if cache_depth_grid:
                grid = build_depth_grid(
                    left,
                    right,
                    eye_w,
                    eye_h,
                    grid_w=DEFAULT_DEPTH_GRID[0],
                    grid_h=DEFAULT_DEPTH_GRID[1],
                    projection=proj if isinstance(proj, Mapping) else None,
                    v_fov_deg=vfov,
                )
    snap = FrozenSnapshot(
        snapshot_id=sid,
        created_at=time.time(),
        source=source,
        preview_path=str(preview_path),
        stereo_path=str(stereo) if stereo is not None and stereo.is_file() else None,
        width=int(width),
        height=int(height),
        hmd_pose=frozen,
        pose_before=dict(pose_before),
        pose_after=dict(pose_after),
        motion=motion,
        vfov_deg=vfov,
        hfov_deg=hfov,
        baseline_m=baseline,
        stereo_layout=layout,
        has_stereo=has_stereo,
        notes=list(notes or []),
        depth_grid=grid,
        latency_ms=float(latency_ms),
        left_rgba=left,
        right_rgba=right,
        eye_width=eye_w,
        eye_height=eye_h,
    )
    return snap


def _sample_depth(snap: FrozenSnapshot, x_px: float, y_px: float) -> dict[str, Any] | None:
    key = (int(round(x_px)), int(round(y_px)))
    if key in snap._depth_cache:
        return snap._depth_cache[key]
    hit: dict[str, Any] | None = None
    if snap.has_stereo and snap.ensure_stereo_buffers() and snap.left_rgba and snap.right_rgba:
        hit = sample_stereo_depth(
            snap.left_rgba,
            snap.right_rgba,
            snap.eye_width,
            snap.eye_height,
            x_px,
            y_px,
            projection=snap.projection(),
            v_fov_deg=snap.vfov_deg,
            radius_px=DEPTH_NEIGHBOR_PX,
        )
    if hit is None:
        u_n = x_px / max(1, snap.width - 1)
        v_n = y_px / max(1, snap.height - 1)
        cell = nearest_grid_depth(snap.depth_grid, u_n, v_n)
        if cell is not None:
            hit = {
                "distance_m": cell["distance_m"],
                "confidence": float(cell.get("confidence") or 0.3),
                "disparity_px": cell.get("disparity_px"),
                "method": "depth_grid",
                "pixel": cell.get("pixel") or [key[0], key[1]],
                "focal_px": focal_px(snap.eye_height or snap.height, snap.vfov_deg),
                "baseline_m": snap.baseline_m,
            }
    snap._depth_cache[key] = hit
    return hit


def project_points(
    snap: FrozenSnapshot,
    points: Sequence[Sequence[float]],
    *,
    normalized: bool | None = None,
    fallback_distance_m: float | None = None,
) -> list[dict[str, Any]]:
    """Unproject 2D snapshot coordinates through the frozen shutter-time pose."""
    out: list[dict[str, Any]] = []
    matrix = snap.hmd_matrix()
    screenshot = snap.use_screenshot_fov()
    crop = snap.cropped_16_9()
    for raw in points:
        if len(raw) < 2:
            out.append({"ok": False, "error": "point needs u, v", "depth_valid": False})
            continue
        u_n, v_n, x_px, y_px = resolve_image_uv(raw[0], raw[1], snap.width, snap.height, normalized)
        depth_hit = _sample_depth(snap, x_px, y_px)
        fallback_used = False
        depth_valid = False
        confidence = 0.0
        depth_m: float | None = None
        method = None
        if depth_hit is not None:
            depth_m = float(depth_hit["distance_m"])
            confidence = float(depth_hit.get("confidence") or 0.0)
            depth_valid = True
            method = depth_hit.get("method")
        elif fallback_distance_m is not None and float(fallback_distance_m) > 1e-6:
            depth_m = float(fallback_distance_m)
            fallback_used = True
            depth_valid = True
            method = "fallback_distance"
        world = None
        if depth_m is not None:
            hit = unproject_fov_to_world(
                u_n,
                v_n,
                depth_m,
                matrix,
                snap.projection(),
                snap.width,
                snap.height,
                eye="left",
                cropped_16_9=crop,
                use_screenshot_fov=screenshot,
            )
            if hit.get("valid"):
                world = {"x": hit["x"], "y": hit["y"], "z": hit["z"]}
            else:
                depth_valid = False
        entry: dict[str, Any] = {
            "u": u_n,
            "v": v_n,
            "pixel": [x_px, y_px],
            "world": world,
            "depth_m": depth_m,
            "confidence": confidence,
            "depth_valid": bool(depth_valid and world is not None),
            "fallback_used": fallback_used,
            "method": method,
        }
        if world is None:
            if not snap.has_stereo and fallback_distance_m is None:
                entry["error"] = "snapshot has no stereo depth; pass fallback_distance_m"
            elif depth_hit is None:
                entry["error"] = "invalid or low-confidence disparity at this pixel"
        out.append(entry)
    return out


def coerce_uv_points(points: Any, u: float | None, v: float | None) -> list[list[float]]:
    if u is not None and v is not None:
        return [[float(u), float(v)]]
    if points is None:
        return []
    if isinstance(points, Sequence) and points and not isinstance(points[0], Sequence):
        if len(points) >= 2:
            return [[float(points[0]), float(points[1])]]
        return []
    out: list[list[float]] = []
    for item in points:
        if isinstance(item, Sequence) and len(item) >= 2:
            out.append([float(item[0]), float(item[1])])
    return out


def project_region(
    snap: FrozenSnapshot,
    *,
    box: Sequence[float] | None = None,
    polygon: Sequence[Sequence[float]] | None = None,
    normalized: bool | None = None,
    fallback_distance_m: float | None = None,
    sample_count: int = DEFAULT_REGION_SAMPLES,
    ransac_threshold_m: float = DEFAULT_RANSAC_THRESH_M,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Sample 3D points in a 2D box/polygon and fit a world-space plane."""
    poly_uv: list[list[float]] | None = None
    if polygon:
        poly_uv = []
        for vertex in polygon:
            if len(vertex) < 2:
                continue
            u_n, v_n, _x, _y = resolve_image_uv(vertex[0], vertex[1], snap.width, snap.height, normalized)
            poly_uv.append([u_n, v_n])
        xs = [p[0] for p in poly_uv]
        ys = [p[1] for p in poly_uv]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
    elif box is not None and len(box) >= 4:
        a = resolve_image_uv(box[0], box[1], snap.width, snap.height, normalized)
        b = resolve_image_uv(box[2], box[3], snap.width, snap.height, normalized)
        x0, y0, x1, y1 = a[0], a[1], b[0], b[1]
    else:
        return {"ok": False, "error": "box [x_min, y_min, x_max, y_max] or polygon is required"}

    uv_samples = sample_uv_grid(x0, y0, x1, y1, count=sample_count, polygon=poly_uv)
    projected = project_points(
        snap, uv_samples, normalized=True, fallback_distance_m=fallback_distance_m
    )
    world_pts: list[Vec3] = []
    for item in projected:
        w = item.get("world")
        if item.get("depth_valid") and isinstance(w, Mapping):
            world_pts.append(_vec(w))
    if len(world_pts) < 3:
        return {
            "ok": False,
            "error": "not enough valid depth samples to fit a plane",
            "sampled": len(uv_samples),
            "valid_samples": len(world_pts),
            "depth_valid": False,
            "points": projected,
        }

    hmd_pos = _vec(snap.hmd_pose.get("position") or {"x": 0.0, "y": 1.6, "z": 0.0})
    fitted = fit_plane_ransac(
        world_pts,
        threshold_m=ransac_threshold_m,
        rng=rng,
        toward=hmd_pos,
    )
    if fitted is None:
        return {
            "ok": False,
            "error": "plane fit failed",
            "sampled": len(uv_samples),
            "valid_samples": len(world_pts),
            "depth_valid": False,
        }

    normal: Vec3 = fitted["normal"]
    center: Vec3 = fitted["center"]
    width_axis, height_axis = plane_axes(normal)
    offset = float(fitted["offset"])
    screenshot = snap.use_screenshot_fov()
    crop = snap.cropped_16_9()
    matrix = snap.hmd_matrix()

    corners_uv = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    corners: list[dict[str, float]] = []
    for u_n, v_n in corners_uv:
        ray = fov_ray_world(
            u_n,
            v_n,
            matrix,
            snap.projection(),
            snap.width,
            snap.height,
            cropped_16_9=crop,
            use_screenshot_fov=screenshot,
        )
        if ray is None:
            continue
        hit = ray_plane_intersect(
            _vec(ray["origin"]), _vec(ray["direction"]), normal, offset
        )
        if hit is None:
            continue
        corners.append(hit.as_dict())
    if len(corners) != 4:
        # Fallback: inlier AABB on the fitted plane.
        inliers: list[Vec3] = fitted["inliers"]
        us = [_dot(p - center, width_axis) for p in inliers]
        vs = [_dot(p - center, height_axis) for p in inliers]
        min_u, max_u = min(us), max(us)
        min_v, max_v = min(vs), max(vs)
        corners = [
            (center + width_axis.scale(min_u) + height_axis.scale(min_v)).as_dict(),
            (center + width_axis.scale(max_u) + height_axis.scale(min_v)).as_dict(),
            (center + width_axis.scale(max_u) + height_axis.scale(max_v)).as_dict(),
            (center + width_axis.scale(min_u) + height_axis.scale(max_v)).as_dict(),
        ]
        width_m = max_u - min_u
        height_m = max_v - min_v
    else:
        c0, c1, c2, c3 = (_vec(c) for c in corners)
        width_m = 0.5 * ((c1 - c0).length() + (c2 - c3).length())
        height_m = 0.5 * ((c3 - c0).length() + (c2 - c1).length())

    return {
        "ok": True,
        "center": center.as_dict(),
        "normal": normal.as_dict(),
        "width_axis": width_axis.as_dict(),
        "height_axis": height_axis.as_dict(),
        "width_m": float(width_m),
        "height_m": float(height_m),
        "corners": corners,
        "inlier_ratio": fitted["inlier_ratio"],
        "confidence": fitted["confidence"],
        "sampled": len(uv_samples),
        "valid_samples": len(world_pts),
        "inliers": len(fitted["inliers"]),
        "depth_valid": True,
        "orientation": {
            "normal": normal.as_dict(),
            "width_axis": width_axis.as_dict(),
            "height_axis": height_axis.as_dict(),
        },
    }
