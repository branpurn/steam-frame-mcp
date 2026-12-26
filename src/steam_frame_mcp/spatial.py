"""Cursor-first spatial staging: HMD-relative placement with panel avoidance."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from math import sqrt

# Consecutive auto-staged drawings sit this far apart, even beside a large dashboard.
NEIGHBOR_SPACING_M = 0.45
# Cap spherical keep-out so a ~2.67 m dashboard does not push the next drawing ~1 m away.
MAX_KEEPOUT_RADIUS_M = 0.40


@dataclass(frozen=True)
class Vec3:
    x: float
    y: float
    z: float

    def __add__(self, other: Vec3) -> Vec3:
        return Vec3(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other: Vec3) -> Vec3:
        return Vec3(self.x - other.x, self.y - other.y, self.z - other.z)

    def scale(self, s: float) -> Vec3:
        return Vec3(self.x * s, self.y * s, self.z * s)

    def length(self) -> float:
        return sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def as_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "z": self.z}


@dataclass(frozen=True)
class Panel:
    key: str
    position: Vec3
    width_m: float = 1.0


@dataclass(frozen=True)
class Chaperone:
    min_x: float = -1.0
    max_x: float = 1.0
    min_z: float = -1.0
    max_z: float = 1.0
    floor_y: float = 0.0
    play_width: float = 2.0
    play_depth: float = 2.0
    valid: bool = True


@dataclass
class StagingResult:
    point: Vec3
    avoided_panels: bool
    clamped: bool
    reason: str
    sequence: list[str] = field(default_factory=list)


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def quat_rotate(
    orientation: dict[str, float] | Sequence[float] | None, vector: Vec3
) -> Vec3:
    """Rotate a vector by an OpenVR quaternion {w,x,y,z} or [w,x,y,z]."""
    if not orientation:
        return vector
    if isinstance(orientation, dict):
        qw = float(orientation.get("w", 1.0))
        qx = float(orientation.get("x", 0.0))
        qy = float(orientation.get("y", 0.0))
        qz = float(orientation.get("z", 0.0))
    else:
        qw, qx, qy, qz = (float(orientation[0]), float(orientation[1]), float(orientation[2]), float(orientation[3]))
    # q * v * q^-1
    tx = 2.0 * (qy * vector.z - qz * vector.y)
    ty = 2.0 * (qz * vector.x - qx * vector.z)
    tz = 2.0 * (qx * vector.y - qy * vector.x)
    return Vec3(
        vector.x + qw * tx + (qy * tz - qz * ty),
        vector.y + qw * ty + (qz * tx - qx * tz),
        vector.z + qw * tz + (qx * ty - qy * tx),
    )


def matrix_from_pose(pose: dict | None) -> list[list[float]] | None:
    if not pose:
        return None
    matrix = pose.get("matrix")
    if isinstance(matrix, list) and len(matrix) >= 3:
        return matrix
    orientation = pose.get("orientation")
    if not orientation:
        return None
    right = quat_rotate(orientation, Vec3(1.0, 0.0, 0.0))
    up = quat_rotate(orientation, Vec3(0.0, 1.0, 0.0))
    back = quat_rotate(orientation, Vec3(0.0, 0.0, 1.0))
    pos = pose.get("position") or {}
    return [
        [right.x, up.x, back.x, float(pos.get("x", 0.0))],
        [right.y, up.y, back.y, float(pos.get("y", 0.0))],
        [right.z, up.z, back.z, float(pos.get("z", 0.0))],
    ]


def hmd_axes(pose_matrix: Sequence[Sequence[float]] | None) -> tuple[Vec3, Vec3, Vec3]:
    """Return (right, up, forward) from an OpenVR 3x4 matrix. Forward is local -Z."""
    if not pose_matrix:
        return Vec3(1, 0, 0), Vec3(0, 1, 0), Vec3(0, 0, -1)
    m = pose_matrix
    right = Vec3(m[0][0], m[1][0], m[2][0])
    up = Vec3(m[0][1], m[1][1], m[2][1])
    forward = Vec3(-m[0][2], -m[1][2], -m[2][2])
    return right, up, forward


def chaperone_from_play_area(width: float, depth: float) -> Chaperone:
    return Chaperone(
        min_x=-width * 0.5,
        max_x=width * 0.5,
        min_z=-depth * 0.5,
        max_z=depth * 0.5,
        play_width=width,
        play_depth=depth,
        valid=width > 0.05 and depth > 0.05,
    )


def panel_keepout_radius(panel: Panel, clearance_m: float) -> float:
    half = max(0.15, panel.width_m * 0.5)
    return min(half + clearance_m, MAX_KEEPOUT_RADIUS_M)


def point_overlaps_panel(point: Vec3, panel: Panel, clearance_m: float) -> bool:
    return (point - panel.position).length() < panel_keepout_radius(panel, clearance_m)


def clamp_to_chaperone(
    point: Vec3, bounds: Chaperone, inset_m: float
) -> tuple[Vec3, bool]:
    if not bounds.valid:
        return point, False
    clamped = False
    min_x, max_x = bounds.min_x + inset_m, bounds.max_x - inset_m
    min_z, max_z = bounds.min_z + inset_m, bounds.max_z - inset_m
    x, y, z = point.x, point.y, point.z
    if min_x <= max_x:
        nx = _clamp(x, min_x, max_x)
        clamped = clamped or nx != x
        x = nx
    if min_z <= max_z:
        nz = _clamp(z, min_z, max_z)
        clamped = clamped or nz != z
        z = nz
    ny = _clamp(y, bounds.floor_y + 0.35, bounds.floor_y + 2.2)
    clamped = clamped or ny != y
    return Vec3(x, ny, z), clamped


def _min_panel_distance(point: Vec3, panels: Sequence[Panel], clearance_m: float) -> float:
    if not panels:
        return 1e9
    best = 1e9
    for panel in panels:
        gap = (point - panel.position).length() - panel_keepout_radius(panel, clearance_m)
        if gap < best:
            best = gap
    return best


def compute_staging_point(
    hmd_position: Vec3,
    panels: Iterable[Panel],
    chaperone: Chaperone,
    hmd_matrix: Sequence[Sequence[float]] | None = None,
    preferred_distance_m: float = 1.0,
    height_offset_m: float = -0.12,
    clearance_m: float = 0.22,
    inset_m: float = 0.25,
) -> StagingResult:
    """Pick a nearby point in front of the wearer that avoids panels and stays in bounds."""
    right, _up_hmd, forward = hmd_axes(hmd_matrix)
    up = Vec3(0.0, 1.0, 0.0)
    panel_list = list(panels)
    step = NEIGHBOR_SPACING_M
    distances = (preferred_distance_m, 0.85, 1.15, 0.7)
    laterals = (0.0, -step, step, -2 * step, 2 * step, -3 * step, 3 * step)
    verticals = (
        height_offset_m,
        height_offset_m + 0.18,
        height_offset_m - 0.16,
    )

    fallback, fallback_clamped = clamp_to_chaperone(
        hmd_position + forward.scale(preferred_distance_m) + up.scale(height_offset_m),
        chaperone,
        inset_m,
    )
    best_fallback = fallback
    best_fallback_clamped = fallback_clamped
    best_gap = _min_panel_distance(fallback, panel_list, clearance_m)

    for dist in distances:
        for lat in laterals:
            for vert in verticals:
                candidate = (
                    hmd_position
                    + forward.scale(dist)
                    + right.scale(lat)
                    + up.scale(vert)
                )
                candidate, clamped = clamp_to_chaperone(candidate, chaperone, inset_m)
                gap = _min_panel_distance(candidate, panel_list, clearance_m)
                if gap > best_gap:
                    best_gap = gap
                    best_fallback = candidate
                    best_fallback_clamped = clamped
                if any(
                    point_overlaps_panel(candidate, panel, clearance_m)
                    for panel in panel_list
                ):
                    continue
                return StagingResult(
                    point=candidate,
                    avoided_panels=True,
                    clamped=clamped,
                    reason="clear HMD-relative staging point",
                    sequence=["compute_staging_point", "cursor_glide", "spawn"],
                )

    return StagingResult(
        point=best_fallback,
        avoided_panels=best_gap >= 0.0,
        clamped=best_fallback_clamped,
        reason="fallback in front of HMD after panel search",
        sequence=["compute_staging_point", "cursor_glide", "spawn"],
    )


OPEN_AIR_AIM_DISTANCE_M = 1.0

CURSOR_STATUS = {
    "launch": "launching",
    "close": "closing",
    "click": "clicking",
    "move": "clicking",
    "move_abs": "clicking",
    "scroll": "scrolling",
    "key": "typing",
    "type_text": "typing",
    "draw": "drawing",
    "spawn": "spawning 3D",
    "clear": "clearing",
    "record": "recording",
}


def park_beside_panel(
    position: Vec3,
    width_m: float,
    hmd_position: Vec3,
    hmd_matrix: Sequence[Sequence[float]] | None = None,
) -> Vec3:
    """Park the avatar cursor beside a panel instead of covering its center."""
    right, _up, _forward = hmd_axes(hmd_matrix)
    to_hmd = hmd_position - position
    length = to_hmd.length()
    if length > 1e-4:
        to_hmd = to_hmd.scale(1.0 / length)
    else:
        to_hmd = Vec3(0.0, 0.0, 1.0)
    return position + right.scale(max(0.15, width_m * 0.55)) + Vec3(0.0, -0.10, 0.0) + to_hmd.scale(
        0.03
    )

_DISCONNECTED_CONTROLLER = {
    "role": "",
    "connected": False,
    "valid": False,
    "tracking_result": 1,
    "tracking_result_name": "Uninitialized",
    "origin": None,
    "direction": None,
    "hit": None,
    "aim_point": None,
    "buttons": {
        "trigger": False,
        "grip": False,
        "grip_touched": False,
        "menu": False,
        "trigger_value": 0.0,
        "grip_value": 0.0,
    },
}


def _vec3_from_mapping(value: dict | None, default: Vec3 | None = None) -> Vec3 | None:
    if not isinstance(value, dict):
        return default
    return Vec3(float(value.get("x", 0.0)), float(value.get("y", 0.0)), float(value.get("z", 0.0)))


def controller_aim_point(
    controller: dict | None, fallback_distance_m: float = OPEN_AIR_AIM_DISTANCE_M
) -> Vec3 | None:
    """Hit point on an overlay, or a point along the laser if aiming into open air."""
    if not controller or not controller.get("connected") or not controller.get("valid"):
        return None
    hit = controller.get("hit")
    if isinstance(hit, dict) and isinstance(hit.get("point"), dict):
        return _vec3_from_mapping(hit.get("point"))
    origin = _vec3_from_mapping(controller.get("origin"))
    direction = _vec3_from_mapping(controller.get("direction"), Vec3(0.0, 0.0, -1.0))
    if origin is None or direction is None:
        return None
    length = direction.length()
    if length < 1e-8:
        return origin
    return origin + direction.scale(fallback_distance_m / length)


def _controller_entry(raw: dict | None, role: str) -> dict:
    if not isinstance(raw, dict):
        entry = dict(_DISCONNECTED_CONTROLLER)
        entry["role"] = role
        entry["buttons"] = dict(_DISCONNECTED_CONTROLLER["buttons"])
        return entry
    entry = dict(raw)
    entry["role"] = str(raw.get("role") or role)
    entry["connected"] = bool(raw.get("connected", False))
    pose = raw.get("pose") if isinstance(raw.get("pose"), dict) else {}
    entry["valid"] = bool(raw.get("valid", pose.get("valid", False)))
    if "tracking_result" in raw:
        entry["tracking_result"] = int(raw.get("tracking_result") or 0)
    else:
        entry["tracking_result"] = 200 if entry["valid"] else 1
    if "tracking_result_name" in raw:
        entry["tracking_result_name"] = str(raw.get("tracking_result_name") or "Unknown")
    else:
        entry["tracking_result_name"] = "Running_OK" if entry["valid"] else "Uninitialized"
    if "origin" not in entry:
        pos = pose.get("position") if isinstance(pose, dict) else None
        entry["origin"] = pos
    hit = entry.get("hit")
    entry["hit"] = hit if isinstance(hit, dict) else None
    buttons = raw.get("buttons") if isinstance(raw.get("buttons"), dict) else {}
    entry["buttons"] = {
        "trigger": bool(buttons.get("trigger", raw.get("trigger", False))),
        "grip": bool(buttons.get("grip", False)),
        "grip_touched": bool(buttons.get("grip_touched", False)),
        "menu": bool(buttons.get("menu", False)),
        "trigger_value": float(buttons.get("trigger_value", 0.0)),
        "grip_value": float(buttons.get("grip_value", 0.0)),
    }
    aim = controller_aim_point(entry)
    entry["aim_point"] = aim.as_dict() if aim is not None else None
    return entry


def normalize_controllers(raw: dict | list | None) -> dict:
    """Always return {left, right} controller entries for get_spatial_state."""
    left: dict | None = None
    right: dict | None = None
    if isinstance(raw, dict):
        left_raw = raw.get("left")
        right_raw = raw.get("right")
        if isinstance(left_raw, dict) or isinstance(right_raw, dict) or "left" in raw or "right" in raw:
            left = left_raw if isinstance(left_raw, dict) else None
            right = right_raw if isinstance(right_raw, dict) else None
        elif raw.get("role") in {"left", "right"}:
            if raw.get("role") == "left":
                left = raw
            else:
                right = raw
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "")
            if role == "left":
                left = item
            elif role == "right":
                right = item
    return {
        "left": _controller_entry(left, "left"),
        "right": _controller_entry(right, "right"),
    }


def cursor_first_sequence(
    explicit_xyz: Vec3 | None,
    hmd_position: Vec3,
    panels: Iterable[Panel],
    chaperone: Chaperone,
    hmd_matrix: Sequence[Sequence[float]] | None = None,
) -> StagingResult:
    """Resolve a spawn point. Explicit XYZ skips auto-staging but still records cursor-first."""
    if explicit_xyz is not None:
        point, clamped = clamp_to_chaperone(explicit_xyz, chaperone, 0.0)
        return StagingResult(
            point=point,
            avoided_panels=False,
            clamped=clamped,
            reason="explicit XYZ",
            sequence=["cursor_glide", "spawn"],
        )
    return compute_staging_point(hmd_position, panels, chaperone, hmd_matrix)
