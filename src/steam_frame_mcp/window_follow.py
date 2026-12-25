"""Head-locked follow controller for floating Gamescope windows.

vrwebui_dashboard has no native HMD dock (Dashboard=1, LeftHand=2, RightHand=3,
World=4, Theater=5, Boot=6). This module docks the window to world, then writes
xfTransform over a persistent loopback CDP WebSocket at ~25 Hz.

``follow="hmd"`` welds ``world = hmd_pose * offset``.
``follow="hmd_lazy"`` is yaw-only, horizon-locked, with a yaw/position deadzone
and exponential easing.
"""

from __future__ import annotations

import atexit
import math
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from steam_frame_mcp.spatial import Vec3, matrix_from_pose

FOLLOW_WORLD = "world"
FOLLOW_HMD = "hmd"
FOLLOW_HMD_LAZY = "hmd_lazy"
FOLLOW_MODES = (FOLLOW_WORLD, FOLLOW_HMD, FOLLOW_HMD_LAZY)

# Head-space default: 1.2 m along local -Z (ahead), slightly below eye level.
DEFAULT_HMD_OFFSET = Vec3(0.0, -0.15, -1.2)
FOLLOW_HZ = 25.0
SKIP_POS_EPS_M = 0.005
SKIP_ANG_EPS_DEG = 1.0
LAZY_YAW_DEADZONE_DEG = 18.0
LAZY_POS_DEADZONE_M = 0.30
LAZY_EASE = 0.22
MANUAL_MOVE_POS_M = 0.04
MANUAL_MOVE_ANG_DEG = 6.0
DOCK_WORLD_ENUM = 4

GetHmd = Callable[[], Mapping[str, Any] | None]
MoveFn = Callable[[str, dict[str, float], dict[str, float]], dict[str, Any]]
InspectFn = Callable[[str], dict[str, Any]]
ExistsFn = Callable[[str], bool]


def normalize_follow(mode: str | None) -> str:
    value = (mode or FOLLOW_WORLD).strip().lower()
    if value in {"head", "headset"}:
        value = FOLLOW_HMD
    if value not in FOLLOW_MODES:
        raise ValueError(f"follow must be one of {', '.join(FOLLOW_MODES)}")
    return value


def resolve_head_offset(
    *,
    offset_x: float | None = None,
    offset_y: float | None = None,
    offset_z: float | None = None,
    x: float | None = None,
    y: float | None = None,
    z: float | None = None,
) -> Vec3:
    """Head-space offset. Explicit offset_* wins; else x/y/z; else HUD default."""
    if offset_x is not None or offset_y is not None or offset_z is not None:
        return Vec3(
            DEFAULT_HMD_OFFSET.x if offset_x is None else float(offset_x),
            DEFAULT_HMD_OFFSET.y if offset_y is None else float(offset_y),
            DEFAULT_HMD_OFFSET.z if offset_z is None else float(offset_z),
        )
    if x is not None or y is not None or z is not None:
        return Vec3(
            DEFAULT_HMD_OFFSET.x if x is None else float(x),
            DEFAULT_HMD_OFFSET.y if y is None else float(y),
            DEFAULT_HMD_OFFSET.z if z is None else float(z),
        )
    return DEFAULT_HMD_OFFSET


def _as_vec3(value: Mapping[str, Any] | Sequence[Any] | Vec3 | None, default: Vec3) -> Vec3:
    if value is None:
        return default
    if isinstance(value, Vec3):
        return value
    if isinstance(value, Mapping):
        return Vec3(
            float(value.get("x", default.x)),
            float(value.get("y", default.y)),
            float(value.get("z", default.z)),
        )
    if isinstance(value, Sequence) and len(value) >= 3:
        return Vec3(float(value[0]), float(value[1]), float(value[2]))
    return default


def _quat_dict(w: float, x: float, y: float, z: float) -> dict[str, float]:
    n = math.sqrt(w * w + x * x + y * y + z * z)
    if n < 1e-12:
        return {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}
    inv = 1.0 / n
    return {"w": w * inv, "x": x * inv, "y": y * inv, "z": z * inv}


