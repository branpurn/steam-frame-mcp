from pathlib import Path
from typing import Any

import pytest

from steam_frame_mcp.battery import get_battery_status
from steam_frame_mcp.tools import get_battery_status as tools_get_battery_status

# Live Steam Frame max1720x + charger/USB layout (µV / µA / µAh).
HEADSET = "max1720x_bat_7-36"
CHARGER = "pm8550b-charger"
USB = "tcpm-source-psy-c400000.spmi:pmic@7:typec@2b00"

HEADSET_DISCHARGING = {
    "type": "Battery",
    "status": "Discharging",
    "capacity": "64",
    "voltage_now": "7888592",
    "current_now": "-1606250",
    "charge_now": "1734000",
    "charge_full": "2698000",
}
CHARGER_OFFLINE = {
    "type": "Unknown",
    "status": "Discharging",
    "online": "0",
}
USB_OFFLINE = {
    "type": "USB",
    "voltage_now": "0",
    "current_now": "0",
    "online": "0",
}

VOLTAGE_V = 7888592 / 1e6
CURRENT_A = -1606250 / 1e6
POWER_W = abs(VOLTAGE_V * CURRENT_A)
MINUTES_REMAINING = round(60.0 * 1734000 / 1606250)
MINUTES_TO_FULL = round(60.0 * (2698000 - 1734000) / 1606250)


def _write_supply(root: Path, name: str, attrs: dict[str, str]) -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    for key, value in attrs.items():
        (folder / key).write_text(f"{value}\n", encoding="utf-8")
    return folder


def _steam_frame_tree(root: Path, headset: dict[str, str] | None = None) -> Path:
    _write_supply(root, HEADSET, headset if headset is not None else HEADSET_DISCHARGING)
    _write_supply(root, CHARGER, CHARGER_OFFLINE)
    _write_supply(root, USB, USB_OFFLINE)
    return root


def _values(payload: dict[str, Any]) -> list[Any]:
    found: list[Any] = [payload]
    stack: list[Any] = [payload]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            found.extend(item.values())
            stack.extend(item.values())
        elif isinstance(item, list):
            found.extend(item)
            stack.extend(item)
    return found


def test_steam_frame_discharging_layout(tmp_path: Path) -> None:
    result = get_battery_status(root=_steam_frame_tree(tmp_path))
    assert result["ok"] is True
    assert result["percent"] == 64
    assert result["status"] == "Discharging"
    assert result["charging"] is False
    assert result["ac_online"] is False
    assert result["voltage_v"] == pytest.approx(VOLTAGE_V)
    assert result["current_a"] == pytest.approx(CURRENT_A)
    assert result["power_w"] == pytest.approx(POWER_W)
    assert result["estimated_minutes_remaining"] == MINUTES_REMAINING
    assert result["estimated_minutes_to_full"] is None

    primary = result["primary_battery"]
    assert primary["name"] == HEADSET
    assert primary["type"] == "Battery"
    assert primary["percent"] == 64
    assert primary["charge_now_uah"] == 1734000
    assert primary["charge_full_uah"] == 2698000
    assert result["device_batteries"] == []

    names = [item["name"] for item in result["chargers"]]
    assert names == sorted([CHARGER, USB])
    by_name = {item["name"]: item for item in result["chargers"]}
    assert by_name[CHARGER]["type"] == "Unknown"
    assert by_name[CHARGER]["status"] == "Discharging"
    assert by_name[CHARGER]["online"] is False
    assert by_name[USB]["type"] == "USB"
    assert by_name[USB]["online"] is False
    assert by_name[USB]["voltage_v"] == 0.0
    assert by_name[USB]["current_a"] == 0.0


