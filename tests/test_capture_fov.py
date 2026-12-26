import asyncio
from pathlib import Path

from steam_frame_mcp import tools
from steam_frame_mcp.capture import read_png_rgba, write_png_rgba
from steam_frame_mcp.daemon_client import DaemonClient
from tests.mock_daemon import MockDaemon


def _run(coro):
    return asyncio.run(coro)


def _client(tmp_path: Path) -> tuple[MockDaemon, DaemonClient]:
    sock = str(tmp_path / "fov.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    client = DaemonClient(socket_path=sock)
    tools.set_client(client)
    return daemon, client


def _v4l2_png(path: Path, width: int = 160, height: int = 90) -> None:
    pixels = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            i = (y * width + x) * 4
            pixels[i] = 32
            pixels[i + 1] = x * 255 // max(1, width - 1)
            pixels[i + 2] = 200
            pixels[i + 3] = 255
    write_png_rgba(path, width, height, bytes(pixels))


def test_capture_fov_fast_vr_screenshot_path(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=True,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "vr_screenshot"
        assert result["method"] == "vr_screenshot"
        assert result["width"] == 960
        assert result["height"] == 1080
        assert result["pointed_overlay"]["overlay_key"] == "valve.steam.gamepadui.main"
        assert result["laser_2d"]["on_screen"] is True
        assert result["hmd_position"]["y"] == 1.6
        assert result["controller"] == "left"
        assert Path(str(result["path"])).exists()
        assert daemon.vr_captures
        assert daemon.captures == []
        assert "depth" in result
        assert result["toast"] is True
        assert result["toast_ok"] is True
        assert daemon.toasts
        assert daemon.toasts[0]["text"] == "Screenshot captured"
        stereo = Path(str(result["path"])).with_name(Path(str(result["path"])).stem + "_stereo.png")
        assert not stereo.exists()
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_does_not_upscale_narrow_source(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="none",
                annotate_laser=False,
                path=str(out),
                max_width=1280,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "vr_screenshot"
        assert result["width"] == 960
        assert result["height"] == 1080
        width, height, _ = read_png_rgba(out)
        assert (width, height) == (960, 1080)
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_blank_vr_screenshot_falls_back_to_headset_view(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    daemon.vr_screenshot_blank = True
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=False,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "headset_view"
        assert any("blank" in note for note in result["notes"])
        assert result["width"] == 160
        assert result["height"] == 90
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_vr_screenshot_failure_falls_back_to_headset_view(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    daemon.vr_screenshot_ok = False
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=False,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "headset_view"
        assert result["method"] == "headset_view"
        assert result["width"] == 160
        assert result["height"] == 90
        assert daemon.vr_captures
        assert daemon.captures
        assert any("vr_screenshot failed" in note for note in result["notes"])
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_blank_falls_back_to_v4l2(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    daemon.vr_screenshot_ok = False
    daemon.headset_view_blank = True
    try:
        out = tmp_path / "fov.png"

        async def fake_v4l2(**kwargs):
            dest = Path(kwargs["path"])
            _v4l2_png(dest)
            return {
                "ok": True,
                "path": str(dest),
                "source": "v4l2",
                "method": "v4l2",
                "notes": [],
                "non_blank": True,
            }

        monkeypatch.setattr("steam_frame_mcp.tools.capture_v4l2_png", fake_v4l2)
        result = _run(
            tools.capture_fov(
                controller="auto",
                annotate_laser=False,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "v4l2"
        assert any("blank" in note for note in result["notes"])
        # auto picks the valid right hand, which has no overlay hit.
        assert result["controller"] == "right"
        assert result["pointed_overlay"] is None
        assert result["laser_2d"] is not None
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_hidden_overlay_falls_back(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    daemon.vr_screenshot_ok = False
    daemon.headset_view_visible = False
    try:
        out = tmp_path / "fov.png"

        async def fake_v4l2(**kwargs):
            dest = Path(kwargs["path"])
            _v4l2_png(dest)
            return {"ok": True, "path": str(dest), "source": "v4l2", "method": "v4l2", "notes": []}

        monkeypatch.setattr("steam_frame_mcp.tools.capture_v4l2_png", fake_v4l2)
        result = _run(tools.capture_fov(path=str(out), max_width=1920, annotate_laser=False))
        assert result["ok"] is True
        assert result["source"] == "v4l2"
        assert any("hidden" in note for note in result["notes"])
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_overlay_hit_vs_open_air_ray(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        out = tmp_path / "fov.png"
        hit = _run(
            tools.capture_fov(controller="left", path=str(out), annotate_laser=False, max_width=1920)
        )
        miss = _run(
            tools.capture_fov(
                controller="right",
                path=str(out),
                annotate_laser=False,
                max_width=1920,
                default_ray_distance_m=1.2,
            )
        )
        assert hit["pointed_overlay"]["overlay_key"] == "valve.steam.gamepadui.main"
        assert miss["pointed_overlay"] is None
        # Right laser origin (0.3, 1.5, -0.2) + 1.2 m along +X.
        # Projection still returns a laser_2d payload even if the point is off-screen.
        assert miss["laser_2d"] is not None
        none = _run(
            tools.capture_fov(controller="none", path=str(out), annotate_laser=False, max_width=1920)
        )
        assert none["laser_2d"] is None
        assert none["pointed_overlay"] is None
        assert none["controller_pose_valid"] is None
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_skips_laser_when_pose_invalid(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        daemon.left_controller["valid"] = False
        daemon.left_controller["pose"]["valid"] = False
        daemon.left_controller["tracking_result"] = 201
        daemon.left_controller["tracking_result_name"] = "Running_OutOfRange"
        out = tmp_path / "fov-invalid.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                path=str(out),
                annotate_laser=True,
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["laser_2d"] is None
        assert result["pointed_overlay"] is None
        assert result["controller"] == "left"
        assert result["controller_pose_valid"] is False
        assert any("invalid" in str(note).lower() for note in result["notes"])
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_crop_and_downscale(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=True,
                include_crop=True,
                path=str(out),
                max_width=80,
                include_base64=True,
            )
        )
        assert result["ok"] is True
        assert result["width"] == 80
        assert result["height"] == 90
        assert result.get("crop_path")
        assert Path(result["crop_path"]).exists()
        assert result["mime_type"] == "image/png"
        assert isinstance(result["image_base64"], str) and len(result["image_base64"]) > 32
        # Crop is taken at capture resolution (960x1080), not the downscaled frame.
        cw, ch, _ = read_png_rgba(Path(result["crop_path"]))
        assert cw <= 960 and ch <= 1080
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_prefer_v4l2_skips_vr_and_headset_view(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        out = tmp_path / "fov.png"
        called = {"n": 0}

        async def fake_v4l2(**kwargs):
            called["n"] += 1
            dest = Path(kwargs["path"])
            _v4l2_png(dest)
            return {"ok": True, "path": str(dest), "source": "v4l2", "method": "v4l2", "notes": []}

        monkeypatch.setattr("steam_frame_mcp.tools.capture_v4l2_png", fake_v4l2)
        result = _run(
            tools.capture_fov(
                prefer_v4l2=True,
                path=str(out),
                annotate_laser=False,
                max_width=1920,
            )
        )
        assert result["source"] == "v4l2"
        assert called["n"] == 1
        assert daemon.captures == []
        assert daemon.vr_captures == []
    finally:
        tools.set_client(None)
        daemon.stop()


def _spy_cropped_16_9(monkeypatch) -> list[bool | None]:
    seen: list[bool | None] = []
    real = tools.project_world_point_to_fov

    def spy(*args, **kwargs):
        seen.append(kwargs.get("cropped_16_9"))
        return real(*args, **kwargs)

    monkeypatch.setattr(tools, "project_world_point_to_fov", spy)
    return seen


def _spy_screenshot_fov(monkeypatch) -> list[bool]:
    seen: list[bool] = []
    real = tools.project_world_point_to_fov

    def spy(*args, **kwargs):
        seen.append(bool(kwargs.get("use_screenshot_fov")))
        return real(*args, **kwargs)

    monkeypatch.setattr(tools, "project_world_point_to_fov", spy)
    return seen


def test_capture_fov_vr_screenshot_uses_full_frustum(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    seen = _spy_cropped_16_9(monkeypatch)
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=False,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "vr_screenshot"
        assert seen
        assert all(flag is False for flag in seen)
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_vr_screenshot_uses_screenshot_fov(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    seen = _spy_screenshot_fov(monkeypatch)
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=False,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "vr_screenshot"
        assert seen
        assert all(flag is True for flag in seen)
        assert result["depth"] is None
        assert daemon.vr_captures
        assert daemon.vr_captures[0].get("keep_stereo") is False
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_headset_view_uses_16_9_crop(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    daemon.vr_screenshot_ok = False
    seen = _spy_cropped_16_9(monkeypatch)
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=False,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "headset_view"
        assert seen
        assert all(flag is True for flag in seen)
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_v4l2_uses_16_9_crop(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    daemon.vr_screenshot_ok = False
    daemon.headset_view_blank = True
    seen = _spy_cropped_16_9(monkeypatch)
    try:
        out = tmp_path / "fov.png"

        async def fake_v4l2(**kwargs):
            dest = Path(kwargs["path"])
            _v4l2_png(dest)
            return {
                "ok": True,
                "path": str(dest),
                "source": "v4l2",
                "method": "v4l2",
                "notes": [],
                "non_blank": True,
            }

        monkeypatch.setattr("steam_frame_mcp.tools.capture_v4l2_png", fake_v4l2)
        result = _run(
            tools.capture_fov(
                controller="auto",
                annotate_laser=False,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "v4l2"
        assert seen
        assert all(flag is True for flag in seen)
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_measure_depth_cleans_stereo(tmp_path: Path) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        out = tmp_path / "fov.png"
        result = _run(
            tools.capture_fov(
                controller="left",
                annotate_laser=False,
                measure_depth=True,
                path=str(out),
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "vr_screenshot"
        stereo = out.with_name(out.stem + "_stereo.png")
        assert not stereo.exists()
        depth = result.get("depth")
        if depth is not None:
            assert depth["method"] == "stereo_disparity"
            assert 0.15 <= depth["distance_m"] <= 10.0
            assert 0.0 <= depth["confidence"] <= 1.0
        assert daemon.vr_captures[-1].get("keep_stereo") is True
    finally:
        tools.set_client(None)
        daemon.stop()


def test_capture_fov_prefer_v4l2_falls_back_to_vr_screenshot(tmp_path: Path, monkeypatch) -> None:
    daemon, _client_obj = _client(tmp_path)
    try:
        out = tmp_path / "fov.png"

        async def fake_v4l2(**kwargs):
            return {
                "ok": False,
                "path": str(kwargs["path"]),
                "source": "v4l2",
                "method": "v4l2",
                "notes": ["ffmpeg v4l2 capture failed"],
            }

        monkeypatch.setattr("steam_frame_mcp.tools.capture_v4l2_png", fake_v4l2)
        result = _run(
            tools.capture_fov(
                prefer_v4l2=True,
                path=str(out),
                annotate_laser=False,
                max_width=1920,
            )
        )
        assert result["ok"] is True
        assert result["source"] == "vr_screenshot"
        assert daemon.vr_captures
        assert daemon.captures == []
    finally:
        tools.set_client(None)
        daemon.stop()
