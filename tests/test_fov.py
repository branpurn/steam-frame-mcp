import math
from pathlib import Path

from steam_frame_mcp.capture import read_png_rgba, write_png_rgba
from steam_frame_mcp.fov import (
    STEAM_FRAME_DEFAULT_PROJECTION,
    annotate_fov_png,
    cropped_16_9_for_source,
    eye_to_world,
    project_world_point_to_fov,
    screenshot_pinhole_bounds,
    unproject_fov_to_world,
    uses_screenshot_fov,
    world_to_eye,
)

IDENTITY = [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0],
]

SYMMETRIC = {
    "left_eye": {"left": -1.0, "right": 1.0, "top": -1.0, "bottom": 1.0, "eye_to_head_x": 0.0},
    "right_eye": {"left": -1.0, "right": 1.0, "top": -1.0, "bottom": 1.0, "eye_to_head_x": 0.0},
}

W, H = 1920, 1080


def _proj(point, **kwargs):
    return project_world_point_to_fov(
        point,
        kwargs.get("hmd_matrix", IDENTITY),
        kwargs.get("projection", SYMMETRIC),
        kwargs.get("width", W),
        kwargs.get("height", H),
        eye=kwargs.get("eye", "left"),
        cropped_16_9=kwargs.get("cropped_16_9", False),
    )


def test_center_projects_to_image_center() -> None:
    hit = _proj({"x": 0.0, "y": 0.0, "z": -1.0})
    assert hit["on_screen"] is True
    assert hit["u"] == 0.5
    assert hit["v"] == 0.5
    assert hit["x"] == (W - 1) / 2
    assert hit["y"] == (H - 1) / 2
    assert abs(hit["depth_m"] - 1.0) < 1e-6


def test_left_right_up_down_and_behind() -> None:
    left = _proj((-0.5, 0.0, -1.0))
    right = _proj((0.5, 0.0, -1.0))
    up = _proj((0.0, 0.5, -1.0))
    down = _proj((0.0, -0.5, -1.0))
    behind = _proj((0.0, 0.0, 1.0))
    assert left["on_screen"] and left["u"] < 0.5 < right["u"]
    assert right["on_screen"]
    # +Y is the top of the PNG (smaller v).
    assert up["on_screen"] and up["v"] < 0.5 < down["v"]
    assert down["on_screen"]
    assert behind["on_screen"] is False
    assert behind["depth_m"] < 0


# Hardware-verified Steam Frame GetProjectionRaw (SteamVR 2.19.7, left eye).
FRAME_LIVE_LEFT = {
    "left_eye": {
        "left": -1.669923,
        "right": 1.206307,
        "top": -1.722182,
        "bottom": 1.174796,
        "eye_to_head_x": -0.03478,
    },
    "right_eye": {
        "left": -1.206307,
        "right": 1.669923,
        "top": -1.722182,
        "bottom": 1.174796,
        "eye_to_head_x": 0.03478,
    },
}


def test_frame_projection_raw_plus_y_is_upper_half() -> None:
    hmd = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
    ]
    above = project_world_point_to_fov(
        (0.0, 0.5, -1.0), hmd, FRAME_LIVE_LEFT, W, H, eye="left", cropped_16_9=False
    )
    below = project_world_point_to_fov(
        (0.0, -0.5, -1.0), hmd, FRAME_LIVE_LEFT, W, H, eye="left", cropped_16_9=False
    )
    assert above["on_screen"] is True
    assert below["on_screen"] is True
    assert above["v"] < 0.5 < below["v"]


def test_cropped_16_9_for_source_matches_capture_path() -> None:
    assert cropped_16_9_for_source("vr_screenshot") is False
    assert cropped_16_9_for_source("headset_view") is True
    assert cropped_16_9_for_source("v4l2") is True
    assert cropped_16_9_for_source(None) is False


def test_cropped_16_9_keeps_center_and_clips_vertical() -> None:
    center = _proj((0.0, 0.0, -1.0), cropped_16_9=True)
    assert abs(center["u"] - 0.5) < 1e-9
    assert abs(center["v"] - 0.5) < 1e-9
    # Square frustum cropped to 16:9 drops the extreme top/bottom of the raw FOV.
    top_edge = _proj((0.0, 0.95, -1.0), cropped_16_9=False)
    top_crop = _proj((0.0, 0.95, -1.0), cropped_16_9=True)
    assert top_edge["on_screen"] is True
    assert top_crop["on_screen"] is False or top_crop["v"] < 0.0


def test_steam_frame_ipd_shifts_left_eye() -> None:
    hmd = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 1.6],
        [0.0, 0.0, 1.0, 0.0],
    ]
    ahead = project_world_point_to_fov(
        {"x": 0.0, "y": 1.6, "z": -1.0},
        hmd,
        STEAM_FRAME_DEFAULT_PROJECTION,
        W,
        H,
        eye="left",
        cropped_16_9=False,
    )
    assert ahead["on_screen"] is True
    # Left eye is offset in -X, so a point on the head axis sits slightly right of center.
    assert ahead["u"] > 0.5
    # Live Steam Frame tan bounds are vertically asymmetric (top=-1.722, bottom=1.175).
    # OpenVR pfTop maps to v=0, so the optical axis (y_eye=0) sits a bit below image center.
    assert 0.55 < ahead["v"] < 0.65
    behind = project_world_point_to_fov(
        {"x": 0.0, "y": 1.6, "z": 1.0},
        hmd,
        STEAM_FRAME_DEFAULT_PROJECTION,
        W,
        H,
        eye="left",
        cropped_16_9=False,
    )
    assert behind["on_screen"] is False


