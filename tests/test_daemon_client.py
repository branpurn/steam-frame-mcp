import os
import subprocess
import time
from pathlib import Path

import pytest

from steam_frame_mcp.daemon_client import DaemonClient, DaemonError
from tests.mock_daemon import MockDaemon

REPO = Path(__file__).resolve().parents[1]
DAEMON_BIN = REPO / "daemon" / "build" / "frame-vr-daemon"


@pytest.fixture
def mock_socket(tmp_path: Path):
    sock = str(tmp_path / "mock.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    try:
        yield sock
    finally:
        daemon.stop()


def test_mock_daemon_capture_vr_screenshot(mock_socket: str, tmp_path: Path) -> None:
    client = DaemonClient(socket_path=mock_socket)
    png = tmp_path / "vr.png"
    captured = client.capture_vr_screenshot(str(png))
    assert captured["ok"] is True
    assert captured["source"] == "vr_screenshot"
    assert captured["width"] == 960
    assert captured["height"] == 1080
    assert png.exists() and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_mock_daemon_ping_and_spatial(mock_socket: str) -> None:
    client = DaemonClient(socket_path=mock_socket)
    ping = client.ping()
    assert ping["ok"] is True
    state = client.call("get_spatial_state")
    assert state["overlays"][0]["transform_type"] == "DashboardTab"
    assert state["overlays"][0]["pose_source"] == "GetTransformForOverlayCoordinates"
    left = state["controllers"]["left"]
    right = state["controllers"]["right"]
    assert left["hit"]["overlay_key"] == "valve.steam.gamepadui.main"
    assert right["hit"] is None


def test_mock_daemon_cursor_first_callout(mock_socket: str) -> None:
    client = DaemonClient(socket_path=mock_socket)
    drawn = client.call(
        "draw_callout",
        {"title": "Hi", "body": "Body", "x": 0.1, "y": 1.3, "z": -0.9, "cursor_first": True},
    )
    assert drawn["ok"] is True
    assert drawn["cursor"]["x"] == pytest.approx(0.1)
    cleared = client.call("clear_drawings")
    assert drawn["id"] in cleared["cleared"]


def test_mock_daemon_spawn_3d_model(mock_socket: str) -> None:
    client = DaemonClient(socket_path=mock_socket)
    spawned = client.spawn_3d_model(
        {"source": "unit_cube", "x": 0.1, "y": 1.2, "z": -0.8, "scale": 0.2}
    )
    assert spawned["ok"] is True
    assert spawned["model"]["source"] == "unit_cube"
    state = client.call("get_spatial_state")
    assert state["models"][0]["id"] == spawned["id"]
    removed = client.remove_3d_model(spawned["id"])
    assert removed["ok"] is True
    client.clear_3d_models()


def test_missing_socket_raises(tmp_path: Path) -> None:
    client = DaemonClient(socket_path=str(tmp_path / "missing.sock"))
    with pytest.raises(DaemonError):
        client.ping()


@pytest.mark.skipif(not DAEMON_BIN.exists(), reason="native daemon not built")
def test_cpp_mock_daemon_integration(tmp_path: Path) -> None:
    sock = str(tmp_path / "cpp.sock")
    proc = subprocess.Popen(
        [str(DAEMON_BIN), "--mock", "--socket", sock],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        client = DaemonClient(socket_path=sock, timeout_s=2.0)
        deadline = time.time() + 3.0
        last_error = None
        while time.time() < deadline:
            try:
                ping = client.ping()
                break
            except DaemonError as exc:
                last_error = exc
                time.sleep(0.05)
        else:
            raise AssertionError(f"daemon did not start: {last_error}")
        assert ping["ok"] is True
        assert ping["backend"] == "mock"
        state = client.call("get_spatial_state")
        proj = state["hmd"]["projection"]
        assert abs(proj["left_eye"]["eye_to_head_x"] + 0.03478) < 1e-5
        assert abs(proj["screenshot_fov_h_deg"] - 85.0) < 1e-6
        keys = [item["key"] for item in state["overlays"]]
        assert "valve.steam.gamepadui.main" in keys
        left = state["controllers"]["left"]
        right = state["controllers"]["right"]
        assert left["connected"] is True
        assert left["valid"] is True
        assert left["hit"]["overlay_key"] == "valve.steam.gamepadui.main"
        assert abs(left["hit"]["distance_m"] - 1.0) < 1e-3
        assert right["connected"] is True
        assert right["hit"] is None
        assert abs(right["direction"]["x"] - 1.0) < 1e-3
        glide = client.call("cursor_glide", {"auto_stage": True})
        assert glide["ok"] is True
        drawn = client.call(
            "draw_callout", {"title": "Native", "body": "Callout", "cursor_first": True}
        )
        assert drawn["ok"] is True
        assert drawn["cursor_first"] is True
        client.call("clear_drawings")
        client.call("cursor_hide")
        png = tmp_path / "headset.png"
        captured = client.capture_headset_view(str(png), timeout_s=8.0)
        assert captured["ok"] is True
        assert captured["visible"] is True
        assert captured["non_blank"] is True
        assert captured["width"] == 1920
        assert captured["height"] == 1080
        assert png.exists() and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        shot = tmp_path / "vr.png"
        screenshot = client.capture_vr_screenshot(str(shot), timeout_s=8.0)
        assert screenshot["ok"] is True
        assert screenshot["source"] == "vr_screenshot"
        assert screenshot["width"] == 960
        assert screenshot["height"] == 1080
        assert shot.exists() and shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        if os.path.exists(sock):
            os.unlink(sock)