def test_charging_and_ac_online(tmp_path: Path) -> None:
    headset = {
        **HEADSET_DISCHARGING,
        "status": "Charging",
        "capacity": "80",
        "current_now": "1606250",
    }
    _write_supply(tmp_path, HEADSET, headset)
    _write_supply(tmp_path, CHARGER, {**CHARGER_OFFLINE, "status": "Charging", "online": "1"})
    _write_supply(tmp_path, USB, {**USB_OFFLINE, "online": "1", "voltage_now": "5000000"})

    result = get_battery_status(root=tmp_path)
    assert result["ok"] is True
    assert result["percent"] == 80
    assert result["status"] == "Charging"
    assert result["charging"] is True
    assert result["ac_online"] is True
    assert result["current_a"] == pytest.approx(1.60625)
    assert result["estimated_minutes_remaining"] is None
    assert result["estimated_minutes_to_full"] == MINUTES_TO_FULL
    assert result["primary_battery"]["estimated_minutes_to_full"] == MINUTES_TO_FULL


def test_full_battery_no_time_estimate(tmp_path: Path) -> None:
    _steam_frame_tree(
        tmp_path,
        {
            **HEADSET_DISCHARGING,
            "status": "Full",
            "capacity": "100",
            "current_now": "0",
            "charge_now": "2698000",
        },
    )
    result = get_battery_status(root=tmp_path)
    assert result["ok"] is True
    assert result["percent"] == 100
    assert result["status"] == "Full"
    assert result["charging"] is False
    assert result["estimated_minutes_remaining"] is None
    assert result["estimated_minutes_to_full"] is None


def test_not_charging_while_plugged_in(tmp_path: Path) -> None:
    _write_supply(
        tmp_path,
        HEADSET,
        {**HEADSET_DISCHARGING, "status": "Not charging", "current_now": "0"},
    )
    _write_supply(tmp_path, CHARGER, {**CHARGER_OFFLINE, "online": "1"})
    result = get_battery_status(root=tmp_path)
    assert result["status"] == "Not charging"
    assert result["charging"] is False
    assert result["ac_online"] is True
    assert result["estimated_minutes_remaining"] is None
    assert result["estimated_minutes_to_full"] is None


def test_peripheral_device_battery(tmp_path: Path) -> None:
    _steam_frame_tree(tmp_path)
    _write_supply(
        tmp_path,
        "controller-battery",
        {
            "type": "Battery",
            "scope": "Device",
            "status": "Discharging",
            "capacity": "42",
            "voltage_now": "3700000",
            "current_now": "-50000",
        },
    )
    result = get_battery_status(root=tmp_path)
    assert result["primary_battery"]["name"] == HEADSET
    assert result["percent"] == 64
    assert len(result["device_batteries"]) == 1
    peripheral = result["device_batteries"][0]
    assert peripheral["name"] == "controller-battery"
    assert peripheral["scope"] == "Device"
    assert peripheral["percent"] == 42
    assert peripheral["type"] == "Battery"


def test_device_battery_fallback_when_no_system_battery(tmp_path: Path) -> None:
    _write_supply(
        tmp_path,
        "controller-battery",
        {
            "type": "Battery",
            "scope": "Device",
            "status": "Discharging",
            "capacity": "18",
        },
    )
    result = get_battery_status(root=tmp_path)
    assert result["ok"] is True
    assert result["primary_battery"]["name"] == "controller-battery"
    assert result["percent"] == 18
    assert result["device_batteries"] == []


def test_percent_from_charge_when_capacity_missing(tmp_path: Path) -> None:
    attrs = dict(HEADSET_DISCHARGING)
    del attrs["capacity"]
    _write_supply(tmp_path, HEADSET, attrs)
    result = get_battery_status(root=tmp_path)
    assert result["ok"] is True
    assert result["percent"] == round(100.0 * 1734000 / 2698000)


def test_percent_from_energy_when_capacity_and_charge_missing(tmp_path: Path) -> None:
    _write_supply(
        tmp_path,
        HEADSET,
        {
            "type": "Battery",
            "status": "Discharging",
            "energy_now": "15000000",
            "energy_full": "25000000",
            "power_now": "12000000",
        },
    )
    result = get_battery_status(root=tmp_path)
    assert result["percent"] == 60
    assert result["power_w"] == pytest.approx(12.0)
    assert result["estimated_minutes_remaining"] == round(60.0 * 15000000 / 12000000)
    assert result["primary_battery"]["energy_now_uwh"] == 15000000
    assert result["primary_battery"]["energy_full_uwh"] == 25000000


