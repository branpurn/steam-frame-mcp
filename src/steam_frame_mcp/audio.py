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
_INSPECT_ID_RE = re.compile(r"(?m)^id\s+(\d+)\b")
_DRIVER_ID_RE = re.compile(r"\bnode\.driver-id\s*=\s*\"?(\d+)\"?")
_NODE_NAME_RE = re.compile(r"\bnode\.name\s*=\s*\"([^\"]*)\"")
_ALSA_LOOPBACK_RE = re.compile(r"\balsa\.loopback\s*=\s*\"?true\"?", re.IGNORECASE)
_LOOPBACK_NAME_MARK = "alsa_loopback_device."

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


def parse_alsa_loopback_driver_id(text: str) -> str | None:
    """Return the numeric physical driver node id for a PipeWire ALSA loopback source.

    Steam Frame's default mic is often a loopback wrapper (`alsa.loopback = "true"` or
    `alsa_loopback_device.` in `node.name`) whose live capture path is the ALSA
    hardware node in `node.driver-id`. PipeWire node ids change across reboots.
    """
    blob = text or ""
    node_name_match = _NODE_NAME_RE.search(blob)
    node_name = node_name_match.group(1) if node_name_match else ""
    is_loopback = bool(_ALSA_LOOPBACK_RE.search(blob)) or _LOOPBACK_NAME_MARK in node_name
    if not is_loopback:
        return None
    driver_match = _DRIVER_ID_RE.search(blob)
    if not driver_match:
        return None
    driver_id = driver_match.group(1)
    inspect_id_match = _INSPECT_ID_RE.search(blob)
    if inspect_id_match and inspect_id_match.group(1) == driver_id:
        return None
    return driver_id


def resolve_mic_physical_node_id() -> str | None:
    """Inspect `@DEFAULT_AUDIO_SOURCE@` and return its physical ALSA capture node id.

    Falls back to None (caller uses `@DEFAULT_AUDIO_SOURCE@` alone) when inspect
    fails, the source is not a loopback, or `node.driver-id` is missing/non-numeric.
    """
    try:
        proc = run_wpctl(["inspect", WPCTL_SOURCE])
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    return parse_alsa_loopback_driver_id(text)


def mic_volume_nodes() -> tuple[str, list[str], dict[str, Any]]:
    """Return (read_target, write_targets, extra_metadata) for the mic source."""
    logical = WPCTL_SOURCE
    driver_id = resolve_mic_physical_node_id()
    if not driver_id:
        return logical, [logical], {}
    extra = {
        "physical_node_id": driver_id,
        "loopback_target": logical,
    }
    return driver_id, [driver_id, logical], extra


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

    read_target = wpctl_target
    write_targets = [wpctl_target]
    node_meta: dict[str, Any] = {}
    if kind == TARGET_MIC:
        read_target, write_targets, node_meta = mic_volume_nodes()

    try:
        volume_before, muted_before = get_volume(read_target)
    except FileNotFoundError:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            error="wpctl not found at /usr/bin/wpctl",
            extra=node_meta,
        )
    except subprocess.TimeoutExpired:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            error="wpctl timed out",
            extra=node_meta,
        )
    except (RuntimeError, ValueError, OSError) as exc:
        return _payload(
            ok=False,
            target=kind,
            wpctl_target=wpctl_target,
            error=str(exc),
            extra=node_meta,
        )

    if not mutating:
        return _payload(
            ok=True,
            target=kind,
            wpctl_target=wpctl_target,
            volume=volume_before,
            muted=muted_before,
            extra=node_meta,
        )

    extra = {
        "volume_percent_before": volume_to_percent(volume_before),
        "muted_before": muted_before,
        **node_meta,
    }
    desired = volume_to_percent(volume_before)
    if volume_percent is not None:
        desired = clamp_percent(volume_percent)
    elif delta_percent is not None:
        desired = clamp_percent(desired + delta_percent)

    applied_mute = mute_flag
    if mute_flag == "toggle" and len(write_targets) > 1:
        applied_mute = "0" if muted_before else "1"

    try:
        if volume_percent is not None or delta_percent is not None:
            for node in write_targets:
                set_volume(node, desired)
        if applied_mute is not None:
            for node in write_targets:
                set_mute(node, applied_mute)
        volume_after, muted_after = get_volume(read_target)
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
