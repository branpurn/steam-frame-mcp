"""Native HMD parenting for floating Gamescope windows.

``follow="hmd"`` (and ``hmd_lazy``, kept as an alias) welds a floated window
to the headset with one dashboard CDP ``setState``:

    sParentDevice: "/user/head"
    xfTransform: {translation, rotation, scale}

SteamVR parents the overlay natively at display rate (no Python polling).
Grabbing or dragging the window releases the parent automatically.
``follow="world"`` clears ``sParentDevice`` and preserves a valid xfTransform
unless freeze() first replaces it with a standing-space snapshot of the live
parented pose (``T_world = T_parent * T_local``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from steam_frame_mcp.dashboard_cdp import PARENT_HEAD, set_floating_parent
from steam_frame_mcp.spatial import Vec3

FOLLOW_WORLD = "world"
FOLLOW_HMD = "hmd"
FOLLOW_HMD_LAZY = "hmd_lazy"
FOLLOW_MODES = (FOLLOW_WORLD, FOLLOW_HMD, FOLLOW_HMD_LAZY)

# Head-space default: 1.2 m along local -Z (ahead), slightly below eye level.
DEFAULT_HMD_OFFSET = Vec3(0.0, -0.15, -1.2)
_IDENTITY_ROTATION = {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}


def normalize_follow(mode: str | None) -> str:
    value = (mode or FOLLOW_WORLD).strip().lower()
    if value in {"head", "headset"}:
        value = FOLLOW_HMD
    if value not in FOLLOW_MODES:
        raise ValueError(f"follow must be one of {', '.join(FOLLOW_MODES)}")
    if value == FOLLOW_HMD_LAZY:
        # Native /user/head parenting is a full 6DoF weld; the old yaw-only
        # 25 Hz loop is gone. hmd_lazy is accepted as an alias for hmd.
        return FOLLOW_HMD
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


def apply_window_follow(
    overlay_key: str,
    mode: str,
    *,
    offset: Vec3 | None = None,
    translation: Mapping[str, Any] | Sequence[Any] | None = None,
    delta: Mapping[str, Any] | Sequence[Any] | None = None,
    rotation: Mapping[str, Any] | Sequence[Any] | None = None,
    scale: Mapping[str, Any] | Sequence[Any] | None = None,
    retry_s: float = 0.0,
) -> dict[str, Any]:
    """Attach or detach a floating window via native sParentDevice parenting."""
    follow = normalize_follow(mode)
    if not overlay_key:
        return {"ok": False, "error": "overlay_key is required", "follow": follow}
    if follow == FOLLOW_HMD:
        resolved = offset or DEFAULT_HMD_OFFSET
        trans = translation if translation is not None else resolved.as_dict()
        rot = rotation if rotation is not None else dict(_IDENTITY_ROTATION)
        result = set_floating_parent(
            overlay_key,
            PARENT_HEAD,
            trans,
            rotation=rot,
            scale=scale,
            retry_s=retry_s,
        )
        result["follow"] = FOLLOW_HMD
        result["follow_offset"] = dict(trans) if isinstance(trans, Mapping) else resolved.as_dict()
        result["overlay_key"] = overlay_key
        result.setdefault("sParentDevice", PARENT_HEAD)
        return result
    result = set_floating_parent(
        overlay_key,
        "",
        translation,
        rotation=rotation,
        scale=scale,
        delta=delta,
        retry_s=retry_s,
    )
    result["follow"] = FOLLOW_WORLD
    result["overlay_key"] = overlay_key
    result.setdefault("sParentDevice", "")
    return result
