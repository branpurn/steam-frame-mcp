import subprocess
from dataclasses import dataclass, field

import pytest

from steam_frame_mcp import audio, tools

LOOPBACK_INSPECT = """id 97, type PipeWire:Interface:Node
      object.serial = "318"
    * node.description = "Built-in Audio Analog Stereo"
    * node.name = "alsa_loopback_device.alsa_input.platform-sound.HiFi__Mic__source"
    * node.nick = "Built-in Audio Analog Stereo"
      node.driver-id = "100"
      alsa.card = "0"
      alsa.loopback = "true"
      api.alsa.pcm.stream = "capture"
"""

NON_LOOPBACK_INSPECT = """id 42, type PipeWire:Interface:Node
    * node.description = "Built-in Audio Analog Stereo"
    * node.name = "alsa_input.platform-sound.HiFi__Mic__source"
      alsa.loopback = "false"
      api.alsa.pcm.stream = "capture"
"""

LOOPBACK_NO_DRIVER_INSPECT = """id 97, type PipeWire:Interface:Node
    * node.name = "alsa_loopback_device.alsa_input.platform-sound.HiFi__Mic__source"
      alsa.loopback = "true"
"""


@dataclass
class FakeWpctl:
    sink: float = 1.00
    sink_muted: bool = False
    source: float = 0.82
    source_muted: bool = False
    physical: float = 1.00
    physical_muted: bool = False
    physical_id: str | None = None
    inspect_text: str | None = None
    inspect_fail: bool = False
    inspect_timeout: bool = False
    calls: list[list[str]] = field(default_factory=list)
    fail_stderr: str = ""
    timeout: bool = False
    missing: bool = False
    last_env: dict[str, str] | None = None

    def inspect_output(self) -> str:
        if self.inspect_text is not None:
            return self.inspect_text
        if self.physical_id:
            return LOOPBACK_INSPECT.replace(
                'node.driver-id = "100"', f'node.driver-id = "{self.physical_id}"'
            )
        return NON_LOOPBACK_INSPECT

    def _is_source(self, target: str) -> bool:
        return target == audio.WPCTL_SOURCE

    def _is_physical(self, target: str) -> bool:
        if self.physical_id and target == str(self.physical_id):
            return True
        return target.isdigit()

    def _state(self, target: str) -> tuple[float, bool]:
        if self._is_source(target):
            return self.source, self.source_muted
        if self._is_physical(target):
            return self.physical, self.physical_muted
        return self.sink, self.sink_muted

    def volume_line(self, target: str) -> str:
        vol, muted = self._state(target)
        suffix = " [MUTED]" if muted else ""
        return f"Volume: {vol:.2f}{suffix}\n"

    def _set_volume(self, target: str, value: float) -> None:
        clamped = min(1.0, max(0.0, round(value, 2)))
        if self._is_source(target):
            self.source = clamped
        elif self._is_physical(target):
            self.physical = clamped
        else:
            self.sink = clamped

    def _set_mute(self, target: str, flag: str) -> None:
        if self._is_source(target):
            current = self.source_muted
            self.source_muted = (not current) if flag == "toggle" else flag == "1"
        elif self._is_physical(target):
            current = self.physical_muted
            self.physical_muted = (not current) if flag == "toggle" else flag == "1"
        else:
            current = self.sink_muted
            self.sink_muted = (not current) if flag == "toggle" else flag == "1"

    def run(self, args, **kwargs):
        argv = list(args)
        self.calls.append(argv)
        self.last_env = dict(kwargs["env"]) if kwargs.get("env") else None
        if self.timeout or ("inspect" in argv and self.inspect_timeout):
            raise subprocess.TimeoutExpired(argv, timeout=kwargs.get("timeout", 3.0))
        if self.missing:
            raise FileNotFoundError("wpctl")
        if self.fail_stderr:
            return subprocess.CompletedProcess(argv, 1, "", self.fail_stderr)
        if "inspect" in argv:
            if self.inspect_fail:
                return subprocess.CompletedProcess(argv, 1, "", "inspect failed")
            return subprocess.CompletedProcess(argv, 0, self.inspect_output(), "")
        if "get-volume" in argv:
            return subprocess.CompletedProcess(argv, 0, self.volume_line(argv[-1]), "")
        if "set-volume" in argv:
            self._set_volume(argv[-2], float(argv[-1]))
            return subprocess.CompletedProcess(argv, 0, "", "")
        if "set-mute" in argv:
            self._set_mute(argv[-2], argv[-1])
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 1, "", "unexpected wpctl args")


