"""Launch and close floating X11 apps on DISPLAY=:0 without poking Gamescope properties."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from steam_frame_mcp.parsers import (
    GamescopeWindow,
    is_gamescope_window_overlay_key,
    match_windows_to_overlays,
    overlay_key_for_window,
    parse_focusable_windows,
    parse_vrcmd_overlays,
)
from steam_frame_mcp.runtime import run_cmd, vrcmd_lib_env, vrcmd_path, which
from steam_frame_mcp.x11util import send_wm_delete, xprop_root, xprop_window

# PIDs launched through this process, used by close_window.
TRACKED_PIDS: dict[int, dict[str, Any]] = {}

DOCK_WORLD = "world"
DOCK_LEFT = "lefthand"
DOCK_RIGHT = "righthand"
DOCK_DASHBOARD = "dashboard"
DOCK_LOCATIONS = (DOCK_WORLD, DOCK_LEFT, DOCK_RIGHT, DOCK_DASHBOARD)


@dataclass
class LaunchResult:
    pid: int
    command: list[str]
    overlay_key: str | None = None
    window_id: int | None = None
    mapped: bool = False
    dock_location: str = DOCK_WORLD
    docked: bool = False
    notes: list[str] = field(default_factory=list)


def _overlay_keys() -> list[str]:
    vrcmd = vrcmd_path()
    if not vrcmd:
        return []
    proc = run_cmd([vrcmd, "--overlays"], env=vrcmd_lib_env(), timeout_s=8.0)
    if proc.returncode != 0:
        return []
    return [item.key for item in parse_vrcmd_overlays(proc.stdout)]


def list_windows() -> list[dict[str, Any]]:
    root = xprop_root(
        "GAMESCOPE_FOCUSABLE_WINDOWS",
        "GAMESCOPE_FOCUSED_WINDOW",
        "GAMESCOPE_MAIN_STEAMVR_OVERLAY",
    )
    windows = parse_focusable_windows(root.get("GAMESCOPE_FOCUSABLE_WINDOWS"))
    overlay_keys = _overlay_keys()
    match_windows_to_overlays(windows, overlay_keys)
    focused = root.get("GAMESCOPE_FOCUSED_WINDOW")
    result: list[dict[str, Any]] = []
    for window in windows:
        meta = xprop_window(window.window_id)
        title = meta.get("_NET_WM_NAME") or meta.get("WM_NAME")
        wm_class = meta.get("WM_CLASS")
        window_type = meta.get("_NET_WM_WINDOW_TYPE")
        pid = window.pid
        if pid is None and isinstance(meta.get("_NET_WM_PID"), int):
            pid = meta["_NET_WM_PID"]
        key = window.overlay_key or overlay_key_for_window(window.window_id)
        result.append(
            {
                "window_id": window.window_id,
                "app_id": window.app_id,
                "pid": pid,
                "title": title,
                "wm_class": wm_class,
                "window_type": window_type,
                "overlay_key": key,
                "focused": focused == window.window_id,
            }
        )
    return result


def parse_flatpak_apps(text: str) -> list[tuple[str, str]]:
    """Parse `flatpak list --app` into (application_id, name) pairs."""
    apps: list[tuple[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("name"):
            continue
        if "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
        else:
            parts = line.split()
        if not parts:
            continue
        app_id = None
        name = ""
        for part in parts:
            if "." in part and not part.startswith("."):
                app_id = part
                break
        if app_id is None:
            continue
        for part in parts:
            if part != app_id and not part[0].isdigit() and part.lower() not in {
                "stable",
                "beta",
                "user",
                "system",
            }:
                name = part
                break
        apps.append((app_id, name))
    return apps


def resolve_flatpak_app_id(command_name: str, listing: str) -> str | None:
    """Match a short command (firefox) or app id to a Flatpak application id."""
    needle = command_name.strip()
    if not needle:
        return None
    lower = needle.lower()
    apps = parse_flatpak_apps(listing)
    for app_id, _name in apps:
        if app_id.lower() == lower:
            return app_id
    for app_id, name in apps:
        if name.lower() == lower:
            return app_id
        if app_id.rsplit(".", 1)[-1].lower() == lower:
            return app_id
    return None


def resolve_launch_command(command: Sequence[str], listing: str | None = None) -> list[str]:
    """Use PATH binaries as-is; otherwise map common names to `flatpak run <id>`."""
    argv = [str(part) for part in command]
    if not argv:
        raise ValueError("command is required")
    if argv[0] == "flatpak":
        return argv
    binary = argv[0]
    rest = argv[1:]
    if os.path.sep in binary or os.path.isabs(binary):
        return argv
    if which(binary):
        return argv
    text = listing
    if text is None:
        flatpak = which("flatpak")
        if not flatpak:
            return argv
        proc = run_cmd(
            [flatpak, "list", "--app", "--columns=application,name"],
            timeout_s=8.0,
        )
        if proc.returncode != 0:
            proc = run_cmd([flatpak, "list", "--app"], timeout_s=8.0)
        if proc.returncode != 0:
            return argv
        text = proc.stdout
    app_id = resolve_flatpak_app_id(binary, text)
    if not app_id:
        return argv
    return ["flatpak", "run", app_id, *rest]


def normalize_dock_location(location: str | None) -> str:
    value = (location or DOCK_WORLD).strip().lower()
    if value not in DOCK_LOCATIONS:
        raise ValueError(
            f"dock_location must be one of {', '.join(DOCK_LOCATIONS)}"
        )
    return value


def dock_overlay(overlay_key: str, location: str = DOCK_WORLD) -> dict[str, Any]:
    """Float a Gamescope overlay out of the dashboard tab bar via vrcmd --dock-overlay."""
    loc = normalize_dock_location(location)
    if loc == DOCK_DASHBOARD:
        return {"ok": True, "docked": False, "dock_location": loc, "skipped": True}
    if not is_gamescope_window_overlay_key(overlay_key):
        return {
            "ok": False,
            "docked": False,
            "dock_location": loc,
            "error": "overlay key is not a gamescope window overlay",
        }
    vrcmd = vrcmd_path()
    if not vrcmd:
        return {"ok": False, "docked": False, "dock_location": loc, "error": "vrcmd not found"}
    proc = run_cmd(
        [vrcmd, "--dock-overlay", loc, overlay_key],
        env=vrcmd_lib_env(),
        timeout_s=8.0,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "docked": False,
            "dock_location": loc,
            "error": (proc.stderr or proc.stdout).strip() or "vrcmd --dock-overlay failed",
        }
    return {"ok": True, "docked": True, "dock_location": loc}


def _new_window_overlay_keys(current_keys: Sequence[str], before_keys: set[str]) -> list[str]:
    return [
        key
        for key in current_keys
        if is_gamescope_window_overlay_key(key) and key not in before_keys
    ]


def launch_floating_app(
    command: Sequence[str],
    timeout_s: float = 8.0,
    poll_interval_s: float = 0.25,
    dock_location: str = DOCK_WORLD,
) -> LaunchResult:
    if not command:
        raise ValueError("command is required")
    loc = normalize_dock_location(dock_location)
    argv = resolve_launch_command(command)
    env = os.environ.copy()
    env["DISPLAY"] = ":0"
    # Do not set or rewrite GAMESCOPE_* / STEAM_GAME properties.
    before_windows = list_windows()
    before_ids = {item["window_id"] for item in before_windows}
    before_keys = set(_overlay_keys())
    for item in before_windows:
        key = item.get("overlay_key")
        if isinstance(key, str) and is_gamescope_window_overlay_key(key):
            before_keys.add(key)
        elif isinstance(item.get("window_id"), int):
            before_keys.add(overlay_key_for_window(int(item["window_id"])))
    proc = subprocess.Popen(  # noqa: S603
        argv,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    TRACKED_PIDS[proc.pid] = {"command": argv, "window_id": None}
    result = LaunchResult(pid=proc.pid, command=argv, dock_location=loc)
    if argv != list(command):
        result.notes.append("resolved via flatpak")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(poll_interval_s)
        overlay_keys = list(_overlay_keys())
        windows = list_windows()
        for window in windows:
            key = window.get("overlay_key")
            if isinstance(key, str):
                overlay_keys.append(key)
            elif isinstance(window.get("window_id"), int):
                overlay_keys.append(overlay_key_for_window(int(window["window_id"])))
        new_keys = _new_window_overlay_keys(overlay_keys, before_keys)
        matched: dict[str, Any] | None = None
        for window in windows:
            overlay_key = window.get("overlay_key")
            pid_match = window.get("pid") == proc.pid
            new_window = window.get("window_id") not in before_ids
            new_overlay = (
                isinstance(overlay_key, str)
                and is_gamescope_window_overlay_key(overlay_key)
                and overlay_key in new_keys
            )
            if pid_match and new_overlay:
                matched = window
                break
            if matched is None and new_window and new_overlay:
                matched = window
        if matched is not None:
            result.window_id = int(matched["window_id"])
            result.overlay_key = matched.get("overlay_key")
            result.mapped = True
            TRACKED_PIDS[proc.pid]["window_id"] = result.window_id
            break
        if new_keys:
            key = max(new_keys, key=lambda item: int(item.rsplit(".", 1)[-1]))
            result.overlay_key = key
            try:
                result.window_id = int(key.rsplit(".", 1)[-1])
            except ValueError:
                result.window_id = None
            result.mapped = True
            TRACKED_PIDS[proc.pid]["window_id"] = result.window_id
            break
    else:
        result.notes.append("window not detected before timeout")
        return result

    if result.overlay_key and loc != DOCK_DASHBOARD:
        dock = dock_overlay(result.overlay_key, loc)
        result.docked = bool(dock.get("docked"))
        if not dock.get("ok"):
            result.notes.append(str(dock.get("error") or "dock overlay failed"))
    elif loc == DOCK_DASHBOARD:
        result.notes.append("left in dashboard")
    return result


def close_window(
    pid: int | None = None,
    window_id: int | None = None,
) -> dict[str, Any]:
    notes: list[str] = []
    if window_id is None and pid is not None:
        tracked = TRACKED_PIDS.get(pid) or {}
        window_id = tracked.get("window_id")
        if window_id is None:
            for window in list_windows():
                if window.get("pid") == pid:
                    window_id = int(window["window_id"])
                    break
    closed_via = None
    if window_id is not None:
        try:
            if send_wm_delete(int(window_id)):
                closed_via = "WM_DELETE_WINDOW"
            else:
                notes.append("WM_DELETE_WINDOW unavailable")
        except Exception:
            notes.append("WM_DELETE_WINDOW unavailable")
    if pid is not None:
        try:
            os.kill(pid, signal.SIGTERM)
            closed_via = closed_via or "SIGTERM"
        except ProcessLookupError:
            notes.append("pid already exited")
        except PermissionError:
            notes.append("SIGTERM not permitted")
        TRACKED_PIDS.pop(pid, None)
    if closed_via is None:
        return {"ok": False, "notes": notes or ["no pid or window_id provided"]}
    return {
        "ok": True,
        "pid": pid,
        "window_id": window_id,
        "closed_via": closed_via,
        "notes": notes,
    }


def gamescope_windows_snapshot() -> list[GamescopeWindow]:
    root = xprop_root("GAMESCOPE_FOCUSABLE_WINDOWS")
    return parse_focusable_windows(root.get("GAMESCOPE_FOCUSABLE_WINDOWS"))
