"""On-demand Gamescope libei input: connect, act, disconnect."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from steam_frame_mcp.runtime import ei_socket_path, run_cmd, which

VALID_ACTIONS = {"move", "move_abs", "click", "scroll", "key", "type_text"}


def find_ei_helper() -> str | None:
    env = os.environ.get("FRAME_EI_INPUT")
    if env and Path(env).exists():
        return env
    found = which("frame-ei-input")
    if found:
        return found
    home_local = Path.home() / ".local" / "bin" / "frame-ei-input"
    if home_local.exists():
        return str(home_local)
    repo_build = Path(__file__).resolve().parents[2] / "daemon" / "build" / "frame-ei-input"
    if repo_build.exists():
        return str(repo_build)
    return None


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
    allow_uinput: bool = True,
) -> dict[str, Any]:
    if action not in VALID_ACTIONS:
        return {"ok": False, "error": f"unsupported action: {action}"}
    helper = find_ei_helper()
    socket = str(ei_socket_path())
    if helper is None:
        if dry_run:
            return {
                "ok": True,
                "backend": "dry-run",
                "action": action,
                "socket": socket,
                "connected": False,
                "disconnected": True,
                "notes": ["frame-ei-input helper not found; dry-run only"],
            }
        return {
            "ok": False,
            "error": "frame-ei-input helper not found",
            "socket": socket,
            "socket_present": Path(socket).exists(),
        }
    args = [helper, "--action", action, "--socket", socket]
    if action == "move":
        args += ["--dx", str(dx), "--dy", str(dy)]
    elif action == "move_abs":
        args += ["--x", str(x), "--y", str(y)]
    elif action == "click":
        args += ["--button", str(button)]
    elif action == "scroll":
        args += ["--scroll-x", str(scroll_x), "--scroll-y", str(scroll_y)]
    elif action == "key":
        args += ["--key", key or ""]
    elif action == "type_text":
        args += ["--text", text or ""]
    if dry_run:
        args.append("--dry-run")
    if not allow_uinput:
        args.append("--no-uinput")
    proc = run_cmd(args, timeout_s=5.0)
    payload: dict[str, Any]
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        payload = {
            "ok": proc.returncode == 0,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }
    payload["action"] = action
    payload["socket"] = socket
    payload["helper"] = helper
    payload.setdefault("disconnected", True)
    return payload