def test_missing_and_unreadable_sysfs_attributes(tmp_path: Path) -> None:
    folder = tmp_path / HEADSET
    folder.mkdir()
    (folder / "type").write_text("Battery\n")
    (folder / "status").write_text("Discharging\n")
    (folder / "capacity").write_text("n/a\n")
    (folder / "voltage_now").write_text("not-a-number\n")
    (folder / "charge_now").write_text("1734000\n")
    (folder / "charge_full").write_text("2698000\n")
    (folder / "unreadable_dir").mkdir()
    result = get_battery_status(root=tmp_path)
    assert result["ok"] is True
    assert result["percent"] == round(100.0 * 1734000 / 2698000)
    assert result["status"] == "Discharging"
    assert result["voltage_v"] is None
    assert result["current_a"] is None
    assert result["power_w"] is None
    assert result["estimated_minutes_remaining"] is None


def test_zero_current_skips_time_estimate(tmp_path: Path) -> None:
    _write_supply(
        tmp_path,
        HEADSET,
        {**HEADSET_DISCHARGING, "current_now": "0"},
    )
    result = get_battery_status(root=tmp_path)
    assert result["percent"] == 64
    assert result["estimated_minutes_remaining"] is None


def test_power_now_preferred_over_vi_product(tmp_path: Path) -> None:
    _write_supply(
        tmp_path,
        HEADSET,
        {**HEADSET_DISCHARGING, "power_now": "5000000"},
    )
    result = get_battery_status(root=tmp_path)
    assert result["power_w"] == pytest.approx(5.0)


def test_serial_and_identity_attrs_are_not_leaked(tmp_path: Path) -> None:
    _write_supply(
        tmp_path,
        HEADSET,
        {
            **HEADSET_DISCHARGING,
            "serial_number": "SERIAL-SHOULD-NOT-LEAK",
            "manufacturer": "Acme",
            "model_name": "MAX17201",
        },
    )
    result = get_battery_status(root=tmp_path)
    blob = str(_values(result))
    assert "SERIAL-SHOULD-NOT-LEAK" not in blob
    assert "serial_number" not in blob
    assert "Acme" not in blob
    assert "manufacturer" not in blob
    assert "MAX17201" not in blob
    assert "model_name" not in blob


def test_empty_sysfs_returns_error(tmp_path: Path) -> None:
    result = get_battery_status(root=tmp_path)
    assert result == {"ok": False, "error": "no batteries found"}


def test_missing_sysfs_root_returns_error(tmp_path: Path) -> None:
    result = get_battery_status(root=tmp_path / "missing")
    assert result == {"ok": False, "error": "no batteries found"}


def test_chargers_only_is_not_a_battery(tmp_path: Path) -> None:
    _write_supply(tmp_path, CHARGER, CHARGER_OFFLINE)
    _write_supply(tmp_path, USB, USB_OFFLINE)
    result = get_battery_status(root=tmp_path)
    assert result == {"ok": False, "error": "no batteries found"}


def test_scope_system_preferred_over_device(tmp_path: Path) -> None:
    _write_supply(
        tmp_path,
        "aaa-controller",
        {
            "type": "Battery",
            "scope": "Device",
            "status": "Discharging",
            "capacity": "10",
        },
    )
    _write_supply(
        tmp_path,
        "zzz-headset",
        {
            "type": "Battery",
            "scope": "System",
            "status": "Discharging",
            "capacity": "90",
        },
    )
    result = get_battery_status(root=tmp_path)
    assert result["primary_battery"]["name"] == "zzz-headset"
    assert result["percent"] == 90
    assert result["device_batteries"][0]["name"] == "aaa-controller"


def test_tools_wrapper_uses_battery_helper(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _steam_frame_tree(tmp_path)

    def _from_tree() -> dict[str, Any]:
        return get_battery_status(root=tmp_path)

    monkeypatch.setattr("steam_frame_mcp.tools.get_battery_status_impl", _from_tree)
    result = tools_get_battery_status()
    assert result["ok"] is True
    assert result["percent"] == 64
    assert result["primary_battery"]["name"] == HEADSET