def _quat_from_mapping(value: Mapping[str, Any] | Sequence[Any] | None) -> dict[str, float]:
    if value is None:
        return {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}
    if isinstance(value, Mapping):
        return _quat_dict(
            float(value.get("w", 1.0)),
            float(value.get("x", 0.0)),
            float(value.get("y", 0.0)),
            float(value.get("z", 0.0)),
        )
    if isinstance(value, Sequence) and len(value) >= 4:
        return _quat_dict(float(value[0]), float(value[1]), float(value[2]), float(value[3]))
    return {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}


def _quat_mul(a: Mapping[str, float], b: Mapping[str, float]) -> dict[str, float]:
    return _quat_dict(
        a["w"] * b["w"] - a["x"] * b["x"] - a["y"] * b["y"] - a["z"] * b["z"],
        a["w"] * b["x"] + a["x"] * b["w"] + a["y"] * b["z"] - a["z"] * b["y"],
        a["w"] * b["y"] - a["x"] * b["z"] + a["y"] * b["w"] + a["z"] * b["x"],
        a["w"] * b["z"] + a["x"] * b["y"] - a["y"] * b["x"] + a["z"] * b["w"],
    )


def _quat_conj(q: Mapping[str, float]) -> dict[str, float]:
    return {"w": q["w"], "x": -q["x"], "y": -q["y"], "z": -q["z"]}


def quat_angle_deg(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    d = _quat_mul(b, _quat_conj(a))
    w = min(1.0, max(0.0, abs(float(d["w"]))))
    return math.degrees(2.0 * math.acos(w))


def _yaw_from_forward(fwd: Vec3) -> float:
    return math.atan2(fwd.x, -fwd.z)


def _quat_from_yaw(yaw: float) -> dict[str, float]:
    h = yaw * 0.5
    return _quat_dict(math.cos(h), 0.0, math.sin(h), 0.0)


def _wrap_angle(a: float) -> float:
    while a > math.pi:
        a -= 2.0 * math.pi
    while a < -math.pi:
        a += 2.0 * math.pi
    return a


def _lerp_angle(a: float, b: float, t: float) -> float:
    return a + _wrap_angle(b - a) * t


def _mat_mul_offset(matrix: Sequence[Sequence[float]], offset: Vec3) -> Vec3:
    """world = hmd_matrix * offset (OpenVR 3x4, translation in column 3)."""
    m = matrix
    return Vec3(
        m[0][0] * offset.x + m[0][1] * offset.y + m[0][2] * offset.z + m[0][3],
        m[1][0] * offset.x + m[1][1] * offset.y + m[1][2] * offset.z + m[1][3],
        m[2][0] * offset.x + m[2][1] * offset.y + m[2][2] * offset.z + m[2][3],
    )


def pose_from_hmd(hmd: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not hmd or not hmd.get("valid", True):
        return None
    matrix = matrix_from_pose(dict(hmd))
    if not matrix:
        return None
    pos = hmd.get("position") if isinstance(hmd.get("position"), dict) else {}
    ori = _quat_from_mapping(hmd.get("orientation") if isinstance(hmd.get("orientation"), dict) else None)
    return {
        "position": Vec3(
            float(pos.get("x", matrix[0][3])),
            float(pos.get("y", matrix[1][3])),
            float(pos.get("z", matrix[2][3])),
        ),
        "orientation": ori,
        "matrix": matrix,
    }


def yaw_horizon_matrix(origin: Vec3, yaw: float) -> list[list[float]]:
    c = math.cos(yaw)
    s = math.sin(yaw)
    return [
        [c, 0.0, -s, origin.x],
        [0.0, 1.0, 0.0, origin.y],
        [s, 0.0, c, origin.z],
    ]


def translation_rotation_from_parent(
    parent_matrix: Sequence[Sequence[float]],
    parent_quat: Mapping[str, float],
    offset: Vec3,
) -> tuple[dict[str, float], dict[str, float]]:
    world = _mat_mul_offset(parent_matrix, offset)
    # Offset rotation is identity: window inherits the parent orientation.
    return {"x": world.x, "y": world.y, "z": world.z}, dict(parent_quat)


def should_skip_delta(
    prev_t: Mapping[str, float] | None,
    prev_r: Mapping[str, float] | None,
    new_t: Mapping[str, float],
    new_r: Mapping[str, float],
    *,
    pos_eps: float = SKIP_POS_EPS_M,
    ang_eps_deg: float = SKIP_ANG_EPS_DEG,
) -> bool:
    if prev_t is None or prev_r is None:
        return False
    dx = float(new_t["x"]) - float(prev_t["x"])
    dy = float(new_t["y"]) - float(prev_t["y"])
    dz = float(new_t["z"]) - float(prev_t["z"])
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)
    ang = quat_angle_deg(prev_r, new_r)
    return dist < pos_eps and ang < ang_eps_deg


def xf_moved_externally(
    written_t: Mapping[str, float] | None,
    written_r: Mapping[str, float] | None,
    current: Mapping[str, Any] | None,
) -> bool:
    if written_t is None or written_r is None or not current:
        return False
    xf = current.get("xf") if isinstance(current.get("xf"), dict) else current
    if not isinstance(xf, dict):
        return False
    trans = xf.get("translation") if isinstance(xf.get("translation"), dict) else None
    rot = xf.get("rotation") if isinstance(xf.get("rotation"), dict) else None
    if trans is None:
        return False
    cur_t = {
        "x": float(trans.get("x", 0.0)),
        "y": float(trans.get("y", 0.0)),
        "z": float(trans.get("z", 0.0)),
    }
    cur_r = _quat_from_mapping(rot)
    dx = cur_t["x"] - float(written_t["x"])
    dy = cur_t["y"] - float(written_t["y"])
    dz = cur_t["z"] - float(written_t["z"])
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)
    ang = quat_angle_deg(written_r, cur_r)
    return dist > MANUAL_MOVE_POS_M or ang > MANUAL_MOVE_ANG_DEG


