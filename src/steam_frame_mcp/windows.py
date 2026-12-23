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
    match_windows_to_overlays,
    overlay_key_for_window,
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


def _overlay_keys() -> list[str]:
    vrcmd = vrcmd_path()
    if not vrcmd:
        return []
    env_path = os.environ.get("LD_LIBRARY_PATH", "")
    extra = "/opt/steamvr/bin/linuxarm64"
    merged = extra if not env_path else extra + ":" + env_path
    proc = run_cmd([vrcmd, "--overlays"], env={"LD_LIBRARY_PATH": merged}, timeout_s=8.0)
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
    before_ids = {item["window_id"] for item in list_windows()}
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
                return result
        overlay_keys = _overlay_keys()
        for key in overlay_keys:
            if key.startswith("gamescope.gamescope-0.window.") and key not in {
                overlay_key_for_window(i) for i in before_ids
            }:
                result.overlay_key = key
                try:
                    result.window_id = int(key.rsplit(".", 1)[-1])
                except ValueError:
                    result.window_id = None
                result.mapped = True
                TRACKED_PIDS[proc.pid]["window_id"] = result.window_id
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