def _gradient_png(path: Path, width: int = 200, height: int = 120) -> None:
    pixels = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            i = (y * width + x) * 4
            pixels[i] = x * 255 // max(1, width - 1)
            pixels[i + 1] = 40
            pixels[i + 2] = y * 255 // max(1, height - 1)
            pixels[i + 3] = 255
    write_png_rgba(path, width, height, bytes(pixels))


def test_crosshair_annotation_and_zoomed_crop(tmp_path: Path) -> None:
    src = tmp_path / "fov.png"
    dest = tmp_path / "ann.png"
    _gradient_png(src)
    laser = {"x": 100.0, "y": 60.0, "u": 0.5, "v": 0.5, "on_screen": True, "depth_m": 1.2}
    origin = {"x": 20.0, "y": 110.0, "u": 0.1, "v": 0.9, "on_screen": True, "depth_m": 0.2}
    meta = annotate_fov_png(
        src,
        dest,
        laser,
        origin_2d=origin,
        draw_ray=True,
        include_crop=True,
        crop_size=64,
        crop_path=tmp_path / "crop.png",
    )
    assert meta["annotated"] is True
    assert Path(meta["crop_path"]).exists()
    width, height, rgba = read_png_rgba(dest)
    assert (width, height) == (200, 120)

    def pixel(x: int, y: int) -> tuple[int, int, int, int]:
        i = (y * width + x) * 4
        return rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3]

    cx, cy = 100, 60
    # Center of the reticle is cyan/white, not the original maroon gradient.
    cr, cg, cb, _ca = pixel(cx, cy)
    assert cg > 200 and cb > 200
    # Gold arm of the plus sits a few pixels off center on the horizontal.
    gr, gg, gb, _ga = pixel(cx + 20, cy)
    assert gr > 200 and gg > 140
    crop_w, crop_h, crop_rgba = read_png_rgba(Path(meta["crop_path"]))
    assert crop_w == 64 and crop_h == 64
    # Crop is centered on the crosshair, so the middle pixel is the reticle.
    mid = (32 * 64 + 32) * 4
    assert crop_rgba[mid + 1] > 200 and crop_rgba[mid + 2] > 200


def test_uses_screenshot_fov_for_vr_screenshot_only() -> None:
    assert uses_screenshot_fov("vr_screenshot") is True
    assert uses_screenshot_fov("headset_view", STEAM_FRAME_DEFAULT_PROJECTION) is False
    assert uses_screenshot_fov("v4l2") is False
    assert uses_screenshot_fov(None) is False
    assert uses_screenshot_fov("custom_shot", {"screenshot_fov_v_deg": 85.0}) is True


def test_vr_screenshot_straight_ahead_is_image_center() -> None:
    hmd = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 1.6],
        [0.0, 0.0, 1.0, 0.0],
    ]
    hit = project_world_point_to_fov(
        {"x": 0.0, "y": 1.6, "z": -1.0},
        hmd,
        STEAM_FRAME_DEFAULT_PROJECTION,
        960,
        1080,
        eye="left",
        cropped_16_9=False,
        use_screenshot_fov=True,
    )
    assert hit["on_screen"] is True
    assert abs(hit["u"] - 0.5) < 1e-9
    assert abs(hit["v"] - 0.5) < 1e-9
    assert abs(hit["x"] - (960 - 1) / 2) < 1e-6
    assert abs(hit["y"] - (1080 - 1) / 2) < 1e-6


def test_vr_screenshot_85deg_pinhole_960x1080() -> None:
    w, h = 960, 1080
    bounds = screenshot_pinhole_bounds(STEAM_FRAME_DEFAULT_PROJECTION, w, h)
    v_half = math.tan(math.radians(85.0) * 0.5)
    h_half = v_half * (w / h)
    assert abs(bounds["top"] + v_half) < 1e-12
    assert abs(bounds["bottom"] - v_half) < 1e-12
    assert abs(bounds["left"] + h_half) < 1e-12
    assert abs(bounds["right"] - h_half) < 1e-12
    assert bounds["eye_to_head_x"] == 0.0
    # Square pixels: horizontal FOV is narrower than 85° on a 960x1080 frame.
    h_fov = math.degrees(2.0 * math.atan(h_half))
    assert 75.0 < h_fov < 85.0
    hmd = IDENTITY
    right_edge = project_world_point_to_fov(
        (h_half, 0.0, -1.0), hmd, STEAM_FRAME_DEFAULT_PROJECTION, w, h, cropped_16_9=False,
        use_screenshot_fov=True,
    )
    top_edge = project_world_point_to_fov(
        (0.0, v_half, -1.0), hmd, STEAM_FRAME_DEFAULT_PROJECTION, w, h, cropped_16_9=False,
        use_screenshot_fov=True,
    )
    assert abs(right_edge["u"] - 1.0) < 1e-6
    assert abs(right_edge["v"] - 0.5) < 1e-6
    assert abs(top_edge["v"] - 0.0) < 1e-6
    assert abs(top_edge["u"] - 0.5) < 1e-6
    # GetProjectionRaw still shifts a head-axis point off center; screenshot FOV does not.
    raw = project_world_point_to_fov(
        (0.0, 0.0, -1.0), hmd, STEAM_FRAME_DEFAULT_PROJECTION, w, h, cropped_16_9=False,
        use_screenshot_fov=False,
    )
    shot = project_world_point_to_fov(
        (0.0, 0.0, -1.0), hmd, STEAM_FRAME_DEFAULT_PROJECTION, w, h, cropped_16_9=False,
        use_screenshot_fov=True,
    )
    assert shot["u"] == 0.5 and shot["v"] == 0.5
    assert raw["u"] != shot["u"] or raw["v"] != shot["v"]


