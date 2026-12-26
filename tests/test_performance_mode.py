"""Unit tests for the steamosctl-backed performance_mode tool."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from steam_frame_mcp import power, tools
from steam_frame_mcp.daemon_client import DaemonClient
from tests.mock_daemon import MockDaemon

GET_PROFILE = "get-performance-profile"
GET_AVAILABLE = "get-available-performance-profiles"
SET_PROFILE = "set-performance-profile"

AVAILABLE_STDOUT = """Profiles:

- Balanced
- Performance
- Powersave
"""

CURRENT_STDOUT = {
    "Performance": "Performance Profile: Performance\n",
    "Balanced": "Performance Profile: Balanced\n",
    "Powersave": "Performance Profile: Powersave\n",
}


def _completed(args: list[str], stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args, returncode, stdout, "")


@pytest.fixture
def steamosctl_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    path = tmp_path / "steamosctl"
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    monkeypatch.setattr(power, "STEAMOSCTL", str(path))
    return str(path)


class FakeSteamOSCtl:
    def __init__(self, current: str = "Performance") -> None:
        self.current = current
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str] | None] = []
        self.timeouts: list[float | None] = []
        self.fail_action: str | None = None
        self.raise_timeout = False
        self.raise_missing = False
        self.extra_profiles: list[str] = []

    def __call__(
        self,
        args: list[str],
        check: bool = False,
        capture_output: bool = True,
        text: bool = True,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
        **_kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        argv = list(args)
        self.calls.append(argv)
        self.envs.append(env)
        self.timeouts.append(timeout)
        if self.raise_missing:
            raise FileNotFoundError(argv[0])
        if self.raise_timeout:
            raise subprocess.TimeoutExpired(cmd=argv, timeout=timeout or power.TIMEOUT_S)
        action = argv[1] if len(argv) > 1 else ""
        if self.fail_action == action:
            return _completed(argv, stdout="denied", returncode=1)
        if action == GET_PROFILE:
            stdout = CURRENT_STDOUT.get(
                self.current, f"Performance Profile: {self.current}\n"
            )
            return _completed(argv, stdout)
        if action == GET_AVAILABLE:
            names = ["Balanced", "Performance", "Powersave", *self.extra_profiles]
            body = "Profiles:\n\n" + "".join(f"- {name}\n" for name in names)
            return _completed(argv, body)
        if action == SET_PROFILE:
            self.current = argv[2]
            return _completed(argv, "")
        return _completed(argv, "", returncode=1)


@pytest.fixture
def fake_ctl(monkeypatch: pytest.MonkeyPatch, steamosctl_bin: str) -> FakeSteamOSCtl:
    fake = FakeSteamOSCtl()
    monkeypatch.setattr(power.subprocess, "run", fake)
    return fake


def test_parse_current_and_available_profiles() -> None:
    assert power.parse_current_profile("Performance Profile: Performance") == "Performance"
    assert power.parse_current_profile("  performance profile:  Balanced  ") == "Balanced"
    assert power.parse_current_profile("no colon here") is None
    assert power.parse_available_profiles(AVAILABLE_STDOUT) == [
        "Balanced",
        "Performance",
        "Powersave",
    ]
    assert power.parse_available_profiles("- Turbo\n- turbo\n") == ["Turbo"]


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("performance", "Performance"),
        ("PERF", "Performance"),
        ("high", "Performance"),
        ("balanced", "Balanced"),
        ("balance", "Balanced"),
        ("mid", "Balanced"),
        ("medium", "Balanced"),
        ("default", "Balanced"),
        ("powersave", "Powersave"),
        ("power_save", "Powersave"),
        ("power-save", "Powersave"),
        ("power saving", "Powersave"),
        ("power_saving", "Powersave"),
        ("battery", "Powersave"),
        ("eco", "Powersave"),
        ("low", "Powersave"),
        ("  Power   Saving  ", "Powersave"),
    ],
)
def test_normalize_mode_aliases(raw: str, canonical: str) -> None:
    assert power.normalize_mode(raw) == canonical


def test_read_only_get(fake_ctl: FakeSteamOSCtl) -> None:
    result = power.performance_mode()
    assert result == {
        "ok": True,
        "profile": "Performance",
        "available_profiles": ["Balanced", "Performance", "Powersave"],
    }
    actions = [call[1] for call in fake_ctl.calls]
    assert actions == [GET_PROFILE, GET_AVAILABLE]
    assert SET_PROFILE not in actions
    assert fake_ctl.timeouts == [3.0, 3.0]


@pytest.mark.parametrize(
    ("mode", "target"),
    [
        ("Performance", "Performance"),
        ("Balanced", "Balanced"),
        ("Powersave", "Powersave"),
        ("perf", "Performance"),
        ("mid", "Balanced"),
        ("battery", "Powersave"),
        ("ECO", "Powersave"),
        ("HIGH", "Performance"),
        ("default", "Balanced"),
        ("power-save", "Powersave"),
        ("power saving", "Powersave"),
    ],
)
def test_set_canonical_and_aliases(fake_ctl: FakeSteamOSCtl, mode: str, target: str) -> None:
    fake_ctl.current = "Performance" if target != "Performance" else "Balanced"
    result = power.performance_mode(mode)
    assert result["ok"] is True
    assert result["profile"] == target
    assert result["profile_before"] == ("Balanced" if target == "Performance" else "Performance")
    assert result["changed"] is True
    assert result["available_profiles"] == ["Balanced", "Performance", "Powersave"]
    set_calls = [call for call in fake_ctl.calls if len(call) > 1 and call[1] == SET_PROFILE]
    assert set_calls[-1][2] == target


def test_set_same_profile_reports_unchanged(fake_ctl: FakeSteamOSCtl) -> None:
    fake_ctl.current = "Balanced"
    result = power.performance_mode("balanced")
    assert result["ok"] is True
    assert result["profile_before"] == "Balanced"
    assert result["profile"] == "Balanced"
    assert result["changed"] is False
    assert any(call[1] == SET_PROFILE for call in fake_ctl.calls)


def test_unknown_profile_rejected(fake_ctl: FakeSteamOSCtl) -> None:
    result = power.performance_mode("turbo")
    assert result["ok"] is False
    assert "unknown" in result["error"]
    assert "turbo" in result["error"]
    assert result["available_profiles"] == ["Balanced", "Performance", "Powersave"]
    assert not any(call[1] == SET_PROFILE for call in fake_ctl.calls)


def test_extra_device_profile_matched_case_insensitively(fake_ctl: FakeSteamOSCtl) -> None:
    fake_ctl.extra_profiles = ["Turbo"]
    result = power.performance_mode("turbo")
    assert result["ok"] is True
    assert result["profile"] == "Turbo"
    set_calls = [call for call in fake_ctl.calls if call[1] == SET_PROFILE]
    assert set_calls[-1][2] == "Turbo"


def test_blank_mode_rejected(fake_ctl: FakeSteamOSCtl) -> None:
    result = power.performance_mode("   ")
    assert result["ok"] is False
    assert "invalid" in result["error"]
    assert not any(call[1] == SET_PROFILE for call in fake_ctl.calls)


def test_missing_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "no-such-steamosctl"
    monkeypatch.setattr(power, "STEAMOSCTL", str(missing))
    called = []

    def boom(*_args: Any, **_kwargs: Any) -> None:
        called.append(True)
        raise AssertionError("subprocess.run should not run when binary is missing")

    monkeypatch.setattr(power.subprocess, "run", boom)
    result = power.performance_mode()
    assert result == {"ok": False, "error": "steamosctl not found"}
    assert called == []


def test_file_not_found_from_subprocess(fake_ctl: FakeSteamOSCtl) -> None:
    fake_ctl.raise_missing = True
    result = power.performance_mode()
    assert result == {"ok": False, "error": "steamosctl not found"}


def test_timeout(fake_ctl: FakeSteamOSCtl) -> None:
    fake_ctl.raise_timeout = True
    result = power.performance_mode("performance")
    assert result == {"ok": False, "error": "steamosctl timed out"}


def test_nonzero_exit(fake_ctl: FakeSteamOSCtl) -> None:
    fake_ctl.fail_action = GET_PROFILE
    result = power.performance_mode()
    assert result["ok"] is False
    assert result["error"] == f"steamosctl {GET_PROFILE} failed"


def test_set_nonzero_exit(fake_ctl: FakeSteamOSCtl) -> None:
    fake_ctl.fail_action = SET_PROFILE
    result = power.performance_mode("powersave")
    assert result["ok"] is False
    assert result["error"] == f"steamosctl {SET_PROFILE} Powersave failed"


def test_session_env_defaults_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(power.os, "getuid", lambda: 1000)
    env = power.session_env(environ={})
    assert env["XDG_RUNTIME_DIR"] == "/run/user/1000"
    assert env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"


def test_session_env_preserves_existing() -> None:
    env = power.session_env(
        environ={
            "XDG_RUNTIME_DIR": "/run/user/42",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/42/bus",
            "PATH": "/usr/bin",
        },
        uid=1000,
    )
    assert env["XDG_RUNTIME_DIR"] == "/run/user/42"
    assert env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/42/bus"
    assert env["PATH"] == "/usr/bin"


def test_subprocess_receives_session_env(
    fake_ctl: FakeSteamOSCtl, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(power.os, "getuid", lambda: 1000)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    power.performance_mode()
    assert fake_ctl.envs
    passed = fake_ctl.envs[0] or {}
    assert passed["XDG_RUNTIME_DIR"] == "/run/user/1000"
    assert passed["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"
    assert all(timeout == 3.0 for timeout in fake_ctl.timeouts)


def test_tools_read_skips_auto_bubble(
    fake_ctl: FakeSteamOSCtl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    sock = str(tmp_path / "perf-read.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        result = tools.performance_mode()
        assert result["ok"] is True
        assert result["profile"] == "Performance"
        assert "status" not in result
        assert result.get("bubbles") is None
        assert daemon.bubbles == []
    finally:
        tools.set_client(None)
        daemon.stop()


def test_tools_read_explicit_status_bubbles(
    fake_ctl: FakeSteamOSCtl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    sock = str(tmp_path / "perf-read-status.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        result = tools.performance_mode(status="Checking performance")
        assert result["ok"] is True
        assert result["status"] == "Checking performance"
        assert any(item["text"] == "Checking performance" for item in daemon.bubbles)
    finally:
        tools.set_client(None)
        daemon.stop()


def test_tools_mutation_auto_bubble(
    fake_ctl: FakeSteamOSCtl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STEAM_FRAME_MCP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("STEAM_FRAME_MCP_AUTO_BUBBLE", raising=False)
    sock = str(tmp_path / "perf-set.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        result = tools.performance_mode("powersave")
        assert result["ok"] is True
        assert result["profile"] == "Powersave"
        assert result["status"] == "Setting performance mode"
        assert any(item["text"] == "Setting performance mode" for item in daemon.bubbles)

        custom = tools.performance_mode("balanced", status="Saving battery")
        assert custom["status"] == "Saving battery"
        assert any(item["text"] == "Saving battery" for item in daemon.bubbles)

        tools.set_capture_preferences(auto_bubble=False)
        quiet = tools.performance_mode("performance")
        assert "status" not in quiet
        assert quiet.get("bubbles") is None

        forced = tools.performance_mode("balanced", status="On balanced")
        assert forced["status"] == "On balanced"
        assert any(item["text"] == "On balanced" for item in daemon.bubbles)

        silenced = tools.performance_mode("powersave", status="")
        assert "status" not in silenced
        assert silenced.get("bubbles") is None
    finally:
        tools.set_client(None)
        daemon.stop()
