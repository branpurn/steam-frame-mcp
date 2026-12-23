from steam_frame_mcp.parsers import OverlayInfo
from steam_frame_mcp.windows import list_windows


def test_list_windows_matches_live_connector_overlays(monkeypatch) -> None:
    monkeypatch.setattr(
        "steam_frame_mcp.windows.xprop_root",
        lambda *atoms: {
            "GAMESCOPE_FOCUSABLE_WINDOWS": [67108864, 0, 4242],
            "GAMESCOPE_FOCUSED_WINDOW": 67108864,
        },
    )
    monkeypatch.setattr(
        "steam_frame_mcp.windows.xprop_window",
        lambda window_id: {
            "_NET_WM_NAME": "Example App",
            "WM_CLASS": "example",
            "_NET_WM_PID": 4242,
            "_NET_WM_WINDOW_TYPE": "_NET_WM_WINDOW_TYPE_NORMAL",
        },
    )
    monkeypatch.setattr(
        "steam_frame_mcp.windows.live_overlays",
        lambda: [
            OverlayInfo(key="gamescope.gamescope-0.window.52", name="Example App"),
            OverlayInfo(key="valve.steam.gamepadui.main", name="Steam"),
        ],
    )
    windows = list_windows()
    assert len(windows) == 1
    assert windows[0]["window_id"] == 67108864
    assert windows[0]["overlay_key"] == "gamescope.gamescope-0.window.52"
    assert windows[0]["overlay_key"] != "gamescope.gamescope-0.window.67108864"


def test_list_windows_sets_overlay_key_none_without_match(monkeypatch) -> None:
    monkeypatch.setattr(
        "steam_frame_mcp.windows.xprop_root",
        lambda *atoms: {
            "GAMESCOPE_FOCUSABLE_WINDOWS": [67108864, 0, 4242, 67108865, 0, 4343],
            "GAMESCOPE_FOCUSED_WINDOW": 67108864,
        },
    )
    monkeypatch.setattr(
        "steam_frame_mcp.windows.xprop_window",
        lambda window_id: {"_NET_WM_NAME": f"Window {window_id}"},
    )
    monkeypatch.setattr("steam_frame_mcp.windows.live_overlays", lambda: [])
    windows = list_windows()
    assert [item["overlay_key"] for item in windows] == [None, None]