def test_square_screenshot_uses_horizontal_fov() -> None:
    bounds = screenshot_pinhole_bounds(
        {"screenshot_fov_h_deg": 90.0, "screenshot_fov_v_deg": 60.0}, 512, 512
    )
    h_half = math.tan(math.radians(90.0) * 0.5)
    v_half = math.tan(math.radians(60.0) * 0.5)
    assert abs(bounds["right"] - h_half) < 1e-12
    assert abs(bounds["bottom"] - v_half) < 1e-12


def test_annotation_skips_offscreen(tmp_path: Path) -> None:
    src = tmp_path / "fov.png"
    dest = tmp_path / "ann.png"
    _gradient_png(src)
    before = src.read_bytes()
    meta = annotate_fov_png(src, dest, {"x": 10, "y": 10, "on_screen": False})
    assert meta["annotated"] is False
    assert dest.exists()
    assert dest.read_bytes().startswith(b"\x89PNG")
    # Copy without a reticle: source gradient red channel is preserved at center.
    _w, _h, rgba = read_png_rgba(dest)
    center = (60 * 200 + 100) * 4
    assert rgba[center] > 100
    assert before.startswith(b"\x89PNG")


def _yaw_matrix(yaw_rad: float, x: float = 0.0, y: float = 1.6, z: float = 0.0) -> list[list[float]]:
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)
    return [
        [c, 0.0, s, x],
        [0.0, 1.0, 0.0, y],
        [-s, 0.0, c, z],
    ]


def test_eye_world_round_trip() -> None:
    matrix = _yaw_matrix(math.radians(35.0), x=0.4, y=1.55, z=-0.2)
    original = (0.15, 0.4, -1.3)
    eye = world_to_eye(original, matrix, -0.03478)
    back = eye_to_world(eye, matrix, -0.03478)
    assert abs(back[0] - original[0]) < 1e-9
    assert abs(back[1] - original[1]) < 1e-9
    assert abs(back[2] - original[2]) < 1e-9


def test_unproject_inverts_screenshot_pinhole() -> None:
    w, h = 960, 1080
    matrix = _yaw_matrix(math.radians(28.0), x=0.25, y=1.7, z=0.4)
    point = {"x": 0.25 - math.sin(math.radians(28.0)) * 1.4, "y": 1.85, "z": 0.4 - math.cos(math.radians(28.0)) * 1.4}
    projected = project_world_point_to_fov(
        point,
        matrix,
        STEAM_FRAME_DEFAULT_PROJECTION,
        w,
        h,
        cropped_16_9=False,
        use_screenshot_fov=True,
    )
    assert projected["on_screen"] is True
    recovered = unproject_fov_to_world(
        projected["u"],
        projected["v"],
        projected["depth_m"],
        matrix,
        STEAM_FRAME_DEFAULT_PROJECTION,
        w,
        h,
        cropped_16_9=False,
        use_screenshot_fov=True,
    )
    assert recovered["valid"] is True
    assert abs(recovered["x"] - point["x"]) < 1e-9
    assert abs(recovered["y"] - point["y"]) < 1e-9
    assert abs(recovered["z"] - point["z"]) < 1e-9


def test_unproject_pixel_matches_normalized() -> None:
    w, h = 200, 180
    matrix = IDENTITY
    hit = unproject_fov_to_world(
        0.25,
        0.75,
        2.0,
        matrix,
        STEAM_FRAME_DEFAULT_PROJECTION,
        w,
        h,
        cropped_16_9=False,
        use_screenshot_fov=True,
    )
    px = unproject_fov_to_world(
        0.25 * (w - 1),
        0.75 * (h - 1),
        2.0,
        matrix,
        STEAM_FRAME_DEFAULT_PROJECTION,
        w,
        h,
        cropped_16_9=False,
        use_screenshot_fov=True,
        pixel=True,
    )
    assert abs(hit["x"] - px["x"]) < 1e-9
    assert abs(hit["y"] - px["y"]) < 1e-9
    assert abs(hit["z"] - px["z"]) < 1e-9