def dock_is_world(inspect: Mapping[str, Any] | None) -> bool:
    if not inspect:
        return True
    loc = inspect.get("dock_location")
    if loc is None:
        return True
    if isinstance(loc, str):
        return loc.strip().lower() in {"world", "4", ""}
    try:
        return int(loc) in {0, DOCK_WORLD_ENUM}
    except (TypeError, ValueError):
        return True


@dataclass
class LazyFollowState:
    initialized: bool = False
    yaw: float = 0.0
    origin: Vec3 = field(default_factory=lambda: Vec3(0.0, 1.6, 0.0))


def step_lazy_follow(
    state: LazyFollowState,
    hmd: Mapping[str, Any],
    offset: Vec3,
    *,
    dt: float,
    yaw_deadzone_deg: float = LAZY_YAW_DEADZONE_DEG,
    pos_deadzone_m: float = LAZY_POS_DEADZONE_M,
    ease: float = LAZY_EASE,
) -> tuple[dict[str, float], dict[str, float], LazyFollowState]:
    pos: Vec3 = hmd["position"]
    matrix = hmd["matrix"]
    fwd = Vec3(-matrix[0][2], -matrix[1][2], -matrix[2][2])
    yaw = _yaw_from_forward(fwd)
    if not state.initialized:
        state.initialized = True
        state.yaw = yaw
        state.origin = pos
    else:
        dyaw = abs(_wrap_angle(yaw - state.yaw))
        dead = math.radians(yaw_deadzone_deg)
        alpha = 1.0 - math.exp(-max(dt, 0.0) / max(ease, 1e-4))
        if dyaw > dead:
            state.yaw = _lerp_angle(state.yaw, yaw, alpha)
        dx = pos.x - state.origin.x
        dz = pos.z - state.origin.z
        if math.hypot(dx, dz) > pos_deadzone_m:
            state.origin = Vec3(
                state.origin.x + (pos.x - state.origin.x) * alpha,
                pos.y,
                state.origin.z + (pos.z - state.origin.z) * alpha,
            )
        else:
            state.origin = Vec3(state.origin.x, pos.y, state.origin.z)
    parent = yaw_horizon_matrix(state.origin, state.yaw)
    trans, _rot = translation_rotation_from_parent(parent, _quat_from_yaw(state.yaw), offset)
    return trans, _quat_from_yaw(state.yaw), state


