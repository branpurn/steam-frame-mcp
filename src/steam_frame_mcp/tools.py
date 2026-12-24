"""MCP tool handlers. Kept as plain functions so unit tests can call them directly."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from steam_frame_mcp.capture import capture_screen as capture_screen_impl
from steam_frame_mcp.daemon_client import DaemonClient, DaemonError
from steam_frame_mcp.health import health_check as health_check_impl
from steam_frame_mcp.input_ei import input_action as input_action_impl
from steam_frame_mcp.model_convert import resolve_model_source
from steam_frame_mcp.parsers import parse_vrcmd_overlays
from steam_frame_mcp.runtime import run_cmd, vrcmd_path
from steam_frame_mcp.spatial import (
    CURSOR_STATUS,
    Chaperone,
    Panel,
    Vec3,
    cursor_first_sequence,
    matrix_from_pose,
    normalize_controllers,
    park_beside_panel,
)
from steam_frame_mcp.windows import close_window as close_window_impl
from steam_frame_mcp.windows import launch_floating_app as launch_floating_app_impl
from steam_frame_mcp.windows import list_windows as list_windows_impl

_CLIENT: DaemonClient | None = None


def get_client() -> DaemonClient:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = DaemonClient()
    return _CLIENT


def set_client(client: DaemonClient | None) -> None:
    global _CLIENT
    _CLIENT = client


def _daemon_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        result = get_client().call(method, params)
        return result if isinstance(result, dict) else {"result": result}
    except DaemonError as exc:
        return {"ok": False, "error": str(exc)}


def _is_cursor_overlay(key: str) -> bool:
    return key == "steam.frame.mcp.cursor" or ".cursor." in key or key.endswith(".cursor")


def _is_helper_overlay(key: str) -> bool:
    return _is_cursor_overlay(key) or key == "steam.frame.mcp.scenegraph"


def _spatial_from_state(
    state: dict[str, Any],
) -> tuple[Vec3, list[Panel], Chaperone, list | None]:
    hmd = state.get("hmd") or {}
    pos = hmd.get("position") or {}
    hmd_position = Vec3(float(pos.get("x", 0)), float(pos.get("y", 1.6)), float(pos.get("z", 0)))
    hmd_matrix = matrix_from_pose(hmd)
    panels: list[Panel] = []
    seen: set[str] = set()
    for overlay in state.get("overlays") or []:
        if not overlay.get("visible", True):
            continue
        key = str(overlay.get("key", ""))
        if _is_helper_overlay(key):
            continue
        pose = (overlay.get("pose") or {}).get("position") or {}
        default_width = 0.45 if "callout" in key else 0.28 if "object" in key else 1.0
        panels.append(
            Panel(
                key=key,
                position=Vec3(
                    float(pose.get("x", 0)),
                    float(pose.get("y", 0)),
                    float(pose.get("z", 0)),
                ),
                width_m=float(overlay.get("width_m") or default_width),
            )
        )
        seen.add(key)
    for drawing in state.get("drawings") or []:
        drawing_id = str(drawing.get("id") or "")
        key = str(drawing.get("overlay_key") or (f"steam.frame.mcp.{drawing_id}" if drawing_id else ""))
        if not key or key in seen or _is_helper_overlay(key):
            continue
        pose = drawing.get("position") or {}
        kind = str(drawing.get("kind") or "callout")
        default_width = 0.45 if kind == "callout" else 0.28
        panels.append(
            Panel(
                key=key,
                position=Vec3(
                    float(pose.get("x", 0)),
                    float(pose.get("y", 0)),
                    float(pose.get("z", 0)),
                ),
                width_m=float(drawing.get("width_m") or default_width),
            )
        )
        seen.add(key)
    for model in state.get("models") or []:
        model_id = str(model.get("id") or "")
        key = f"steam.frame.mcp.model.{model_id}" if model_id else ""
        if not key or key in seen:
            continue
        scale = model.get("scale")
        if isinstance(scale, (list, tuple)) and scale:
            width = max(float(v) for v in scale)
        else:
            width = float(scale or 0.2)
        panels.append(
            Panel(
                key=key,
                position=Vec3(
                    float(model.get("x", 0)),
                    float(model.get("y", 0)),
                    float(model.get("z", 0)),
                ),
                width_m=width,
            )
        )
        seen.add(key)
    chap = state.get("chaperone") or {}
    chaperone = Chaperone(
        min_x=float(chap.get("min_x", -1)),
        max_x=float(chap.get("max_x", 1)),
        min_z=float(chap.get("min_z", -1)),
        max_z=float(chap.get("max_z", 1)),
        floor_y=float(chap.get("floor_y", 0)),
        play_width=float(chap.get("play_width", 2)),
        play_depth=float(chap.get("play_depth", 2)),
        valid=bool(chap.get("valid", True)),
    )
    return hmd_position, panels, chaperone, hmd_matrix


def _overlay_pose(state: dict[str, Any], overlay_key: str | None) -> tuple[Vec3, float] | None:
    if not overlay_key:
        return None
    for overlay in state.get("overlays") or []:
        if str(overlay.get("key") or "") != overlay_key:
            continue
        pose = (overlay.get("pose") or {}).get("position") or {}
        return (
            Vec3(float(pose.get("x", 0)), float(pose.get("y", 1.4)), float(pose.get("z", -1))),
            float(overlay.get("width_m") or 1.0),
        )
    return None


def _listed_windows() -> list[dict[str, Any]]:
    try:
        return list_windows_impl()
    except OSError:
        return []


def _overlay_key_for_window(pid: int | None, window_id: int | None) -> str | None:
    for window in _listed_windows():
        if window_id is not None and window.get("window_id") == window_id:
            key = window.get("overlay_key")
            return str(key) if key else None
        if pid is not None and window.get("pid") == pid:
            key = window.get("overlay_key")
            return str(key) if key else None
    return None


def _focused_overlay_key() -> str | None:
    for window in _listed_windows():
        if window.get("focused") and window.get("overlay_key"):
            return str(window["overlay_key"])
    return None


def _avatar_glide(
    status: str,
    *,
    move_cursor: bool = True,
    point: Vec3 | None = None,
    overlay_key: str | None = None,
) -> dict[str, Any] | None:
    """Glide the OEM Grok cursor as the agent avatar. No-op when move_cursor is false."""
    if not move_cursor:
        return None
    params: dict[str, Any] = {"status": status, "duration_s": 0.4}
    state = _daemon_call("get_spatial_state")
    if "error" not in state:
        hmd, panels, chaperone, hmd_matrix = _spatial_from_state(state)
        parked: Vec3 | None = point
        overlay = _overlay_pose(state, overlay_key)
        if overlay is not None:
            parked = park_beside_panel(overlay[0], overlay[1], hmd, hmd_matrix)
        if parked is None:
            parked = cursor_first_sequence(None, hmd, panels, chaperone, hmd_matrix).point
        params.update(parked.as_dict())
    result = _daemon_call("cursor_glide", params)
    result.setdefault("status", status)
    result.setdefault("move_cursor", True)
    return result


def health_check() -> dict[str, Any]:
    return health_check_impl(get_client())


def get_spatial_state() -> dict[str, Any]:
    state = _daemon_call("get_spatial_state")
    windows = list_windows_impl()
    vrcmd = vrcmd_path()
    overlays_cli: list[dict[str, Any]] = []
    if vrcmd:
        proc = run_cmd([vrcmd, "--overlays"], timeout_s=8.0)
        overlays_cli = [
            {
                "key": item.key,
                "visible": item.visible,
                "width_px": item.width_px,
                "height_px": item.height_px,
                "flags": item.flags,
                "width_m": item.width_m,
            }
            for item in parse_vrcmd_overlays(proc.stdout)
        ]
    if "error" in state and not state.get("overlays"):
        state = {"ok": False, "error": state.get("error"), "overlays": []}
    state["controllers"] = normalize_controllers(state.get("controllers"))
    state["gamescope_windows"] = windows
    state["vrcmd_overlays"] = overlays_cli
    return state


def list_windows() -> dict[str, Any]:
    windows = list_windows_impl()
    return {"ok": True, "windows": windows, "count": len(windows)}


def launch_floating_app(
    command: Sequence[str] | str,
    timeout_s: float = 8.0,
    dock_location: str = "world",
    move_cursor: bool = True,
) -> dict[str, Any]:
    if isinstance(command, str):
        argv = command.split()
    else:
        argv = list(command)
    avatar = _avatar_glide(CURSOR_STATUS["launch"], move_cursor=move_cursor)
    result = launch_floating_app_impl(argv, timeout_s=timeout_s, dock_location=dock_location)
    parked = None
    if move_cursor and result.overlay_key:
        parked = _avatar_glide(
            CURSOR_STATUS["launch"], move_cursor=True, overlay_key=result.overlay_key
        )
    out: dict[str, Any] = {
        "ok": True,
        "pid": result.pid,
        "command": result.command,
        "overlay_key": result.overlay_key,
        "window_id": result.window_id,
        "mapped": result.mapped,
        "dock_location": result.dock_location,
        "docked": result.docked,
        "notes": result.notes,
        "move_cursor": move_cursor,
    }
    if parked or avatar:
        out["cursor"] = parked or avatar
    return out


def close_window(
    pid: int | None = None,
    window_id: int | None = None,
    move_cursor: bool = True,
) -> dict[str, Any]:
    overlay_key = _overlay_key_for_window(pid, window_id) if move_cursor else None
    avatar = None
    if pid is not None or window_id is not None:
        avatar = _avatar_glide(
            CURSOR_STATUS["close"], move_cursor=move_cursor, overlay_key=overlay_key
        )
    result = close_window_impl(pid=pid, window_id=window_id)
    result["move_cursor"] = move_cursor
    if avatar:
        result["cursor"] = avatar
    return result


def capture_screen(path: str | None = None, include_base64: bool = False) -> dict[str, Any]:
    return capture_screen_impl(path=path, include_base64=include_base64)


def input_action(
    action: str,
    dx: float = 0.0,
    dy: float = 0.0,
    x: float = 0.0,
    y: float = 0.0,
    button: int = 1,
    scroll_x: int = 0,
    scroll_y: int = 0,
    key: str | None = None,
    text: str | None = None,
    dry_run: bool = False,
    move_cursor: bool = True,
) -> dict[str, Any]:
    avatar = None
    if not dry_run:
        overlay_key = _focused_overlay_key() if move_cursor else None
        avatar = _avatar_glide(
            CURSOR_STATUS.get(action, "clicking"),
            move_cursor=move_cursor,
            overlay_key=overlay_key,
        )
    result = input_action_impl(
        action=action,
        dx=dx,
        dy=dy,
        x=x,
        y=y,
        button=button,
        scroll_x=scroll_x,
        scroll_y=scroll_y,
        key=key,
        text=text,
        dry_run=dry_run,
    )
    result["move_cursor"] = bool(move_cursor and not dry_run)
    if avatar:
        result["cursor"] = avatar
    return result


def cursor_glide(
    x: float | None = None,
    y: float | None = None,
    z: float | None = None,
    duration_s: float = 0.45,
    auto_stage: bool = False,
    status: str | None = None,
    idle_timeout_s: float | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"duration_s": duration_s}
    if status:
        params["status"] = status
    if idle_timeout_s is not None:
        params["idle_timeout_s"] = idle_timeout_s
    explicit = x is not None and y is not None and z is not None
    if explicit and not auto_stage:
        params.update({"x": x, "y": y, "z": z})
    else:
        params["auto_stage"] = True
        state = _daemon_call("get_spatial_state")
        if "error" not in state:
            hmd, panels, chaperone, hmd_matrix = _spatial_from_state(state)
            staged = cursor_first_sequence(None, hmd, panels, chaperone, hmd_matrix)
            params.update(staged.point.as_dict())
            params["auto_stage"] = False
    result = _daemon_call("cursor_glide", params)
    result.setdefault("cursor_first", True)
    return result


def cursor_hide() -> dict[str, Any]:
    return _daemon_call("cursor_hide")


def draw_callout(
    title: str,
    body: str = "",
    badge: str = "",
    x: float | None = None,
    y: float | None = None,
    z: float | None = None,
    cursor_first: bool = True,
    move_cursor: bool = True,
) -> dict[str, Any]:
    use_cursor = bool(cursor_first and move_cursor)
    params: dict[str, Any] = {
        "title": title,
        "body": body,
        "badge": badge,
        "cursor_first": use_cursor,
        "move_cursor": use_cursor,
        "status": CURSOR_STATUS["draw"] if use_cursor else "",
    }
    if x is not None and y is not None and z is not None:
        params.update({"x": x, "y": y, "z": z})
    else:
        state = _daemon_call("get_spatial_state")
        if "error" not in state:
            hmd, panels, chaperone, hmd_matrix = _spatial_from_state(state)
            staged = cursor_first_sequence(None, hmd, panels, chaperone, hmd_matrix)
            params.update(staged.point.as_dict())
            params["staged"] = True
    result = _daemon_call("draw_callout", params)
    result.setdefault("sequence", ["cursor_glide", "spawn"] if use_cursor else ["spawn"])
    result["move_cursor"] = use_cursor
    return result


def draw_3d_object(
    kind: str = "cube",
    x: float | None = None,
    y: float | None = None,
    z: float | None = None,
    width_m: float = 0.28,
    cursor_first: bool = True,
    move_cursor: bool = True,
) -> dict[str, Any]:
    use_cursor = bool(cursor_first and move_cursor)
    params: dict[str, Any] = {
        "kind": kind,
        "width_m": width_m,
        "cursor_first": use_cursor,
        "move_cursor": use_cursor,
        "status": CURSOR_STATUS["draw"] if use_cursor else "",
    }
    if x is not None and y is not None and z is not None:
        params.update({"x": x, "y": y, "z": z})
    else:
        state = _daemon_call("get_spatial_state")
        if "error" not in state:
            hmd, panels, chaperone, hmd_matrix = _spatial_from_state(state)
            staged = cursor_first_sequence(None, hmd, panels, chaperone, hmd_matrix)
            params.update(staged.point.as_dict())
    result = _daemon_call("draw_3d_object", params)
    result.setdefault("sequence", ["cursor_glide", "spawn"] if use_cursor else ["spawn"])
    result["move_cursor"] = use_cursor
    return result


def spawn_3d_model(
    source: str,
    x: float | None = None,
    y: float | None = None,
    z: float | None = None,
    scale: float | list[float] = 0.2,
    rotation: list[float] | None = None,
    euler_deg: list[float] | None = None,
    color: str | None = None,
    solid: bool = False,
    opacity: float = 1.0,
    wireframe: bool = False,
    model_id: str | None = None,
    auto_stage: bool = True,
    move_cursor: bool = True,
) -> dict[str, Any]:
    resolved = resolve_model_source(source)
    if not resolved.get("ok"):
        return {"ok": False, "error": resolved.get("error", "invalid source"), "source": source}

    params: dict[str, Any] = {
        "source": resolved["source"],
        "scale": scale,
        "solid": solid,
        "opacity": opacity,
        "wireframe": wireframe,
    }
    if model_id:
        params["id"] = model_id
    if color:
        params["color"] = color
    if rotation is not None:
        params["rotation"] = list(rotation)
    if euler_deg is not None:
        params["euler_deg"] = list(euler_deg)

    staged = False
    explicit = x is not None and y is not None and z is not None
    if explicit:
        params.update({"x": x, "y": y, "z": z})
    elif auto_stage:
        state = _daemon_call("get_spatial_state")
        if "error" not in state:
            hmd, panels, chaperone, hmd_matrix = _spatial_from_state(state)
            staged_pt = cursor_first_sequence(None, hmd, panels, chaperone, hmd_matrix)
            params.update(staged_pt.point.as_dict())
            staged = True
        else:
            params.update({"x": 0.0, "y": 1.4, "z": -1.0})
    else:
        params.update({"x": 0.0, "y": 1.4, "z": -1.0})

    avatar = None
    if move_cursor:
        point = Vec3(float(params["x"]), float(params["y"]), float(params["z"]))
        avatar = _avatar_glide(CURSOR_STATUS["spawn"], move_cursor=True, point=point)

    result = _daemon_call("spawn_3d_model", params)
    result.setdefault("sequence", ["cursor_glide", "spawn"] if move_cursor else ["spawn"])
    result["move_cursor"] = move_cursor
    result["converted"] = bool(resolved.get("converted"))
    result["source"] = resolved["source"]
    result["staged"] = staged
    if avatar:
        result["cursor"] = avatar
    return result


def remove_3d_model(model_id: str, move_cursor: bool = True) -> dict[str, Any]:
    avatar = _avatar_glide(CURSOR_STATUS["clear"], move_cursor=move_cursor)
    result = _daemon_call("remove_3d_model", {"id": model_id})
    result["move_cursor"] = move_cursor
    if avatar:
        result["cursor"] = avatar
    return result


def clear_drawings(
    drawing_id: str | None = None,
    move_cursor: bool = True,
    include_models: bool = True,
) -> dict[str, Any]:
    overlay_key = f"steam.frame.mcp.{drawing_id}" if drawing_id else None
    avatar = _avatar_glide(CURSOR_STATUS["clear"], move_cursor=move_cursor, overlay_key=overlay_key)
    params: dict[str, Any] = {"include_models": bool(include_models and not drawing_id)}
    if drawing_id:
        params["id"] = drawing_id
    result = _daemon_call("clear_drawings", params)
    result["move_cursor"] = move_cursor
    result["include_models"] = params["include_models"]
    if avatar:
        result["cursor"] = avatar
    return result
