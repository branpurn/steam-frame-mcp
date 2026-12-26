"""Session freeze flags for floating windows. Models and callouts live on the daemon."""

from __future__ import annotations

from typing import Any

KIND_WINDOW = "window"
KIND_MODEL = "model"
KIND_CALLOUT = "callout"
KIND_SNAPSHOT = "snapshot"
KIND_ALL = "all"
KINDS = (KIND_WINDOW, KIND_MODEL, KIND_CALLOUT, KIND_SNAPSHOT, KIND_ALL)

_KIND_ALIASES = {
    "window": KIND_WINDOW,
    "windows": KIND_WINDOW,
    "overlay": KIND_WINDOW,
    "overlays": KIND_WINDOW,
    "model": KIND_MODEL,
    "models": KIND_MODEL,
    "callout": KIND_CALLOUT,
    "callouts": KIND_CALLOUT,
    "drawing": KIND_CALLOUT,
    "drawings": KIND_CALLOUT,
    "object": KIND_CALLOUT,
    "objects": KIND_CALLOUT,
    "marker": KIND_CALLOUT,
    "markers": KIND_CALLOUT,
    "annotation": KIND_CALLOUT,
    "annotations": KIND_CALLOUT,
    "snapshot": KIND_SNAPSHOT,
    "snapshots": KIND_SNAPSHOT,
    "all": KIND_ALL,
    "*": KIND_ALL,
}

# overlay_key -> {overlay_key, window_id, frozen}
_FROZEN_WINDOWS: dict[str, dict[str, Any]] = {}


def reset_window_freezes() -> None:
    _FROZEN_WINDOWS.clear()


def frozen_windows() -> dict[str, dict[str, Any]]:
    return dict(_FROZEN_WINDOWS)


def is_window_frozen(overlay_key: str | None, window_id: int | None = None) -> bool:
    if overlay_key and overlay_key in _FROZEN_WINDOWS:
        return True
    if window_id is None:
        return False
    for item in _FROZEN_WINDOWS.values():
        if item.get("window_id") == window_id:
            return True
    return False


def mark_window_frozen(
    overlay_key: str,
    *,
    window_id: int | None = None,
    frozen: bool = True,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key = str(overlay_key or "").strip()
    if not key:
        return {"ok": False, "error": "overlay_key is required", "kind": KIND_WINDOW}
    if frozen:
        record: dict[str, Any] = {"overlay_key": key, "frozen": True}
        if window_id is not None:
            record["window_id"] = int(window_id)
        elif key in _FROZEN_WINDOWS and _FROZEN_WINDOWS[key].get("window_id") is not None:
            record["window_id"] = _FROZEN_WINDOWS[key]["window_id"]
        if extra:
            record.update(extra)
        _FROZEN_WINDOWS[key] = record
        return {
            "ok": True,
            "kind": KIND_WINDOW,
            "id": key,
            "overlay_key": key,
            "window_id": record.get("window_id"),
            "frozen": True,
            "sParentDevice": record.get("sParentDevice", ""),
        }
    existed = _FROZEN_WINDOWS.pop(key, None)
    return {
        "ok": True,
        "kind": KIND_WINDOW,
        "id": key,
        "overlay_key": key,
        "window_id": (existed or {}).get("window_id", window_id),
        "frozen": False,
    }


def normalize_kind(kind: str | None) -> str | None:
    if kind is None:
        return None
    value = str(kind).strip().lower()
    if not value:
        return None
    if value not in _KIND_ALIASES:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    return _KIND_ALIASES[value]


def is_all_target(ident: str | None, kind: str | None) -> bool:
    if kind == KIND_ALL:
        return True
    text = str(ident or "").strip().lower()
    return text in {"all", "*", "clear"}


def ident_text(ident: Any) -> str:
    if ident is None:
        return ""
    return str(ident).strip()
