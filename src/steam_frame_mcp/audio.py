"""WirePlumber/PipeWire volume helpers wrapping /usr/bin/wpctl. No polling."""

from __future__ import annotations

import os
import re
import subprocess
from typing import Any, Literal

from steam_frame_mcp.runtime import run_cmd, which

WPCTL_BIN = "/usr/bin/wpctl"
WPCTL_TIMEOUT_S = 3.0
WPCTL_SINK = "@DEFAULT_AUDIO_SINK@"
WPCTL_SOURCE = "@DEFAULT_AUDIO_SOURCE@"
TARGET_OUTPUT = "output"
TARGET_MIC = "mic"
_VOLUME_RE = re.compile(r"Volume:\s*([0-9]*\.?[0-9]+)\s*(\[MUTED\])?", re.IGNORECASE)

MuteArg = bool | Literal["toggle"]
AudioTarget = Literal["output", "mic"]


def wpctl_target_for(target: str) -> str:
    if target == TARGET_MIC:
        return WPCTL_SOURCE
    return WPCTL_SINK


def wpctl_env() -> dict[str, str]:
    """Session defaults PipeWire/wpctl need; inherit repo/runtime values when set."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    dbus = os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path={runtime}/bus"
    return {
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": dbus,
    }


def resolve_wpctl() -> str | None:
    if os.path.isfile(WPCTL_BIN) and os.access(WPCTL_BIN, os.X_OK):
        return WPCTL_BIN
    found = which("wpctl")
    return found or None


def parse_wpctl_volume(text: str) -> tuple[float, bool] | None:
    match = _VOLUME_RE.search(text or "")
    if not match:
        return None
    volume = round(float(match.group(1)), 2)
    muted = bool(match.group(2))
    return volume, muted


def volume_to_percent(volume: float) -> int:
    return min(100, max(0, int(round(float(volume) * 100.0))))


def percent_to_volume(percent: int) -> str:
    return f"{int(percent) / 100.0:.2f}"


def clamp_percent(value: int) -> int:
    return min(100, max(0, int(value)))


def _coerce_int(value: object, name: str) -> tuple[int | None, str | None]:
    if value is None:
        return None, None
    if isinstance(value, bool) or not isinstance(value, int):
        return None, f"{name} must be an integer"
    return int(value), None


def _normalize_mute(mute: object) -> tuple[str | None, str | None]:
    if mute is None:
        return None, None
    if mute is True:
        return "1", None
    if mute is False:
        return "0", None
    if mute == "toggle":
        return "toggle", None
    return None, 'mute must be true, false, or "toggle"'


def _payload(
    *,
    ok: bool,
    target: str,
    wpctl_target: str,
    volume: float | None = None,
    muted: bool | None = None,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": ok, "target": target, "wpctl_target": wpctl_target}
    if volume is not None:
        out["volume"] = volume
        out["volume_percent"] = volume_to_percent(volume)
    if muted is not None:
        out["muted"] = muted
    if extra:
        out.update(extra)
    if error:
        out["error"] = error
    return out


def run_wpctl(args: list[str]) -> subprocess.CompletedProcess[str]:
    binary = resolve_wpctl()
    if not binary:
        raise FileNotFoundError("wpctl not found at /usr/bin/wpctl")
    return run_cmd([binary, *args], timeout_s=WPCTL_TIMEOUT_S, env=wpctl_env())


def get_volume(wpctl_target: str) -> tuple[float, bool]:
    proc = run_wpctl(["get-volume", wpctl_target])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "wpctl get-volume failed").strip()
        raise RuntimeError(detail or "wpctl get-volume failed")
    parsed = parse_wpctl_volume((proc.stdout or "") + "\n" + (proc.stderr or ""))
    if parsed is None:
        raise ValueError("could not parse wpctl get-volume output")
    return parsed


def set_volume(wpctl_target: str, percent: int) -> None:
    proc = run_wpctl(["set-volume", "-l", "1.0", wpctl_target, percent_to_volume(percent)])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "wpctl set-volume failed").strip()
        raise RuntimeError(detail or "wpctl set-volume failed")


def set_mute(wpctl_target: str, mute_flag: str) -> None:
    proc = run_wpctl(["set-mute", wpctl_target, mute_flag])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "wpctl set-mute failed").strip()
        raise RuntimeError(detail or "wpctl set-mute failed")


def control_volume(
    target: AudioTarget,
    volume_percent: int | None = None,
    delta_percent: int | None = None,
    mute: MuteArg | None = None,
) -> dict[str, Any]:
    """Read or set volume/mute for the default sink (output) or source (mic)."""
    kind = TARGET_MIC if target == TARGET_MIC else TARGET_OUTPUT
    wpctl_target = wpctl_target_for(kind)

    if volume_percent is not None and delta_percent is not None:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            error="pass only one of volume_percent or delta_percent",
        )

    volume_percent, volume_err = _coerce_int(volume_percent, "volume_percent")
    if volume_err:
        return _payload(ok=False, target=kind, wpctl_target=wpctl_target, error=volume_err)
    delta_percent, delta_err = _coerce_int(delta_percent, "delta_percent")
    if delta_err:
        return _payload(ok=False, target=kind, wpctl_target=wpctl_target, error=delta_err)

    mute_flag, mute_err = _normalize_mute(mute)
    if mute_err:
        return _payload(ok=False, target=kind, wpctl_target=wpctl_target, error=mute_err)

    mutating = volume_percent is not None or delta_percent is not None or mute_flag is not None
    if not resolve_wpctl():
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            error="wpctl not found at /usr/bin/wpctl",
        )

    try:
        volume_before, muted_before = get_volume(wpctl_target)
    except FileNotFoundError:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            error="wpctl not found at /usr/bin/wpctl",
        )
    except subprocess.TimeoutExpired:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            error="wpctl timed out",
        )
    except (RuntimeError, ValueError, OSError) as exc:
        return _payload(ok=False, target=kind, wpctl_target=wpctl_target, error=str(exc))

    if not mutating:
        return _payload(
            ok=True,
            target=kind,
            wpctl_target=wpctl_target,
            volume=volume_before,
            muted=muted_before,
        )

    extra = {
        "volume_percent_before": volume_to_percent(volume_before),
        "muted_before": muted_before,
    }
    desired = volume_to_percent(volume_before)
    if volume_percent is not None:
        desired = clamp_percent(volume_percent)
    elif delta_percent is not None:
        desired = clamp_percent(desired + delta_percent)

    try:
        if volume_percent is not None or delta_percent is not None:
            set_volume(wpctl_target, desired)
        if mute_flag is not None:
            set_mute(wpctl_target, mute_flag)
        volume_after, muted_after = get_volume(wpctl_target)
    except FileNotFoundError:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            volume=volume_before,
            muted=muted_before,
            error="wpctl not found at /usr/bin/wpctl",
            extra=extra,
        )
    except subprocess.TimeoutExpired:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            volume=volume_before,
            muted=muted_before,
            error="wpctl timed out",
            extra=extra,
        )
    except (RuntimeError, ValueError, OSError) as exc:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            volume=volume_before,
            muted=muted_before,
            error=str(exc),
            extra=extra,
        )

    return _payload(
        ok=True,
        target=kind,
        wpctl_target=wpctl_target,
        volume=volume_after,
        muted=muted_after,
        extra=extra,
    )
