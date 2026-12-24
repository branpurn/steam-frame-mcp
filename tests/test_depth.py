from pathlib import Path

from steam_frame_mcp.capture import write_png_rgba
from steam_frame_mcp.depth import (
    DEFAULT_BASELINE_M,
    disparity_to_depth_m,
    focal_px,
    measure_stereo_depth,
    split_sbs,
    stereo_baseline_m,
)
from steam_frame_mcp.fov import STEAM_FRAME_DEFAULT_PROJECTION


def _sbs_bar(half_w: int, height: int, left_x: int, shift: int, bar_w: int = 6) -> tuple[int, int, bytes]:
    width = half_w * 2
    pixels = bytearray(width * height * 4)
    right_x = left_x - shift
    for y in range(height):
        for x in range(half_w):
            on_l = abs(x - left_x) <= bar_w
            on_r = abs(x - right_x) <= bar_w
            i_l = (y * width + x) * 4
            i_r = (y * width + half_w + x) * 4
            pixels[i_l : i_l + 4] = bytes((240, 240, 240, 255) if on_l else (20, 20, 24, 255))
            pixels[i_r : i_r + 4] = bytes((240, 240, 240, 255) if on_r else (20, 20, 24, 255))
    return width, height, bytes(pixels)


def test_split_sbs_halves() -> None:
    w, h, rgba = _sbs_bar(64, 48, 40, 8)
    split = split_sbs(rgba, w, h)
    assert split is not None
    left, right, half_w, half_h = split
    assert (half_w, half_h) == (64, 48)
    assert len(left) == 64 * 48 * 4
    assert len(right) == len(left)


def test_stereo_recovers_metric_depth(tmp_path: Path) -> None:
    half_w, height = 160, 180
    shift = 20
    left_x = 90
    w, h, rgba = _sbs_bar(half_w, height, left_x, shift, bar_w=1)
    path = tmp_path / "stereo.png"
    write_png_rgba(path, w, h, rgba)
    f = focal_px(height, 85.0)
    expected_z = disparity_to_depth_m(float(shift), f, DEFAULT_BASELINE_M)
    assert expected_z is not None
    result = measure_stereo_depth(path, pixel=(left_x, height // 2), v_fov_deg=85.0)
    assert result is not None
    assert result["method"] == "stereo_disparity"
    assert result["pixel"][0] == left_x
    assert abs(result["disparity_px"] - shift) <= 1.0
    assert abs(result["distance_m"] - expected_z) / expected_z < 0.08
    assert 0.15 <= result["distance_m"] <= 10.0
    assert result["confidence"] > 0.25


def test_ipd_baseline_from_projection() -> None:
    b = stereo_baseline_m(STEAM_FRAME_DEFAULT_PROJECTION)
    assert abs(b - 0.06956) < 1e-4


def test_blank_and_textureless_fallback(tmp_path: Path) -> None:
    path = tmp_path / "blank.png"
    w, h = 64, 48
    flat = bytes([8, 16, 48, 255] * (w * h))
    write_png_rgba(path, w, h, flat)
    assert measure_stereo_depth(path, pixel=(16, 24)) is None
    missing = tmp_path / "nope.png"
    assert measure_stereo_depth(missing) is None
    # Uniform SBS: no texture, NCC variance collapses.
    sbs = bytes([40, 40, 40, 255] * (128 * 48))
    tex = tmp_path / "flat_sbs.png"
    write_png_rgba(tex, 128, 48, sbs)
    assert measure_stereo_depth(tex, pixel=(32, 24), v_fov_deg=85.0) is None
