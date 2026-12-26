"""Steam Frame OEM performance profiles via Valve's /usr/bin/steamosctl CLI.

Steam Frame ARM64 exposes three discrete PerformanceProfile1 notches
(Performance, Balanced, Powersave) and does not expose TdpLimit1.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

STEAMOSCTL = "/usr/bin/steamosctl"
TIMEOUT_S = 3.0

PROFILE_ALIASES: dict[str, str] = {
    "performance": "Performance",
    "perf": "Performance",
    "high": "Performance",
    "balanced": "Balanced",
    "balance": "Balanced",
    "mid": "Balanced",
    "medium": "Balanced",
    "default": "Balanced",
    "powersave": "Powersave",
    "power_save": "Powersave",
    "power-save": "Powersave",
    "power saving": "Powersave",
    "power_saving": "Powersave",
    "battery": "Powersave",
    "eco": "Powersave",
    "low": "Powersave",
}


def session_env(
    environ: Mapping[str, str] | None = None,
    uid: int | None = None,
) -> dict[str, str]:
    """Copy env and fill user-session D-Bus vars so steamosctl needs no sudo."""
    env = dict(os.environ if environ is None else environ)
    user_id = os.getuid() if uid is None else uid
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{user_id}"
    env["XDG_RUNTIME_DIR"] = runtime
    if not env.get("DBUS_SESSION_BUS_ADDRESS"):
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{user_id}/bus"
    return env


def parse_current_profile(stdout: str) -> str | None:
    """Parse `steamosctl get-performance-profile` (`Performance Profile: Performance`)."""
    for line in (stdout or "").splitlines():
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue
        label, _, value = stripped.partition(":")
        if "profile" not in label.lower():
            continue
        profile = value.strip()
        if profile:
            return profile
    return None


def parse_available_profiles(stdout: str) -> list[str]:
    """Parse `steamosctl get-available-performance-profiles` dash list."""
    profiles: list[str] = []
    seen: set[str] = set()
    for line in (stdout or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("-"):
            continue
        name = stripped.lstrip("-").strip()
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        profiles.append(name)
    return profiles


def normalize_mode(mode: str) -> str:
    """Collapse whitespace and map friendly aliases to OEM profile names."""
    collapsed = " ".join(str(mode).strip().split())
    if not collapsed:
        return ""
    return PROFILE_ALIASES.get(collapsed.lower(), collapsed)


def resolve_profile(mode: str, available: Sequence[str]) -> str | None:
    """Match a requested mode against available profiles, case-insensitively."""
    candidate = normalize_mode(mode)
    if not candidate:
        return None
    wanted = candidate.lower()
    for profile in available:
        if profile.lower() == wanted:
            return profile
    return None


def _fail(error: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": error}
    payload.update(extra)
    return payload


def _run_steamosctl(args: Sequence[str], timeout_s: float = TIMEOUT_S) -> dict[str, Any]:
    binary = STEAMOSCTL
    if not Path(binary).is_file():
        return _fail("steamosctl not found")
    argv = [binary, *args]
    try:
        proc = subprocess.run(
            argv,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=session_env(),
        )
    except FileNotFoundError:
        return _fail("steamosctl not found")
    except subprocess.TimeoutExpired:
        return _fail("steamosctl timed out")
    if proc.returncode != 0:
        action = " ".join(args) or "steamosctl"
        return _fail(f"steamosctl {action} failed")
    return {"ok": True, "stdout": proc.stdout or ""}


def _current_profile() -> dict[str, Any]:
    result = _run_steamosctl(["get-performance-profile"])
    if not result.get("ok"):
        return result
    profile = parse_current_profile(str(result.get("stdout") or ""))
    if not profile:
        return _fail("could not parse performance profile")
    return {"ok": True, "profile": profile}


def _available_profiles() -> dict[str, Any]:
    result = _run_steamosctl(["get-available-performance-profiles"])
    if not result.get("ok"):
        return result
    profiles = parse_available_profiles(str(result.get("stdout") or ""))
    if not profiles:
        return _fail("could not parse available performance profiles")
    return {"ok": True, "available_profiles": profiles}


def performance_mode(mode: str | None = None) -> dict[str, Any]:
    """Get the active OEM performance profile, or set it when mode is given."""
    current = _current_profile()
    if not current.get("ok"):
        return current
    available = _available_profiles()
    if not available.get("ok"):
        return available
    profile = str(current["profile"])
    profiles: list[str] = list(available["available_profiles"])
    if mode is None:
        return {"ok": True, "profile": profile, "available_profiles": profiles}

    requested = str(mode).strip()
    if not requested:
        return _fail("invalid performance mode", available_profiles=profiles)
    canonical = resolve_profile(requested, profiles)
    if canonical is None:
        names = ", ".join(profiles)
        return _fail(
            f"unknown performance profile: {requested} (available: {names})",
            available_profiles=profiles,
        )

    updated = _run_steamosctl(["set-performance-profile", canonical])
    if not updated.get("ok"):
        return updated
    after = _current_profile()
    if not after.get("ok"):
        return after
    new_profile = str(after["profile"])
    return {
        "ok": True,
        "profile_before": profile,
        "profile": new_profile,
        "changed": new_profile != profile,
        "available_profiles": profiles,
    }
