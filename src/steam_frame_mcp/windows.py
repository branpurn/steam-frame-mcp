"""Launch and close floating X11 apps on DISPLAY=:0 without poking Gamescope properties."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from steam_frame_mcp.daemon_client import DaemonClient, DaemonError
from steam_frame_mcp.parsers import (
    GamescopeWindow,
    OverlayInfo,
    match_windows_to_overlays,
    parse_focusable_windows,
    parse_vrcmd_overlays,
)
from steam_frame_mcp.runtime import run_cmd, vrcmd_path
from steam_frame_mcp.x11util import send_wm_delete, xprop_root, xprop_window

# PIDs launched through this process, used by close_window.
TRACKED_PIDS: dict[int, dict[str, Any]] = {}


@dataclass
class LaunchResult:
    pid: int
    command: list[str]
    overlay_key: str | None = None
    window_id: int | None = None
    mapped: bool = False
    notes: list[str] = field(default_factory=list)


def live_overlays() -> list[OverlayInfo]:
    overlays: list[OverlayInfo] = []
    vrcmd = vrcmd_path()
    if vrcmd:
        env_path = os.environ.get("LD_LIBRARY_PATH", "")
        extra = "/opt/steamvr/bin/linuxarm64"
        merged = extra if not env_path else extra + ":" + env_path
        proc = run_cmd([vrcmd, "--overlays"], env={"LD_LIBRARY_PATH": merged}, timeout_s=8.0)
        if proc.returncode == 0:
            overlays = parse_vrcmd_overlays(proc.stdout)
    names_missing = any(not item.name for item in overlays)
    if names_missing or not overlays:
        try:
            state = DaemonClient().call("get_spatial_state")
        except DaemonError:
            state = {}
        by_key = {item.key: item for item in overlays}
        for raw in state.get("overlays") or []:
            key = str(raw.get("key") or "")
            if not key:
                continue
            name = str(raw.get("name") or "")
            if key in by_key:
                if not by_key[key].name and name:
                    by_key[key].name = name
            else:
                overlays.append(OverlayInfo(key=key, name=name, visible=bool(raw.get("visible"))))
                by_key[key] = overlays[-1]
    return overlays


def _overlay_keys() -> list[str]:
    return [item.key for item in live_overlays()]


def list_windows() -> list[dict[str, Any]]:
    root = xprop_root(
        "GAMESCOPE_FOCUSABLE_WINDOWS",
        "GAMESCOPE_FOCUSED_WINDOW",
        "GAMESCOPE_MAIN_STEAMVR_OVERLAY",
    )
    windows = parse_focusable_windows(root.get("GAMESCOPE_FOCUSABLE_WINDOWS"))
    focused = root.get("GAMESCOPE_FOCUSED_WINDOW")
    metadata: dict[int, dict[str, Any]] = {}
    for window in windows:
        meta = xprop_window(window.window_id)
        metadata[window.window_id] = meta
        title = meta.get("_NET_WM_NAME") or meta.get("WM_NAME")
        if isinstance(title, str):
            window.title = title
        wm_class = meta.get("WM_CLASS")
        if isinstance(wm_class, str):
            window.wm_class = wm_class
        window_type = meta.get("_NET_WM_WINDOW_TYPE")
        if isinstance(window_type, str):
            window.window_type = window_type
        if window.pid is None and isinstance(meta.get("_NET_WM_PID"), int):
            window.pid = meta["_NET_WM_PID"]
    match_windows_to_overlays(windows, overlays=live_overlays())
    result: list[dict[str, Any]] = []
    for window in windows:
        meta = metadata.get(window.window_id) or {}
        result.append(
            {
                "window_id": window.window_id,
                "app_id": window.app_id,
                "pid": window.pid,
                "title": window.title,
                "wm_class": window.wm_class or meta.get("WM_CLASS"),
                "window_type": window.window_type or meta.get("_NET_WM_WINDOW_TYPE"),
                "overlay_key": window.overlay_key,
                "focused": focused == window.window_id,
            }
        )
    return result


def launch_floating_app(
    command: Sequence[str],
    timeout_s: float = 8.0,
    poll_interval_s: float = 0.25,
) -> LaunchResult:
    if not command:
        raise ValueError("command is required")
    env = os.environ.copy()
    env["DISPLAY"] = ":0"
    # Do not set or rewrite GAMESCOPE_* / STEAM_GAME properties.
    proc = subprocess.Popen(  # noqa: S603
        list(command),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    TRACKED_PIDS[proc.pid] = {"command": list(command), "window_id": None}
    result = LaunchResult(pid=proc.pid, command=list(command))
    deadline = time.time() + timeout_s
    before_windows = list_windows()
    before_ids = {item["window_id"] for item in before_windows}
    before_overlay_keys = {
        item["overlay_key"] for item in before_windows if item.get("overlay_key")
    }
    before_overlay_keys.update(_overlay_keys())
    while time.time() < deadline:
        time.sleep(poll_interval_s)
        windows = list_windows()
        for window in windows:
            pid_match = window.get("pid") == proc.pid
            new_window = window["window_id"] not in before_ids
            if pid_match or new_window:
                result.window_id = int(window["window_id"])
                result.overlay_key = window.get("overlay_key")
                result.mapped = True
                TRACKED_PIDS[proc.pid]["window_id"] = result.window_id
                if result.overlay_key:
                    return result
        overlay_keys = _overlay_keys()
        new_keys = [
            key
            for key in overlay_keys
            if key.startswith("gamescope.gamescope-0.window.") and key not in before_overlay_keys
        ]
        if result.mapped and new_keys:
            result.overlay_key = new_keys[0]
            return result
    if result.mapped:
        result.notes.append("overlay key not detected before timeout")
        return result
    result.notes.append("window not detected before timeout")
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
        if send_wm_delete(int(window_id)):
            closed_via = "WM_DELETE_WINDOW"
        else:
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
