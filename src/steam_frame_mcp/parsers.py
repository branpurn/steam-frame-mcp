"""Parsers for vrcmd, xprop, gamescopectl, and chaperone_info.vrchap."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

_VRCMD_KEY = re.compile(r"^'([^']+)'\s+(.*)$")
_VRCMD_SIZE = re.compile(r"size=(\d+)x(\d+)")
_VRCMD_FLAGS = re.compile(r"flags=0x([0-9a-fA-F]+)")
_VRCMD_VISIBLE = re.compile(r"\b(visible|not_visible)\b")
_VRCMD_WIDTH = re.compile(r"\bwidth=([0-9]*\.?[0-9]+)")
_XPROP_LINE = re.compile(
    r"^([A-Za-z0-9_]+)\(([^)]*)\)\s*=\s*(.*)$"
)
_XPROP_NOT_FOUND = re.compile(r"^([A-Za-z0-9_]+):\s+not found\.?$")
_CARDINAL = re.compile(r"-?\d+")
_WINDOW_ID = re.compile(r"0x[0-9a-fA-F]+|\d+")


@dataclass
class OverlayInfo:
    key: str
    visible: bool = False
    width_px: int = 0
    height_px: int = 0
    flags: int = 0
    width_m: float | None = None
    in_dashboard: bool = False
    raw: str = ""


@dataclass
class GamescopeWindow:
    window_id: int
    app_id: int | None = None
    pid: int | None = None
    title: str | None = None
    wm_class: str | None = None
    window_type: str | None = None
    overlay_key: str | None = None


@dataclass
class FocusInfo:
    strategy: str | None = None
    focused_window: int | None = None
    raw: str = ""
    extras: dict[str, str] = field(default_factory=dict)


@dataclass
class ChaperoneFile:
    play_width: float
    play_depth: float
    min_x: float
    max_x: float
    min_z: float
    max_z: float
    collision_quads: list[list[list[float]]]
    universe_id: str | None = None


def parse_vrcmd_overlays(text: str) -> list[OverlayInfo]:
    overlays: list[OverlayInfo] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        match = _VRCMD_KEY.match(line)
        if not match:
            continue
        key, rest = match.group(1), match.group(2)
        info = OverlayInfo(key=key, raw=line)
        size = _VRCMD_SIZE.search(rest)
        if size:
            info.width_px = int(size.group(1))
            info.height_px = int(size.group(2))
        flags = _VRCMD_FLAGS.search(rest)
        if flags:
            info.flags = int(flags.group(1), 16)
            info.in_dashboard = bool(info.flags & 0x8000)
        vis = _VRCMD_VISIBLE.search(rest)
        if vis:
            info.visible = vis.group(1) == "visible"
        width = _VRCMD_WIDTH.search(rest)
        if width:
            info.width_m = float(width.group(1))
        overlays.append(info)
    return overlays


def parse_xprop(text: str) -> dict[str, Any]:
    """Parse `xprop` output into a dict of property names to values."""
    props: dict[str, Any] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        missing = _XPROP_NOT_FOUND.match(line)
        if missing:
            props[missing.group(1)] = None
            continue
        match = _XPROP_LINE.match(line)
        if not match:
            continue
        name, kind, value = match.group(1), match.group(2), match.group(3).strip()
        if kind == "CARDINAL" or kind.startswith("CARDINAL"):
            nums = [int(n) for n in _CARDINAL.findall(value)]
            props[name] = nums[0] if len(nums) == 1 else nums
        elif "STRING" in kind or kind in {"UTF8_STRING", "WM_NAME"}:
            props[name] = value.strip().strip('"')
        elif kind == "ATOM":
            props[name] = value.strip()
        elif kind == "WINDOW":
            ids = _WINDOW_ID.findall(value)
            parsed = [int(tok, 0) for tok in ids]
            props[name] = parsed[0] if len(parsed) == 1 else parsed
        else:
            props[name] = value
    return props


def parse_focusable_windows(prop_value: Any) -> list[GamescopeWindow]:
    """Parse GAMESCOPE_FOCUSABLE_WINDOWS as ids or (window, app id, pid) triples."""
    if prop_value is None:
        return []
    if isinstance(prop_value, int):
        values = [prop_value]
    elif isinstance(prop_value, list):
        values = [int(v) for v in prop_value]
    else:
        values = [int(n) for n in _CARDINAL.findall(str(prop_value))]
    windows: list[GamescopeWindow] = []
    if len(values) >= 3 and len(values) % 3 == 0:
        for i in range(0, len(values), 3):
            windows.append(
                GamescopeWindow(
                    window_id=values[i], app_id=values[i + 1], pid=values[i + 2]
                )
            )
        return windows
    for window_id in values:
        windows.append(GamescopeWindow(window_id=window_id))
    return windows


_WINDOW_OVERLAY_PREFIX = "gamescope.gamescope-0.window."


def overlay_key_for_window(window_id: int) -> str:
    return f"{_WINDOW_OVERLAY_PREFIX}{window_id}"


def is_gamescope_window_overlay_key(key: str) -> bool:
    """True only for newly spawned window overlays, never cursor or desktop chrome keys."""
    if not key.startswith(_WINDOW_OVERLAY_PREFIX):
        return False
    suffix = key[len(_WINDOW_OVERLAY_PREFIX) :]
    return suffix.isdigit()


def match_windows_to_overlays(
    windows: list[GamescopeWindow], overlay_keys: list[str]
) -> list[GamescopeWindow]:
    keys = set(overlay_keys)
    matched: list[GamescopeWindow] = []
    for window in windows:
        key = overlay_key_for_window(window.window_id)
        window.overlay_key = key if key in keys or not keys else key
        if not keys or key in keys:
            window.overlay_key = key
        matched.append(window)
    return matched


def parse_gamescopectl_focus_info(text: str) -> FocusInfo:
    info = FocusInfo(raw=text)
    for raw_line in text.splitlines():
        line = raw_line.strip()
        lower = line.lower()
        if "virtual connector strategy" in lower or "connector strategy" in lower:
            parts = line.split(":", 1)
            info.strategy = parts[-1].strip() if len(parts) == 2 else line
            info.extras["strategy_line"] = line
        if "perappid" in lower.replace(" ", "").replace("_", ""):
            info.strategy = info.strategy or "PerAppId"
        focused = re.search(
            r"focus(?:ed)?(?: window)?\s*[:=]\s*(0x[0-9a-fA-F]+|\d+)", line, re.I
        )
        if focused:
            info.focused_window = int(focused.group(1), 0)
        if "GAMESCOPE_FOCUSED_WINDOW" in line:
            nums = _CARDINAL.findall(line)
            if nums:
                info.focused_window = int(nums[-1])
    return info


def parse_vrchap(text: str) -> ChaperoneFile:
    data = json.loads(text)
    universes = data.get("universes") or []
    if not universes:
        raise ValueError("vrchap missing universes")
    uni = universes[0]
    play = uni.get("play_area") or [2.0, 2.0]
    width = float(play[0])
    depth = float(play[1]) if len(play) > 1 else width
    quads = uni.get("collision_bounds") or []
    xs: list[float] = []
    zs: list[float] = []
    cleaned: list[list[list[float]]] = []
    for quad in quads:
        cleaned_quad: list[list[float]] = []
        for vertex in quad:
            if len(vertex) < 3:
                continue
            x, y, z = float(vertex[0]), float(vertex[1]), float(vertex[2])
            cleaned_quad.append([x, y, z])
            xs.append(x)
            zs.append(z)
        if cleaned_quad:
            cleaned.append(cleaned_quad)
    if xs and zs:
        min_x, max_x = min(xs), max(xs)
        min_z, max_z = min(zs), max(zs)
    else:
        min_x, max_x = -width * 0.5, width * 0.5
        min_z, max_z = -depth * 0.5, depth * 0.5
    return ChaperoneFile(
        play_width=width,
        play_depth=depth,
        min_x=min_x,
        max_x=max_x,
        min_z=min_z,
        max_z=max_z,
        collision_quads=cleaned,
        universe_id=str(uni.get("universeID")) if uni.get("universeID") is not None else None,
    )


def chaperone_is_standby_stub(width: float, depth: float) -> bool:
    return 0.0 < width <= 1.05 and 0.0 < depth <= 1.05
