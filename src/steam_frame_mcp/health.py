"""Health probes for daemon, SteamVR, Gamescope PerAppId, EI socket, DISPLAY=:0."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from steam_frame_mcp.daemon_client import DaemonClient, DaemonError
from steam_frame_mcp.parsers import (
    overlays_indicate_per_app_id,
    parse_gamescopectl_focus_info,
    text_indicates_per_app_id,
)
from steam_frame_mcp.runtime import ei_socket_path, run_cmd, steamvr_root, vrcmd_path, which
from steam_frame_mcp.windows import live_overlays
from steam_frame_mcp.x11util import xprop_root


def gamescope_cmdline_has_per_app_id(proc_root: Path | str = "/proc") -> bool:
    root = Path(proc_root)
    if not root.exists():
        return False
    try:
        entries = list(root.iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        cmdline = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
        lower = cmdline.lower()
        if "gamescope" not in lower:
            continue
        if "--virtual-connector-strategy" in lower and text_indicates_per_app_id(cmdline):
            return True
        if text_indicates_per_app_id(cmdline) and "virtual-connector-strategy" in lower:
            return True
    return False


def read_gamescope_session_journal() -> str:
    journalctl = which("journalctl")
    if not journalctl:
        return ""
    proc = run_cmd(
        [
            journalctl,
            "--user",
            "-u",
            "gamescope-session",
            "-n",
            "160",
            "--no-pager",
            "-o",
            "cat",
        ],
        timeout_s=4.0,
    )
    return (proc.stdout or "") + "\n" + (proc.stderr or "")


def detect_per_app_id(
    focus_text: str = "",
    overlay_keys: list[str] | None = None,
    journal_text: str | None = None,
    proc_root: Path | str = "/proc",
) -> dict[str, Any]:
    """Detect Gamescope PerAppId from focus_info, overlays, cmdline, or the session journal."""
    parsed = parse_gamescopectl_focus_info(focus_text)
    sources: list[str] = []
    if text_indicates_per_app_id((parsed.strategy or "") + "\n" + parsed.raw):
        sources.append("focus_info")
    keys = overlay_keys if overlay_keys is not None else [item.key for item in live_overlays()]
    if overlays_indicate_per_app_id(keys):
        sources.append("overlays")
    if gamescope_cmdline_has_per_app_id(proc_root):
        sources.append("cmdline")
    journal = journal_text if journal_text is not None else ""
    if journal and text_indicates_per_app_id(journal):
        sources.append("journal")
    strategy = parsed.strategy
    if not strategy and sources:
        strategy = "PerAppId"
    return {
        "per_app_id": bool(sources),
        "strategy": strategy,
        "focused_window": parsed.focused_window,
        "sources": sources,
        "focus_stdout_empty": not bool((focus_text or "").strip()),
    }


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
    overlay_keys = [item.key for item in live_overlays()]
    focus: dict[str, Any] = {"available": bool(gamescope), "per_app_id": False}
    focus_text = ""
    if gamescope:
        proc = run_cmd([gamescope, "focus_info"], timeout_s=5.0)
        focus_text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        focus["raw_ok"] = proc.returncode == 0
        # Stock Steam Frame writes focus_info to the gamescope-session journal, not stdout.
        if not focus_text.strip() or not text_indicates_per_app_id(focus_text):
            journal_text = read_gamescope_session_journal()
        else:
            journal_text = ""
        detected = detect_per_app_id(
            focus_text=focus_text,
            overlay_keys=overlay_keys,
            journal_text=journal_text,
        )
        focus["strategy"] = detected["strategy"]
        focus["per_app_id"] = detected["per_app_id"]
        focus["focused_window"] = detected["focused_window"]
        focus["sources"] = detected["sources"]
        focus["focus_stdout_empty"] = detected["focus_stdout_empty"]
    else:
        detected = detect_per_app_id(overlay_keys=overlay_keys, journal_text="")
        focus["per_app_id"] = detected["per_app_id"]
        focus["strategy"] = detected["strategy"]
        focus["sources"] = detected["sources"]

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
