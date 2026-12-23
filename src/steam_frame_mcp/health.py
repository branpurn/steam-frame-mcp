"""Health probes for daemon, SteamVR, Gamescope PerAppId, EI socket, DISPLAY=:0."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from steam_frame_mcp.daemon_client import DaemonClient, DaemonError
from steam_frame_mcp.parsers import parse_gamescopectl_focus_info
from steam_frame_mcp.runtime import ei_socket_path, run_cmd, steamvr_root, vrcmd_path, which
from steam_frame_mcp.x11util import xprop_root


def health_check(client: DaemonClient | None = None) -> dict[str, Any]:
    client = client or DaemonClient()
    daemon: dict[str, Any] = {
        "socket": client.socket_path,
        "socket_present": Path(client.socket_path).exists(),
        "ok": False,
    }
    if daemon["socket_present"]:
        try:
            ping = client.ping()
            daemon["ok"] = bool(ping.get("ok"))
            daemon["backend"] = ping.get("backend")
            daemon["ready"] = ping.get("ready")
        except DaemonError as exc:
            daemon["error"] = str(exc)

    steamvr_present = steamvr_root().exists()
    vrcmd = vrcmd_path()
    gamescope = which("gamescopectl")
    focus: dict[str, Any] = {"available": bool(gamescope), "per_app_id": False}
    if gamescope:
        proc = run_cmd([gamescope, "focus_info"], timeout_s=5.0)
        parsed = parse_gamescopectl_focus_info(proc.stdout + "\n" + proc.stderr)
        focus["raw_ok"] = proc.returncode == 0
        focus["strategy"] = parsed.strategy
        strategy = (parsed.strategy or "") + parsed.raw
        focus["per_app_id"] = "perappid" in strategy.lower().replace(" ", "").replace("_", "")
        focus["focused_window"] = parsed.focused_window

    root = xprop_root(
        "GAMESCOPE_FOCUSABLE_WINDOWS",
        "GAMESCOPE_FOCUSED_WINDOW",
        "GAMESCOPE_MAIN_STEAMVR_OVERLAY",
    )
    ei = ei_socket_path()
    display = os.environ.get("DISPLAY", "")
    display_ok = False
    if which("xprop"):
        probe = run_cmd(["xprop", "-root"], env={"DISPLAY": ":0"}, timeout_s=3.0)
        display_ok = probe.returncode == 0

    return {
        "ok": bool(daemon.get("ok")),
        "daemon": daemon,
        "steamvr": {
            "root": str(steamvr_root()),
            "present": steamvr_present,
            "vrcmd": vrcmd,
        },
        "gamescope": focus,
        "x11": {
            "display_env": display,
            "display_0_ok": display_ok,
            "focusable_windows": root.get("GAMESCOPE_FOCUSABLE_WINDOWS"),
            "focused_window": root.get("GAMESCOPE_FOCUSED_WINDOW"),
            "main_steamvr_overlay": root.get("GAMESCOPE_MAIN_STEAMVR_OVERLAY"),
        },
        "ei": {
            "socket": str(ei),
            "present": ei.exists(),
        },
    }
