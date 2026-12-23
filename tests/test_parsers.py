from pathlib import Path

from steam_frame_mcp.parsers import (
    chaperone_is_standby_stub,
    is_gamescope_window_overlay_key,
    match_windows_to_overlays,
    overlay_key_for_window,
    parse_focusable_windows,
    parse_gamescopectl_focus_info,
    parse_vrchap,
    parse_vrcmd_overlays,
    parse_xprop,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_vrcmd_overlays() -> None:
    text = (FIXTURES / "vrcmd_overlays.txt").read_text()
    overlays = parse_vrcmd_overlays(text)
    keys = [item.key for item in overlays]
    assert "valve.steam.gamepadui.main" in keys
    main = next(item for item in overlays if item.key == "valve.steam.gamepadui.main")
    assert main.visible
    assert main.width_px == 1920
    assert main.in_dashboard
    assert main.width_m == 1.40
    cursor = next(item for item in overlays if item.key.endswith("cursor.1001"))
    assert cursor.visible is False


def test_gamescope_window_overlay_key_is_strict() -> None:
    assert is_gamescope_window_overlay_key("gamescope.gamescope-0.window.4242")
    assert is_gamescope_window_overlay_key(overlay_key_for_window(2))
    assert not is_gamescope_window_overlay_key("gamescope.gamescope-0.cursor.4242")
    assert not is_gamescope_window_overlay_key("gamescope.gamescope-0.window.2.extra")
    assert not is_gamescope_window_overlay_key("valve.steam.gamepadui.main")


def test_parse_xprop_root_and_windows() -> None:
    props = parse_xprop((FIXTURES / "xprop_root.txt").read_text())
    windows = parse_focusable_windows(props["GAMESCOPE_FOCUSABLE_WINDOWS"])
    assert len(windows) == 2
    assert windows[0].window_id == 1001
    assert windows[0].pid == 4242
    assert props["GAMESCOPE_FOCUSED_WINDOW"] == 1001
    matched = match_windows_to_overlays(
        windows, ["gamescope.gamescope-0.window.1001"]
    )
    assert matched[0].overlay_key == overlay_key_for_window(1001)


def test_parse_xprop_window_metadata() -> None:
    props = parse_xprop((FIXTURES / "xprop_window.txt").read_text())
    assert props["_NET_WM_NAME"] == "Example App"
    assert props["_NET_WM_PID"] == 4242
    assert props["_NET_WM_WINDOW_TYPE"] == "_NET_WM_WINDOW_TYPE_NORMAL"


def test_parse_gamescopectl_focus_info() -> None:
    info = parse_gamescopectl_focus_info(
        (FIXTURES / "gamescopectl_focus_info.txt").read_text()
    )
    assert info.strategy is not None
    assert "PerAppId" in info.strategy
    assert info.focused_window == 0x3E9


def test_parse_vrchap_and_standby_stub() -> None:
    chap = parse_vrchap((FIXTURES / "chaperone_info.vrchap").read_text())
    assert chap.play_width == 2.4
    assert chap.play_depth == 2.0
    assert chap.min_x == -1.2
    assert chap.max_x == 1.2
    assert len(chap.collision_quads) == 4
    assert chaperone_is_standby_stub(1.0, 1.0)
    assert not chaperone_is_standby_stub(2.4, 2.0)
