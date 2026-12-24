"""Non-blocking OEM Steam screenshot shutter cue. Never fails the caller."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_SHUTTER_WAV = "~/.local/share/Steam/steamui/sounds/camera1.wav"
HAPTIC_DURATION_US = 2500


def shutter_wav_path() -> Path:
    env = os.environ.get("STEAM_FRAME_MCP_SHUTTER_WAV")
    raw = env if env else DEFAULT_SHUTTER_WAV
    return Path(raw).expanduser()


def shutter_player() -> str | None:
    return shutil.which("pw-play") or shutil.which("paplay")


def play_shutter_sound() -> dict[str, object]:
    """Fire Valve's camera1.wav asynchronously. Silent no-op if binary or wav is missing."""
    result: dict[str, object] = {"played": False, "player": None, "path": None}
    try:
        wav = shutter_wav_path()
        result["path"] = str(wav)
        if not wav.is_file():
            return result
        player = shutter_player()
        result["player"] = player
        if not player:
            return result
        subprocess.Popen(
            [player, str(wav)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        result["played"] = True
        return result
    except Exception:
        return result