def compute_follow_pose(
    mode: str,
    hmd_raw: Mapping[str, Any] | None,
    offset: Vec3,
    lazy: LazyFollowState | None = None,
    *,
    dt: float = 1.0 / FOLLOW_HZ,
) -> tuple[dict[str, float], dict[str, float], LazyFollowState] | None:
    parsed = pose_from_hmd(hmd_raw)
    if parsed is None:
        return None
    state = lazy or LazyFollowState()
    if mode == FOLLOW_HMD_LAZY:
        return step_lazy_follow(state, parsed, offset, dt=dt)
    trans, rot = translation_rotation_from_parent(parsed["matrix"], parsed["orientation"], offset)
    return trans, rot, state


class FollowSession:
    def __init__(
        self,
        overlay_key: str,
        mode: str,
        offset: Vec3,
        *,
        get_hmd: GetHmd,
        move_fn: MoveFn,
        inspect_fn: InspectFn | None = None,
        exists_fn: ExistsFn | None = None,
        hz: float = FOLLOW_HZ,
    ) -> None:
        self.overlay_key = overlay_key
        self.mode = mode
        self.offset = offset
        self.get_hmd = get_hmd
        self.move_fn = move_fn
        self.inspect_fn = inspect_fn
        self.exists_fn = exists_fn
        self.hz = hz
        self.stop_event = threading.Event()
        self.reason: str | None = None
        self.last_translation: dict[str, float] | None = None
        self.last_rotation: dict[str, float] | None = None
        self.lazy = LazyFollowState()
        self.writes = 0
        self.skips = 0
        self.thread: threading.Thread | None = None

    def tick(self, dt: float | None = None) -> str | None:
        """Run one follow step. Returns a stop reason or None to continue."""
        if self.stop_event.is_set():
            return self.reason or "cancelled"
        if self.exists_fn is not None and not self.exists_fn(self.overlay_key):
            return "closed"
        if self.inspect_fn is not None:
            try:
                info = self.inspect_fn(self.overlay_key)
            except Exception:
                info = None
            if info is not None:
                if info.get("ok") is False and "not found" in str(info.get("error") or "").lower():
                    return "closed"
                if not dock_is_world(info):
                    return "redocked"
                if xf_moved_externally(self.last_translation, self.last_rotation, info):
                    return "manual_move"
        hmd = self.get_hmd()
        pose = compute_follow_pose(self.mode, hmd, self.offset, self.lazy, dt=dt or (1.0 / self.hz))
        if pose is None:
            return None
        trans, rot, self.lazy = pose
        if should_skip_delta(self.last_translation, self.last_rotation, trans, rot):
            self.skips += 1
            return None
        result = self.move_fn(self.overlay_key, trans, rot)
        if not result.get("ok", True):
            error = str(result.get("error") or "")
            if "not found" in error.lower() or "closed" in error.lower():
                return "closed"
            return None
        self.last_translation = trans
        self.last_rotation = rot
        self.writes += 1
        return None

    def run(self) -> None:
        interval = 1.0 / max(self.hz, 1.0)
        while not self.stop_event.wait(interval):
            reason = self.tick(interval)
            if reason:
                self.reason = reason
                break

    def start(self) -> None:
        self.thread = threading.Thread(
            target=self.run, name=f"window-follow-{self.overlay_key}", daemon=True
        )
        self.thread.start()

    def stop(self, reason: str = "cancelled") -> None:
        self.reason = reason
        self.stop_event.set()
        thread = self.thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.5)


