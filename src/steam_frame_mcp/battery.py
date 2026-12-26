"""Read Linux /sys/class/power_supply without subprocess, polling, or C++."""

from __future__ import annotations

from pathlib import Path
from typing import Any

DEFAULT_ROOT = Path("/sys/class/power_supply")
_MICRO = 1_000_000.0

_TEXT_ATTRS = ("type", "status", "scope")
_INT_ATTRS = (
    "capacity",
    "online",
    "voltage_now",
    "current_now",
    "power_now",
    "charge_now",
    "charge_full",
    "energy_now",
    "energy_full",
)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _read_int(path: Path) -> int | None:
    raw = _read_text(path)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _micro_to_si(value: int | None) -> float | None:
    if value is None:
        return None
    return value / _MICRO


def _clamp_percent(value: float) -> int:
    return max(0, min(100, int(round(value))))


def _derive_percent(
    capacity: int | None,
    now: int | None,
    full: int | None,
) -> int | None:
    if capacity is not None:
        return _clamp_percent(capacity)
    if now is not None and full is not None and full > 0:
        return _clamp_percent(100.0 * now / full)
    return None


def _rate_uw(
    power_now: int | None,
    voltage_now: int | None,
    current_now: int | None,
) -> int:
    """Discharge/charge rate in µW (always non-negative)."""
    if power_now:
        return abs(power_now)
    if voltage_now and current_now:
        return abs(voltage_now * current_now) // int(_MICRO)
    return 0


def _minutes(numerator: int, rate: int) -> int | None:
    if numerator <= 0 or rate <= 0:
        return None
    return int(round(60.0 * numerator / rate))


def _estimate_minutes(
    status: str,
    charge_now: int | None,
    charge_full: int | None,
    energy_now: int | None,
    energy_full: int | None,
    current_now: int | None,
    power_now: int | None,
    voltage_now: int | None,
) -> tuple[int | None, int | None]:
    """Return (minutes_remaining, minutes_to_full)."""
    remaining: int | None = None
    to_full: int | None = None
    kind = status.lower()
    current_abs = abs(current_now) if current_now else 0
    power_abs = _rate_uw(power_now, voltage_now, current_now)

    if kind == "discharging":
        if charge_now is not None and current_abs:
            remaining = _minutes(charge_now, current_abs)
        elif energy_now is not None and power_abs:
            remaining = _minutes(energy_now, power_abs)
    elif kind == "charging":
        if (
            charge_full is not None
            and charge_now is not None
            and charge_full > charge_now
            and current_abs
        ):
            to_full = _minutes(charge_full - charge_now, current_abs)
        elif (
            energy_full is not None
            and energy_now is not None
            and energy_full > energy_now
            and power_abs
        ):
            to_full = _minutes(energy_full - energy_now, power_abs)
    return remaining, to_full


def _parse_supply(path: Path) -> dict[str, Any] | None:
    if not path.is_dir():
        return None
    text: dict[str, str] = {}
    nums: dict[str, int] = {}
    for attr in _TEXT_ATTRS:
        value = _read_text(path / attr)
        if value is not None:
            text[attr] = value
    for attr in _INT_ATTRS:
        value = _read_int(path / attr)
        if value is not None:
            nums[attr] = value

    supply_type = text.get("type", "")
    status = text.get("status", "")
    scope = text.get("scope")
    voltage_v = _micro_to_si(nums.get("voltage_now"))
    current_a = _micro_to_si(nums.get("current_now"))
    power_w = _micro_to_si(nums.get("power_now"))
    if power_w is None and voltage_v is not None and current_a is not None:
        power_w = abs(voltage_v * current_a)
    elif power_w is not None:
        power_w = abs(power_w)

    charge_now = nums.get("charge_now")
    charge_full = nums.get("charge_full")
    energy_now = nums.get("energy_now")
    energy_full = nums.get("energy_full")
    percent = _derive_percent(nums.get("capacity"), charge_now, charge_full)
    if percent is None:
        percent = _derive_percent(None, energy_now, energy_full)

    remaining, to_full = _estimate_minutes(
        status,
        charge_now,
        charge_full,
        energy_now,
        energy_full,
        nums.get("current_now"),
        nums.get("power_now"),
        nums.get("voltage_now"),
    )

    parsed: dict[str, Any] = {
        "name": path.name,
        "type": supply_type or None,
        "scope": scope,
        "status": status or None,
        "percent": percent,
        "voltage_v": voltage_v,
        "current_a": current_a,
        "power_w": power_w,
        "estimated_minutes_remaining": remaining,
        "estimated_minutes_to_full": to_full,
    }
    if "online" in nums:
        parsed["online"] = bool(nums["online"])
    if charge_now is not None:
        parsed["charge_now_uah"] = charge_now
    if charge_full is not None:
        parsed["charge_full_uah"] = charge_full
    if energy_now is not None:
        parsed["energy_now_uwh"] = energy_now
    if energy_full is not None:
        parsed["energy_full_uwh"] = energy_full
    return parsed


def _is_battery(supply: dict[str, Any]) -> bool:
    return str(supply.get("type") or "").lower() == "battery"


def _is_device_battery(supply: dict[str, Any]) -> bool:
    return _is_battery(supply) and str(supply.get("scope") or "").lower() == "device"


def _public_battery(supply: dict[str, Any]) -> dict[str, Any]:
    return dict(supply)


def _public_charger(supply: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": supply["name"],
        "type": supply.get("type"),
        "status": supply.get("status"),
        "online": bool(supply.get("online", False)),
        "voltage_v": supply.get("voltage_v"),
        "current_a": supply.get("current_a"),
    }
    if supply.get("power_w") is not None:
        out["power_w"] = supply["power_w"]
    return out


def get_battery_status(root: Path = DEFAULT_ROOT) -> dict[str, Any]:
    """Return structured headset / peripheral battery status from sysfs."""
    root = Path(root)
    supplies: list[dict[str, Any]] = []
    try:
        entries = sorted(root.iterdir(), key=lambda item: item.name)
    except OSError:
        return {"ok": False, "error": "no batteries found"}

    for entry in entries:
        parsed = _parse_supply(entry)
        if parsed is not None:
            supplies.append(parsed)

    batteries = [item for item in supplies if _is_battery(item)]
    if not batteries:
        return {"ok": False, "error": "no batteries found"}

    system = [item for item in batteries if not _is_device_battery(item)]
    primary = system[0] if system else batteries[0]
    device_batteries = [
        _public_battery(item) for item in batteries if _is_device_battery(item) and item is not primary
    ]
    chargers = [_public_charger(item) for item in supplies if not _is_battery(item)]
    ac_online = any(item.get("online") is True for item in chargers)
    status = str(primary.get("status") or "")

    return {
        "ok": True,
        "percent": primary.get("percent"),
        "status": status or None,
        "charging": status.lower() == "charging",
        "ac_online": ac_online,
        "voltage_v": primary.get("voltage_v"),
        "current_a": primary.get("current_a"),
        "power_w": primary.get("power_w"),
        "estimated_minutes_remaining": primary.get("estimated_minutes_remaining"),
        "estimated_minutes_to_full": primary.get("estimated_minutes_to_full"),
        "primary_battery": _public_battery(primary),
        "device_batteries": device_batteries,
        "chargers": chargers,
    }
