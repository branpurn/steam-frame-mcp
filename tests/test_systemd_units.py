from configparser import ConfigParser
from pathlib import Path

SYSTEMD_DIR = Path(__file__).resolve().parents[1] / "systemd"
DAEMON_UNIT = SYSTEMD_DIR / "frame-vr-daemon.service"
MCP_UNIT = SYSTEMD_DIR / "steam-frame-mcp.service"


def _load(path: Path) -> ConfigParser:
    parser = ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # keep systemd key case
    parser.read(path)
    return parser


def _words(unit: ConfigParser, section: str, key: str) -> list[str]:
    return unit.get(section, key, fallback="").split()


def test_unit_files_exist() -> None:
    assert DAEMON_UNIT.is_file()
    assert MCP_UNIT.is_file()


def test_daemon_unit_has_no_default_target_cycle() -> None:
    daemon = _load(DAEMON_UNIT)
    after = _words(daemon, "Unit", "After")
    before = _words(daemon, "Unit", "Before")
    wanted_by = _words(daemon, "Install", "WantedBy")
    # WantedBy=default.target makes default.target order After= the unit, so the
    # unit must not also be ordered After=default.target (boot ordering cycle).
    assert "default.target" not in wanted_by
    assert "default.target" not in after
    # After=X + WantedBy=X is consistent: the wanting unit is ordered Before=
    # the units it pulls in (verified on-device: steamvr.service Before=
    # frame-vr-daemon.service, no cycle). Only default.target is forbidden.
    assert "default.target" not in before
    assert not set(before) & set(after)


def test_daemon_unit_ordering_is_clean() -> None:
    daemon = _load(DAEMON_UNIT)
    after = _words(daemon, "Unit", "After")
    # Must never start before SteamOS has started SteamVR (with mesavars.sh):
    # an early VR_Init would auto-spawn vrserver and crash gamescope-session.
    assert "steamvr.service" in after
    assert "gamescope-session.service" in after
    assert "pipewire.service" in after
    assert "steamvr.service" in _words(daemon, "Unit", "Requisite")
    assert "steamvr.service" in _words(daemon, "Unit", "PartOf")
    assert "steamvr.service" in _words(daemon, "Install", "WantedBy")
    pre = daemon.get("Service", "ExecStartPre", fallback="")
    assert "systemctl --user is-active --quiet steamvr.service" in pre
    assert "pgrep -x vrserver" in pre
    assert "exit 1" in pre
    assert "pipewire.service" in _words(daemon, "Unit", "Wants")
    assert daemon.get("Service", "Restart") == "on-failure"
    assert daemon.get("Service", "RestartSec") == "3"


def test_mcp_unit_ordering_is_clean() -> None:
    mcp = _load(MCP_UNIT)
    after = _words(mcp, "Unit", "After")
    assert "network.target" in after
    assert "frame-vr-daemon.service" in after
    assert "frame-vr-daemon.service" in _words(mcp, "Unit", "Wants")
    assert "default.target" not in after
    assert mcp.get("Service", "Restart") == "on-failure"
    assert mcp.get("Service", "RestartSec") == "3"
    mcp_wanted = _words(mcp, "Install", "WantedBy")
    assert "steamvr.service" in mcp_wanted
    assert "default.target" not in mcp_wanted