class WindowFollowController:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, FollowSession] = {}
        self._hooks: dict[str, Any] = {}
        self._cdp: Any = None

    def set_hooks(
        self,
        *,
        get_hmd: GetHmd | None = None,
        move_fn: MoveFn | None = None,
        inspect_fn: InspectFn | None = None,
        exists_fn: ExistsFn | None = None,
    ) -> None:
        with self._lock:
            if get_hmd is not None:
                self._hooks["get_hmd"] = get_hmd
            if move_fn is not None:
                self._hooks["move_fn"] = move_fn
            if inspect_fn is not None:
                self._hooks["inspect_fn"] = inspect_fn
            if exists_fn is not None:
                self._hooks["exists_fn"] = exists_fn

    def clear_hooks(self) -> None:
        with self._lock:
            self._hooks.clear()

    def _default_get_hmd(self) -> Mapping[str, Any] | None:
        from steam_frame_mcp.daemon_client import DaemonClient, DaemonError

        try:
            state = DaemonClient().call("get_spatial_state")
        except DaemonError:
            return None
        if not isinstance(state, dict):
            return None
        hmd = state.get("hmd")
        return hmd if isinstance(hmd, dict) else None

    def _persistent_cdp(self) -> Any:
        from steam_frame_mcp.dashboard_cdp import PersistentCDPSession

        with self._lock:
            if self._cdp is None:
                self._cdp = PersistentCDPSession()
            return self._cdp

    def _default_move(self, overlay_key: str, trans: dict[str, float], rot: dict[str, float]) -> dict[str, Any]:
        return self._persistent_cdp().move_floating_window(
            overlay_key, translation=trans, rotation=rot
        )

    def _default_inspect(self, overlay_key: str) -> dict[str, Any]:
        return self._persistent_cdp().inspect_floating_window(overlay_key)

    def _default_exists(self, overlay_key: str) -> bool:
        from steam_frame_mcp.daemon_client import DaemonClient, DaemonError

        try:
            state = DaemonClient().call("get_spatial_state")
        except DaemonError:
            return True
        for raw in (state or {}).get("overlays") or []:
            if isinstance(raw, dict) and str(raw.get("key") or "") == overlay_key:
                return True
        return False

    def start(
        self,
        overlay_key: str,
        mode: str,
        offset: Vec3 | None = None,
        *,
        threaded: bool = True,
    ) -> dict[str, Any]:
        follow = normalize_follow(mode)
        if not overlay_key:
            return {"ok": False, "error": "overlay_key is required"}
        if follow == FOLLOW_WORLD:
            self.stop(overlay_key, reason="world")
            return {"ok": True, "follow": FOLLOW_WORLD, "overlay_key": overlay_key, "stopped": True}
        resolved = offset or DEFAULT_HMD_OFFSET
        with self._lock:
            previous = self._sessions.pop(overlay_key, None)
        if previous is not None:
            previous.stop("replaced")
        session = FollowSession(
            overlay_key,
            follow,
            resolved,
            get_hmd=self._hooks.get("get_hmd") or self._default_get_hmd,
            move_fn=self._hooks.get("move_fn") or self._default_move,
            inspect_fn=self._hooks.get("inspect_fn") or self._default_inspect,
            exists_fn=self._hooks.get("exists_fn") or self._default_exists,
        )
        with self._lock:
            self._sessions[overlay_key] = session
        if threaded:
            session.start()
        return {
            "ok": True,
            "follow": follow,
            "overlay_key": overlay_key,
            "offset": resolved.as_dict(),
        }

    def stop(self, overlay_key: str, reason: str = "cancelled") -> dict[str, Any]:
        with self._lock:
            session = self._sessions.pop(overlay_key, None)
        if session is None:
            return {"ok": True, "overlay_key": overlay_key, "stopped": False}
        session.stop(reason)
        return {
            "ok": True,
            "overlay_key": overlay_key,
            "stopped": True,
            "reason": session.reason or reason,
        }

    def stop_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            cdp = self._cdp
            self._cdp = None
        for session in sessions:
            session.stop("shutdown")
        if cdp is not None:
            cdp.close()

    def session(self, overlay_key: str) -> FollowSession | None:
        with self._lock:
            return self._sessions.get(overlay_key)

    def following(self, overlay_key: str) -> str:
        with self._lock:
            session = self._sessions.get(overlay_key)
            return session.mode if session else FOLLOW_WORLD


follow_controller = WindowFollowController()
atexit.register(follow_controller.stop_all)
