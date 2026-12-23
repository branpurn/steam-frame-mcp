"""Host command helpers. Process shutdown uses explicit PIDs only."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path


def which(name: str) -> str | None:
    return shutil.which(name)


def run_cmd(
    args: Sequence[str],
    timeout_s: float = 5.0,
    env: Mapping[str, str] | None = None,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(
        list(args),
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=merged,
        input=None if input_bytes is None else input_bytes.decode("utf-8", "replace"),
    )


def xdg_runtime_dir() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime)
    return Path("/tmp")


def ei_socket_path() -> Path:
    override = os.environ.get("GAMESCOPE_EI_SOCKET")
    if override:
        return Path(override)
    return xdg_runtime_dir() / "gamescope-0-ei"


def display_is_zero() -> bool:
    display = os.environ.get("DISPLAY", ":0")
    return display in {":0", ":0.0"}


def steamvr_root() -> Path:
    return Path(os.environ.get("STEAMVR_ROOT", "/opt/steamvr"))


def vrcmd_path() -> str | None:
    env = os.environ.get("STEAMVR_VRCMD")
    if env and Path(env).exists():
        return env
    for candidate in (
        steamvr_root() / "bin" / "linuxarm64" / "vrcmd",
        steamvr_root() / "bin" / "linux64" / "vrcmd",
    ):
        if candidate.exists():
            return str(candidate)
    return which("vrcmd")


def vrcmd_lib_env() -> dict[str, str]:
    """LD_LIBRARY_PATH needed to exec host vrcmd against SteamVR's ARM64 runtime."""
    extra = str(steamvr_root() / "bin" / "linuxarm64")
    env_path = os.environ.get("LD_LIBRARY_PATH", "")
    return {"LD_LIBRARY_PATH": extra if not env_path else extra + ":" + env_path}