@pytest.fixture
def wpctl(monkeypatch: pytest.MonkeyPatch) -> FakeWpctl:
    fake = FakeWpctl()
    monkeypatch.setattr(audio, "resolve_wpctl", lambda: "/usr/bin/wpctl")
    monkeypatch.setattr("steam_frame_mcp.runtime.subprocess.run", fake.run)
    return fake


def test_parse_wpctl_volume_plain_and_muted() -> None:
    assert audio.parse_wpctl_volume("Volume: 1.00") == (1.0, False)
    assert audio.parse_wpctl_volume("Volume: 0.82") == (0.82, False)
    assert audio.parse_wpctl_volume("Volume: 0.50 [MUTED]") == (0.50, True)
    assert audio.parse_wpctl_volume("Volume: 0.00 [MUTED]\n") == (0.0, True)
    assert audio.parse_wpctl_volume("not a volume line") is None


def test_percent_roundtrip() -> None:
    assert audio.volume_to_percent(1.0) == 100
    assert audio.volume_to_percent(0.82) == 82
    assert audio.percent_to_volume(50) == "0.50"
    assert audio.percent_to_volume(0) == "0.00"
    assert audio.percent_to_volume(100) == "1.00"
    assert audio.clamp_percent(150) == 100
    assert audio.clamp_percent(-4) == 0


def test_read_only_output_get(wpctl: FakeWpctl) -> None:
    result = tools.audio_output_volume()
    assert result == {
        "ok": True,
        "target": "output",
        "wpctl_target": "@DEFAULT_AUDIO_SINK@",
        "volume_percent": 100,
        "volume": 1.0,
        "muted": False,
    }
    assert "status" not in result
    assert wpctl.calls == [["/usr/bin/wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"]]


def test_read_only_mic_get(wpctl: FakeWpctl) -> None:
    result = tools.mic_input_volume()
    assert result["ok"] is True
    assert result["target"] == "mic"
    assert result["wpctl_target"] == "@DEFAULT_AUDIO_SOURCE@"
    assert result["volume_percent"] == 82
    assert result["volume"] == 0.82
    assert result["muted"] is False
    assert "volume_percent_before" not in result
    assert "physical_node_id" not in result
    assert wpctl.calls == [
        ["/usr/bin/wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"],
        ["/usr/bin/wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"],
    ]


