"""Stereo-disparity metric depth from IVRScreenshots side-by-side PNGs.

Pure Python (optional NumPy). No OpenCV. Pillow is not required; PNG decode
uses the existing ``capture.read_png_rgba`` helper.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from steam_frame_mcp.capture import png_is_blank, read_png_rgba
from steam_frame_mcp.fov import STEAM_FRAME_DEFAULT_PROJECTION

DEFAULT_BASELINE_M = 0.064
DEPTH_MIN_M = 0.15
DEPTH_MAX_M = 10.0
WINDOW_RADIUS = 3
MIN_CONFIDENCE = 0.25
_GRAY_EPS = 1e-6


def focal_px(height: int, v_fov_deg: float = 85.0) -> float:
    """Pinhole focal length in pixels from vertical screenshot FOV and image height."""
    half = max(1, int(height)) * 0.5
    return half / math.tan(math.radians(max(1e-3, float(v_fov_deg))) * 0.5)


def stereo_baseline_m(projection: Mapping[str, Any] | None) -> float:
    """Passthrough / IPD baseline in metres. Falls back to 0.064 m."""
    if isinstance(projection, Mapping):
        left = projection.get("left_eye")
        right = projection.get("right_eye")
        if isinstance(left, Mapping) and isinstance(right, Mapping):
            try:
                baseline = abs(float(right.get("eye_to_head_x", 0.0)) - float(left.get("eye_to_head_x", 0.0)))
            except (TypeError, ValueError):
                baseline = 0.0
            if 0.04 <= baseline <= 0.09:
                return baseline
    return DEFAULT_BASELINE_M


def split_sbs(
    rgba: bytes, width: int, height: int
) -> tuple[bytes, bytes, int, int] | None:
    """Split a side-by-side stereo PNG into left/right halves (W/2 x H)."""
    if width < 4 or height < 4 or width % 2 != 0:
        return None
    half_w = width // 2
    left = bytearray(half_w * height * 4)
    right = bytearray(half_w * height * 4)
    row_bytes = width * 4
    half_bytes = half_w * 4
    for y in range(height):
        src = y * row_bytes
        dst = y * half_bytes
        left[dst : dst + half_bytes] = rgba[src : src + half_bytes]
        right[dst : dst + half_bytes] = rgba[src + half_bytes : src + row_bytes]
    return bytes(left), bytes(right), half_w, height


def _luma(rgba: bytes, width: int, x: int, y: int) -> float:
    i = (y * width + x) * 4
    return 0.299 * rgba[i] + 0.587 * rgba[i + 1] + 0.114 * rgba[i + 2]


def _window_stats(
    rgba: bytes, width: int, height: int, cx: int, cy: int, radius: int
) -> tuple[list[float], float, float] | None:
    samples: list[float] = []
    for oy in range(-radius, radius + 1):
        y = cy + oy
        if y < 0 or y >= height:
            return None
        for ox in range(-radius, radius + 1):
            x = cx + ox
            if x < 0 or x >= width:
                return None
            samples.append(_luma(rgba, width, x, y))
    mean = sum(samples) / len(samples)
    var = sum((v - mean) ** 2 for v in samples)
    return samples, mean, var


def _ncc(a: Sequence[float], a_mean: float, a_var: float, b: Sequence[float], b_mean: float, b_var: float) -> float:
    if a_var < _GRAY_EPS or b_var < _GRAY_EPS:
        return 0.0
    num = sum((x - a_mean) * (y - b_mean) for x, y in zip(a, b, strict=True))
    den = math.sqrt(a_var * b_var)
    if den < _GRAY_EPS:
        return 0.0
    return max(-1.0, min(1.0, num / den))


def _sad(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True))


def estimate_disparity(
    left: bytes,
    right: bytes,
    width: int,
    height: int,
    u: int,
    v: int,
    *,
    window_radius: int = WINDOW_RADIUS,
    max_disp: int | None = None,
) -> dict[str, Any] | None:
    """Horizontal NCC/SAD disparity along the epipolar row at pixel (u, v) in the left eye."""
    if width < 8 or height < 8:
        return None
    radius = max(1, int(window_radius))
    cx = int(u)
    cy = int(v)
    if cx < radius or cx >= width - radius or cy < radius or cy >= height - radius:
        cx = min(max(cx, radius), width - radius - 1)
        cy = min(max(cy, radius), height - radius - 1)
    left_win = _window_stats(left, width, height, cx, cy, radius)
    if left_win is None:
        return None
    left_samples, left_mean, left_var = left_win
    if left_var < _GRAY_EPS:
        return None

    d_max = int(max_disp) if max_disp is not None else min(width - 2 * radius - 1, max(8, cx - radius))
    d_max = min(d_max, cx - radius)
    if d_max < 1:
        return None

    best_d = 0
    best_ncc = -1.0
    second_ncc = -1.0
    best_sad = float("inf")
    for d in range(1, d_max + 1):
        rx = cx - d
        right_win = _window_stats(right, width, height, rx, cy, radius)
        if right_win is None:
            continue
        right_samples, right_mean, right_var = right_win
        ncc = _ncc(left_samples, left_mean, left_var, right_samples, right_mean, right_var)
        sad = _sad(left_samples, right_samples)
        if ncc > best_ncc or (ncc == best_ncc and sad < best_sad):
            second_ncc = best_ncc
            best_ncc = ncc
            best_sad = sad
            best_d = d
        elif ncc > second_ncc:
            second_ncc = ncc

    if best_d <= 0 or best_ncc < MIN_CONFIDENCE:
        return None
    peak = (best_ncc - max(second_ncc, 0.0)) / (best_ncc + 1e-6)
    confidence = max(0.0, min(1.0, 0.5 * (best_ncc + 1.0) * (0.35 + 0.65 * peak)))
    if confidence < MIN_CONFIDENCE:
        return None
    return {
        "disparity_px": float(best_d),
        "confidence": float(confidence),
        "ncc": float(best_ncc),
        "pixel": [cx, cy],
    }


def disparity_to_depth_m(disparity_px: float, f_px: float, baseline_m: float) -> float | None:
    if disparity_px <= 1e-6 or f_px <= 1e-6 or baseline_m <= 1e-6:
        return None
    z = (f_px * baseline_m) / disparity_px
    if z < DEPTH_MIN_M or z > DEPTH_MAX_M:
        return None
    return z


def measure_stereo_depth_rgba(
    left: bytes,
    right: bytes,
    width: int,
    height: int,
    pixel: Sequence[float] | None = None,
    projection: Mapping[str, Any] | None = None,
    v_fov_deg: float | None = None,
) -> dict[str, Any] | None:
    """Estimate metric depth at ``pixel`` from already-split left/right RGBA buffers."""
    if width < 8 or height < 8:
        return None
    if pixel is None:
        u, v = (width - 1) / 2.0, (height - 1) / 2.0
    else:
        u, v = float(pixel[0]), float(pixel[1])
    src = projection if isinstance(projection, Mapping) else STEAM_FRAME_DEFAULT_PROJECTION
    fov = float(v_fov_deg) if v_fov_deg is not None else float(src.get("screenshot_fov_v_deg", 85.0))
    f_px = focal_px(height, fov)
    baseline = stereo_baseline_m(projection)
    d_max = int(min(width - 1, math.ceil((f_px * baseline) / DEPTH_MIN_M)))
    match = estimate_disparity(
        left, right, width, height, int(round(u)), int(round(v)), max_disp=d_max
    )
    if not match:
        return None
    z = disparity_to_depth_m(match["disparity_px"], f_px, baseline)
    if z is None:
        return None
    return {
        "distance_m": z,
        "disparity_px": match["disparity_px"],
        "confidence": match["confidence"],
        "method": "stereo_disparity",
        "pixel": match["pixel"],
        "focal_px": f_px,
        "baseline_m": baseline,
        "ncc": match.get("ncc"),
    }


def _spiral_pixels(cx: int, cy: int, radius: int, width: int, height: int):
    yield cx, cy
    for r in range(1, max(0, int(radius)) + 1):
        for oy in range(-r, r + 1):
            for ox in range(-r, r + 1):
                if max(abs(ox), abs(oy)) != r:
                    continue
                x, y = cx + ox, cy + oy
                if 0 <= x < width and 0 <= y < height:
                    yield x, y


def sample_stereo_depth(
    left: bytes,
    right: bytes,
    width: int,
    height: int,
    u: float,
    v: float,
    *,
    projection: Mapping[str, Any] | None = None,
    v_fov_deg: float | None = None,
    radius_px: int = 2,
) -> dict[str, Any] | None:
    """Depth at ``(u, v)`` with a small neighborhood fallback for invalid disparity."""
    cx = int(round(float(u)))
    cy = int(round(float(v)))
    best: dict[str, Any] | None = None
    for x, y in _spiral_pixels(cx, cy, radius_px, width, height):
        hit = measure_stereo_depth_rgba(
            left,
            right,
            width,
            height,
            pixel=(x, y),
            projection=projection,
            v_fov_deg=v_fov_deg,
        )
        if hit is None:
            continue
        if best is None or float(hit["confidence"]) > float(best["confidence"]):
            best = hit
            if x == cx and y == cy and float(hit["confidence"]) >= 0.45:
                return hit
    return best


def build_depth_grid(
    left: bytes,
    right: bytes,
    width: int,
    height: int,
    *,
    grid_w: int = 8,
    grid_h: int = 8,
    projection: Mapping[str, Any] | None = None,
    v_fov_deg: float | None = None,
) -> list[dict[str, Any]]:
    """Sparse cached depth map sampled on a uniform grid of the left eye."""
    gw = max(2, int(grid_w))
    gh = max(2, int(grid_h))
    cells: list[dict[str, Any]] = []
    for iy in range(gh):
        v = (iy + 0.5) / gh * (height - 1)
        for ix in range(gw):
            u = (ix + 0.5) / gw * (width - 1)
            hit = measure_stereo_depth_rgba(
                left,
                right,
                width,
                height,
                pixel=(u, v),
                projection=projection,
                v_fov_deg=v_fov_deg,
            )
            if hit is None:
                continue
            cells.append(
                {
                    "u": float(u) / max(1, width - 1),
                    "v": float(v) / max(1, height - 1),
                    "pixel": hit["pixel"],
                    "distance_m": hit["distance_m"],
                    "confidence": hit["confidence"],
                    "disparity_px": hit["disparity_px"],
                }
            )
    return cells


def nearest_grid_depth(
    grid: Sequence[Mapping[str, Any]] | None,
    u_norm: float,
    v_norm: float,
    max_dist: float = 0.12,
) -> dict[str, Any] | None:
    """Pick the nearest valid cell in a sparse depth grid (normalized uv)."""
    if not grid:
        return None
    best = None
    best_d = float("inf")
    for cell in grid:
        du = float(cell.get("u", 0.0)) - u_norm
        dv = float(cell.get("v", 0.0)) - v_norm
        dist = math.hypot(du, dv)
        if dist < best_d:
            best_d = dist
            best = cell
    if best is None or best_d > max_dist:
        return None
    return dict(best)


def measure_stereo_depth(
    stereo_path: Path | str | None,
    pixel: Sequence[float] | None = None,
    projection: Mapping[str, Any] | None = None,
    v_fov_deg: float | None = None,
) -> dict[str, Any] | None:
    """Estimate metric depth at ``pixel`` (left-eye u, v) from a SBS stereo PNG.

    Returns ``None`` when the stereo image is missing, blank, textureless, or
    the recovered depth is outside ``0.15 m .. 10.0 m``.
    """
    if not stereo_path:
        return None
    path = Path(stereo_path)
    if not path.is_file():
        return None
    if png_is_blank(path):
        return None
    try:
        width, height, rgba = read_png_rgba(path)
    except (OSError, ValueError):
        return None
    split = split_sbs(rgba, width, height)
    if split is None:
        return None
    left, right, half_w, half_h = split
    return measure_stereo_depth_rgba(
        left,
        right,
        half_w,
        half_h,
        pixel=pixel,
        projection=projection,
        v_fov_deg=v_fov_deg,
    )


def unlink_quiet(path: Path | str | None) -> None:
    if not path:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
