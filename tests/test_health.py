from pathlib import Path

from steam_frame_mcp.health import detect_per_app_id, gamescope_cmdline_has_per_app_id
from steam_frame_mcp.parsers import overlays_indicate_per_app_id, text_indicates_per_app_id


def test_empty_focus_info_does_not_imply_per_app_id() -> None:
    detected = detect_per_app_id(focus_text="", overlay_keys=[], journal_text="", proc_root="/no/such/proc")
    assert detected["per_app_id"] is False
    assert detected["focus_stdout_empty"] is True


def test_detect_per_app_id_from_live_window_overlays() -> None:
    detected = detect_per_app_id(
        focus_text="",
        overlay_keys=[
            "valve.steam.gamepadui.fallback",
            "gamescope.gamescope-0.window.52",
        ],
        journal_text="",
        proc_root="/no/such/proc",
    )
    assert detected["per_app_id"] is True
    assert "overlays" in detected["sources"]
    assert detected["strategy"] == "PerAppId"


def test_detect_per_app_id_from_journal_when_stdout_empty() -> None:
    journal = "Virtual connector strategy: PerAppId\nFocused window: 0x3e9\n"
    detected = detect_per_app_id(
        focus_text="\n",
        overlay_keys=["valve.steam.gamepadui.fallback"],
        journal_text=journal,
        proc_root="/no/such/proc",
    )
    assert detected["per_app_id"] is True
    assert "journal" in detected["sources"]
    assert detected["focus_stdout_empty"] is True


def test_detect_per_app_id_from_gamescope_cmdline(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    pid = proc / "4242"
    pid.mkdir(parents=True)
    cmdline = b"gamescope\x00--virtual-connector-strategy\x00PerAppId\x00--steam\x00"
    (pid / "cmdline").write_bytes(cmdline)
    other = proc / "7"
    other.mkdir()
    (other / "cmdline").write_bytes(b"bash\x00")
    assert gamescope_cmdline_has_per_app_id(proc) is True
    detected = detect_per_app_id(
        focus_text="",
        overlay_keys=[],
        journal_text="",
        proc_root=proc,
    )
    assert detected["per_app_id"] is True
    assert "cmdline" in detected["sources"]


def test_fallback_overlay_alone_is_not_per_app_id() -> None:
    assert overlays_indicate_per_app_id(["valve.steam.gamepadui.fallback"]) is False
    assert text_indicates_per_app_id("valve.steam.gamepadui.fallback") is False
    assert text_indicates_per_app_id("Virtual connector strategy: PerAppId") is True