def test_set_absolute_output_volume(wpctl: FakeWpctl) -> None:
    result = tools.audio_output_volume(volume_percent=40)
    assert result["ok"] is True
    assert result["volume_percent_before"] == 100
    assert result["volume_percent"] == 40
    assert result["volume"] == 0.40
    assert result["muted_before"] is False
    assert result["muted"] is False
    assert result["status"] == "Setting volume"
    set_calls = [c for c in wpctl.calls if "set-volume" in c]
    assert set_calls == [
        ["/usr/bin/wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "0.40"]
    ]


def test_set_absolute_mic_volume(wpctl: FakeWpctl) -> None:
    result = tools.mic_input_volume(volume_percent=10)
    assert result["ok"] is True
    assert result["target"] == "mic"
    assert result["volume_percent_before"] == 82
    assert result["volume_percent"] == 10
    assert result["status"] == "Setting mic volume"
    assert ["set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SOURCE@", "0.10"] == result_set_args(
        wpctl
    )


def result_set_args(fake: FakeWpctl) -> list[str]:
    for call in fake.calls:
        if "set-volume" in call:
            return call[call.index("set-volume") :]
    return []


def test_delta_percent_relative_and_clamped(wpctl: FakeWpctl) -> None:
    down = tools.audio_output_volume(delta_percent=-15)
    assert down["volume_percent_before"] == 100
    assert down["volume_percent"] == 85
    up = tools.mic_input_volume(delta_percent=30)
    assert up["volume_percent_before"] == 82
    assert up["volume_percent"] == 100
    floor = tools.mic_input_volume(delta_percent=-200)
    assert floor["volume_percent"] == 0
    assert wpctl.source == 0.0


def test_clamp_absolute_volume_percent(wpctl: FakeWpctl) -> None:
    high = tools.audio_output_volume(volume_percent=150)
    assert high["volume_percent"] == 100
    assert audio.percent_to_volume(100) in high_set_volume(wpctl)
    low = tools.audio_output_volume(volume_percent=-8)
    assert low["volume_percent"] == 0


def high_set_volume(fake: FakeWpctl) -> list[str]:
    return [c[-1] for c in fake.calls if "set-volume" in c]


def test_reject_volume_and_delta_together(wpctl: FakeWpctl) -> None:
    result = tools.audio_output_volume(volume_percent=50, delta_percent=5)
    assert result["ok"] is False
    assert "volume_percent" in result["error"]
    assert "delta_percent" in result["error"]
    assert not any("set-volume" in c or "set-mute" in c for c in wpctl.calls)


def test_mute_true_false_toggle(wpctl: FakeWpctl) -> None:
    muted = tools.audio_output_volume(mute=True)
    assert muted["muted_before"] is False
    assert muted["muted"] is True
    assert ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"] in wpctl.calls

    unmuted = tools.audio_output_volume(mute=False)
    assert unmuted["muted_before"] is True
    assert unmuted["muted"] is False
    assert ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"] in wpctl.calls

    toggled = tools.mic_input_volume(mute="toggle")
    assert toggled["muted_before"] is False
    assert toggled["muted"] is True
    assert ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle"] in wpctl.calls


def test_volume_and_mute_together(wpctl: FakeWpctl) -> None:
    result = tools.audio_output_volume(volume_percent=25, mute=True)
    assert result["ok"] is True
    assert result["volume_percent"] == 25
    assert result["muted"] is True
    assert any("set-volume" in c for c in wpctl.calls)
    assert any("set-mute" in c for c in wpctl.calls)


def test_invalid_mute_and_non_int_volume(wpctl: FakeWpctl) -> None:
    bad_mute = tools.audio_output_volume(mute="maybe")  # type: ignore[arg-type]
    assert bad_mute["ok"] is False
    assert "mute" in bad_mute["error"]
    bad_vol = audio.control_volume("output", volume_percent=True)  # type: ignore[arg-type]
    assert bad_vol["ok"] is False
    assert "integer" in bad_vol["error"]
    bad_delta = audio.control_volume("mic", delta_percent="5")  # type: ignore[arg-type]
    assert bad_delta["ok"] is False
    assert "integer" in bad_delta["error"]


def test_output_and_mic_are_independent(wpctl: FakeWpctl) -> None:
    tools.audio_output_volume(volume_percent=20, mute=True)
    tools.mic_input_volume(volume_percent=90, mute=False)
    assert wpctl.sink == 0.20
    assert wpctl.sink_muted is True
    assert wpctl.source == 0.90
    assert wpctl.source_muted is False
    sink_calls = [c for c in wpctl.calls if "@DEFAULT_AUDIO_SINK@" in c]
    source_calls = [c for c in wpctl.calls if "@DEFAULT_AUDIO_SOURCE@" in c]
    assert sink_calls
    assert source_calls
    assert all("@DEFAULT_AUDIO_SOURCE@" not in c for c in sink_calls)
    assert all("@DEFAULT_AUDIO_SINK@" not in c for c in source_calls)


def test_wpctl_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio, "resolve_wpctl", lambda: None)
    result = tools.audio_output_volume()
    assert result["ok"] is False
    assert "wpctl" in result["error"]
    assert result["target"] == "output"
    mic = tools.mic_input_volume(volume_percent=10)
    assert mic["ok"] is False
    assert "wpctl" in mic["error"]


def test_wpctl_nonzero_and_timeout(wpctl: FakeWpctl) -> None:
    wpctl.fail_stderr = "Device not found"
    failed = tools.audio_output_volume()
    assert failed["ok"] is False
    assert "Device not found" in failed["error"]

    wpctl.fail_stderr = ""
    wpctl.timeout = True
    timed = tools.mic_input_volume(mute=True)
    assert timed["ok"] is False
    assert "timed out" in timed["error"]


def test_wpctl_file_not_found_from_subprocess(wpctl: FakeWpctl) -> None:
    wpctl.missing = True
    result = tools.audio_output_volume(volume_percent=30)
    assert result["ok"] is False
    assert "wpctl" in result["error"]


def test_unparseable_get_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio, "resolve_wpctl", lambda: "/usr/bin/wpctl")

    def garbage(args, **kwargs):
        return subprocess.CompletedProcess(list(args), 0, "Volume missing", "")

    monkeypatch.setattr("steam_frame_mcp.runtime.subprocess.run", garbage)
    result = tools.audio_output_volume()
    assert result["ok"] is False
    assert "parse" in result["error"]


def test_session_env_passed_to_wpctl(wpctl: FakeWpctl, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    tools.audio_output_volume()
    assert wpctl.last_env is not None
    assert wpctl.last_env["XDG_RUNTIME_DIR"] == "/run/user/1000"
    assert wpctl.last_env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"


def test_session_env_defaults_when_unset(
    wpctl: FakeWpctl, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    monkeypatch.setattr(audio.os, "getuid", lambda: 1000)
    tools.mic_input_volume()
    assert wpctl.last_env is not None
    assert wpctl.last_env["XDG_RUNTIME_DIR"] == "/run/user/1000"
    assert wpctl.last_env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"


def test_read_only_skips_auto_bubble_unless_status_passed(
    wpctl: FakeWpctl, monkeypatch: pytest.MonkeyPatch
) -> None:
    emitted: list[tuple[str | None, str]] = []

    def fake_emit(status: str | None, default: str):
        emitted.append((status, default))
        return status, None

    monkeypatch.setattr(tools, "_emit_status_bubble", fake_emit)
    quiet = tools.audio_output_volume()
    assert quiet["ok"] is True
    assert emitted == []
    explicit = tools.mic_input_volume(status="Mic check")
    assert explicit["status"] == "Mic check"
    assert emitted == [("Mic check", "Setting mic volume")]


def test_mutation_auto_bubble_and_explicit_status(
    wpctl: FakeWpctl, monkeypatch: pytest.MonkeyPatch
) -> None:
    emitted: list[tuple[str | None, str]] = []

    def fake_emit(status: str | None, default: str):
        emitted.append((status, default))
        return (status or default), None

    monkeypatch.setattr(tools, "_emit_status_bubble", fake_emit)
    tools.audio_output_volume(volume_percent=30)
    tools.mic_input_volume(mute="toggle", status="Muting mic")
    assert emitted[0] == (None, "Setting volume")
    assert emitted[1] == ("Muting mic", "Setting mic volume")


def test_parse_alsa_loopback_driver_id_from_inspect() -> None:
    assert audio.parse_alsa_loopback_driver_id(LOOPBACK_INSPECT) == "100"
    assert audio.parse_alsa_loopback_driver_id(NON_LOOPBACK_INSPECT) is None
    assert audio.parse_alsa_loopback_driver_id(LOOPBACK_NO_DRIVER_INSPECT) is None
    assert audio.parse_alsa_loopback_driver_id("") is None
    name_only = (
        "id 97, type PipeWire:Interface:Node\n"
        '    * node.name = "alsa_loopback_device.alsa_input.platform-sound.HiFi__Mic__source"\n'
        '      node.driver-id = "100"\n'
    )
    assert audio.parse_alsa_loopback_driver_id(name_only) == "100"
    same_id = LOOPBACK_INSPECT.replace("id 97,", "id 100,")
    assert audio.parse_alsa_loopback_driver_id(same_id) is None


def test_loopback_mic_read_uses_physical_driver(wpctl: FakeWpctl) -> None:
    wpctl.physical_id = "100"
    wpctl.physical = 1.00
    wpctl.physical_muted = False
    wpctl.source = 0.40
    wpctl.source_muted = True
    result = tools.mic_input_volume()
    assert result["ok"] is True
    assert result["target"] == "mic"
    assert result["wpctl_target"] == "@DEFAULT_AUDIO_SOURCE@"
    assert result["volume"] == 1.0
    assert result["volume_percent"] == 100
    assert result["muted"] is False
    assert result["physical_node_id"] == "100"
    assert result["loopback_target"] == "@DEFAULT_AUDIO_SOURCE@"
    assert wpctl.calls == [
        ["/usr/bin/wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"],
        ["/usr/bin/wpctl", "get-volume", "100"],
    ]
    assert not any("@DEFAULT_AUDIO_SINK@" in c for c in wpctl.calls)


def test_loopback_mic_mute_and_volume_write_both_nodes(wpctl: FakeWpctl) -> None:
    wpctl.physical_id = "100"
    wpctl.physical = 1.00
    wpctl.physical_muted = False
    wpctl.source = 0.82
    wpctl.source_muted = False
    result = tools.mic_input_volume(volume_percent=10, mute=True)
    assert result["ok"] is True
    assert result["volume_percent_before"] == 100
    assert result["volume_percent"] == 10
    assert result["volume"] == 0.10
    assert result["muted_before"] is False
    assert result["muted"] is True
    assert result["physical_node_id"] == "100"
    assert result["loopback_target"] == "@DEFAULT_AUDIO_SOURCE@"
    assert result["wpctl_target"] == "@DEFAULT_AUDIO_SOURCE@"
    assert wpctl.physical == 0.10
    assert wpctl.physical_muted is True
    assert wpctl.source == 0.10
    assert wpctl.source_muted is True
    assert wpctl.sink == 1.00
    assert wpctl.sink_muted is False
    assert [c for c in wpctl.calls if "set-volume" in c] == [
        ["/usr/bin/wpctl", "set-volume", "-l", "1.0", "100", "0.10"],
        ["/usr/bin/wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SOURCE@", "0.10"],
    ]
    assert [c for c in wpctl.calls if "set-mute" in c] == [
        ["/usr/bin/wpctl", "set-mute", "100", "1"],
        ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"],
    ]
    get_calls = [c for c in wpctl.calls if "get-volume" in c]
    assert get_calls[0] == ["/usr/bin/wpctl", "get-volume", "100"]
    assert get_calls[-1] == ["/usr/bin/wpctl", "get-volume", "100"]
    assert not any("@DEFAULT_AUDIO_SINK@" in c for c in wpctl.calls)


def test_loopback_mic_toggle_keeps_physical_and_loopback_in_sync(wpctl: FakeWpctl) -> None:
    wpctl.physical_id = "100"
    wpctl.physical_muted = False
    wpctl.source_muted = True
    result = tools.mic_input_volume(mute="toggle")
    assert result["ok"] is True
    assert result["muted_before"] is False
    assert result["muted"] is True
    assert wpctl.physical_muted is True
    assert wpctl.source_muted is True
    assert [c for c in wpctl.calls if "set-mute" in c] == [
        ["/usr/bin/wpctl", "set-mute", "100", "1"],
        ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"],
    ]


def test_non_loopback_mic_uses_default_source_only(wpctl: FakeWpctl) -> None:
    result = tools.mic_input_volume(volume_percent=25, mute=True)
    assert result["ok"] is True
    assert result["volume_percent"] == 25
    assert result["muted"] is True
    assert "physical_node_id" not in result
    assert "loopback_target" not in result
    assert wpctl.source == 0.25
    assert wpctl.source_muted is True
    assert wpctl.physical == 1.00
    assert wpctl.physical_muted is False
    assert [c for c in wpctl.calls if "set-volume" in c] == [
        ["/usr/bin/wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SOURCE@", "0.25"]
    ]
    assert [c for c in wpctl.calls if "set-mute" in c] == [
        ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"]
    ]
    assert not any(c[-1] == "100" for c in wpctl.calls)


def test_inspect_failure_falls_back_to_default_source(wpctl: FakeWpctl) -> None:
    wpctl.inspect_fail = True
    wpctl.physical_id = "100"
    result = tools.mic_input_volume()
    assert result["ok"] is True
    assert result["wpctl_target"] == "@DEFAULT_AUDIO_SOURCE@"
    assert result["volume"] == 0.82
    assert "physical_node_id" not in result
    assert wpctl.calls == [
        ["/usr/bin/wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"],
        ["/usr/bin/wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"],
    ]


def test_inspect_timeout_falls_back_to_default_source(wpctl: FakeWpctl) -> None:
    wpctl.inspect_timeout = True
    wpctl.physical_id = "100"
    result = tools.mic_input_volume(volume_percent=50)
    assert result["ok"] is True
    assert result["volume_percent"] == 50
    assert "physical_node_id" not in result
    assert [c for c in wpctl.calls if "set-volume" in c] == [
        ["/usr/bin/wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SOURCE@", "0.50"]
    ]
    get_calls = [c for c in wpctl.calls if "get-volume" in c]
    assert all(c[-1] == "@DEFAULT_AUDIO_SOURCE@" for c in get_calls)


def test_loopback_missing_driver_id_falls_back(wpctl: FakeWpctl) -> None:
    wpctl.inspect_text = LOOPBACK_NO_DRIVER_INSPECT
    result = tools.mic_input_volume(mute=True)
    assert result["ok"] is True
    assert result["muted"] is True
    assert "physical_node_id" not in result
    assert wpctl.source_muted is True
    assert wpctl.physical_muted is False
    assert [c for c in wpctl.calls if "set-mute" in c] == [
        ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"]
    ]


def test_loopback_mic_does_not_touch_sink(wpctl: FakeWpctl) -> None:
    wpctl.physical_id = "100"
    tools.mic_input_volume(volume_percent=5, mute=True)
    tools.audio_output_volume()
    assert wpctl.sink == 1.00
    assert wpctl.sink_muted is False
    sink_calls = [c for c in wpctl.calls if "@DEFAULT_AUDIO_SINK@" in c]
    assert sink_calls == [["/usr/bin/wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"]]
    assert all("inspect" not in c for c in sink_calls)
