"""HMD FOV projection and HeadsetView laser annotation (pure Python, Pillow optional)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from steam_frame_mcp.capture import downscale_rgba, read_png_rgba, write_png_rgba

# Hardware-verified Steam Frame defaults (SteamVR 2.19.7).
STEAM_FRAME_DEFAULT_PROJECTION: dict[str, Any] = {
    "left_eye": {
        "left": -1.670,
        "right": 1.206,
        "top": -1.722,
        "bottom": 1.175,
        "eye_to_head_x": -0.03478,
    },
    "right_eye": {
        "left": -1.206,
        "right": 1.670,
        "top": -1.722,
        "bottom": 1.175,
        "eye_to_head_x": 0.03478,
    },
    "screenshot_fov_h_deg": 85.0,
    "screenshot_fov_v_deg": 85.0,
}

CYAN = (0, 245, 255, 255)
GOLD = (255, 196, 32, 255)
BLACK = (0, 0, 0, 255)
WHITE = (255, 255, 255, 255)

VecLike = Mapping[str, float] | Sequence[float]


def _vec3(point: VecLike) -> tuple[float, float, float]:
    if isinstance(point, Mapping):
        return (float(point.get("x", 0.0)), float(point.get("y", 0.0)), float(point.get("z", 0.0)))
    return (float(point[0]), float(point[1]), float(point[2]))


def _eye_bounds(projection: Mapping[str, Any] | None, eye: str) -> dict[str, float]:
    src = projection or STEAM_FRAME_DEFAULT_PROJECTION
    key = "right_eye" if str(eye).lower() == "right" else "left_eye"
    raw = src.get(key) if isinstance(src.get(key), Mapping) else None
    fallback = STEAM_FRAME_DEFAULT_PROJECTION[key]
    base = dict(fallback)
    if isinstance(raw, Mapping):
        for field in ("left", "right", "top", "bottom", "eye_to_head_x"):
            if field in raw:
                base[field] = float(raw[field])
    return base


def _identity_mat() -> list[list[float]]:
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]


def _as_mat34(hmd_matrix: Sequence[Sequence[float]] | None) -> list[list[float]]:
    if not hmd_matrix or len(hmd_matrix) < 3:
        return _identity_mat()
    rows: list[list[float]] = []
    for r in range(3):
        row = list(hmd_matrix[r])
        while len(row) < 4:
            row.append(0.0)
        rows.append([float(row[0]), float(row[1]), float(row[2]), float(row[3])])
    return rows


def world_to_eye(
    point_xyz: VecLike,
    hmd_matrix: Sequence[Sequence[float]] | None,
    eye_to_head_x: float,
) -> tuple[float, float, float]:
    """Standing-space point -> eye space. OpenVR right-handed, local -Z forward."""
    px, py, pz = _vec3(point_xyz)
    m = _as_mat34(hmd_matrix)
    # Eye pose = HMD * T(eye_to_head_x, 0, 0): rotate the IPD offset into standing space.
    ex = m[0][3] + m[0][0] * eye_to_head_x
    ey = m[1][3] + m[1][0] * eye_to_head_x
    ez = m[2][3] + m[2][0] * eye_to_head_x
    dx, dy, dz = px - ex, py - ey, pz - ez
    # Inverse rotation is R^T (rigid body).
    return (
        m[0][0] * dx + m[1][0] * dy + m[2][0] * dz,
        m[0][1] * dx + m[1][1] * dy + m[2][1] * dz,
        m[0][2] * dx + m[1][2] * dy + m[2][2] * dz,
    )


def eye_to_world(
    eye_xyz: VecLike,
    hmd_matrix: Sequence[Sequence[float]] | None,
    eye_to_head_x: float,
) -> tuple[float, float, float]:
    """Eye space -> standing-space. Inverse of ``world_to_eye``."""
    ex, ey, ez = _vec3(eye_xyz)
    m = _as_mat34(hmd_matrix)
    ox = m[0][3] + m[0][0] * eye_to_head_x
    oy = m[1][3] + m[1][0] * eye_to_head_x
    oz = m[2][3] + m[2][0] * eye_to_head_x
    return (
        ox + m[0][0] * ex + m[0][1] * ey + m[0][2] * ez,
        oy + m[1][0] * ex + m[1][1] * ey + m[1][2] * ez,
        oz + m[2][0] * ex + m[2][1] * ey + m[2][2] * ez,
    )


def camera_origin_world(
    hmd_matrix: Sequence[Sequence[float]] | None,
    eye_to_head_x: float = 0.0,
) -> tuple[float, float, float]:
    """Standing-space origin of the projection camera (HMD pose plus IPD offset)."""
    m = _as_mat34(hmd_matrix)
    return (
        m[0][3] + m[0][0] * eye_to_head_x,
        m[1][3] + m[1][0] * eye_to_head_x,
        m[2][3] + m[2][0] * eye_to_head_x,
    )


def cropped_16_9_for_source(source: str | None) -> bool:
    """HeadsetView and V4L2 are 16:9 crops; IVRScreenshots preview is 960x1080 single-eye."""
    return str(source or "") in ("headset_view", "v4l2")


def uses_screenshot_fov(source: str | None, projection: Mapping[str, Any] | None = None) -> bool:
    """True for IVRScreenshots (symmetric screenshot FOV) rather than raw eye frustums."""
    src = str(source or "")
    if src == "vr_screenshot":
        return True
    if src in ("headset_view", "v4l2"):
        return False
    if not isinstance(projection, Mapping):
        return False
    return "screenshot_fov_h_deg" in projection or "screenshot_fov_v_deg" in projection


def screenshot_pinhole_bounds(
    projection: Mapping[str, Any] | None,
    width: int,
    height: int,
    eye: str = "left",
) -> dict[str, float]:
    """Centered symmetric pinhole tangents from screenshot FOV, square pixels.

    ``v_fov`` is ``screenshot_fov_v_deg``. Horizontal half-angle is ``v_half * (width/height)``
    so pixels stay square. When the frame itself is square, ``screenshot_fov_h_deg`` is used
    directly. Camera origin is the HMD pose (no IPD offset): a point straight ahead of the
    headset projects to image center.
    """
    src = projection if isinstance(projection, Mapping) else STEAM_FRAME_DEFAULT_PROJECTION
    v_fov = float(src.get("screenshot_fov_v_deg", STEAM_FRAME_DEFAULT_PROJECTION["screenshot_fov_v_deg"]))
    h_fov = float(src.get("screenshot_fov_h_deg", STEAM_FRAME_DEFAULT_PROJECTION["screenshot_fov_h_deg"]))
    v_half = math.tan(math.radians(max(1e-3, v_fov)) * 0.5)
    w = max(1, int(width))
    h = max(1, int(height))
    aspect = w / h
    if abs(aspect - 1.0) < 1e-6:
        h_half = math.tan(math.radians(max(1e-3, h_fov)) * 0.5)
    else:
        h_half = v_half * aspect
    # Screenshot pinhole sits on the HMD pose; GetProjectionRaw IPD stays on eye-frustum sources.
    _ = eye
    return {
        "left": -h_half,
        "right": h_half,
        "top": -v_half,
        "bottom": v_half,
        "eye_to_head_x": 0.0,
    }


def _crop_uv_16_9(u: float, v: float, tan_w: float, tan_h: float) -> tuple[float, float]:
    if tan_h <= 1e-8 or tan_w <= 1e-8:
        return u, v
    full_aspect = tan_w / tan_h
    target = 16.0 / 9.0
    if full_aspect > target:
        frac = target / full_aspect
        u0 = (1.0 - frac) / 2.0
        u = (u - u0) / frac
    elif full_aspect < target:
        frac = full_aspect / target
        v0 = (1.0 - frac) / 2.0
        v = (v - v0) / frac
    return u, v


def _uncrop_uv_16_9(u: float, v: float, tan_w: float, tan_h: float) -> tuple[float, float]:
    """Inverse of ``_crop_uv_16_9``: cropped-image uv -> full-frustum uv."""
    if tan_h <= 1e-8 or tan_w <= 1e-8:
        return u, v
    full_aspect = tan_w / tan_h
    target = 16.0 / 9.0
    if full_aspect > target:
        frac = target / full_aspect
        u0 = (1.0 - frac) / 2.0
        u = u0 + u * frac
    elif full_aspect < target:
        frac = full_aspect / target
        v0 = (1.0 - frac) / 2.0
        v = v0 + v * frac
    return u, v


def resolve_image_uv(
    u: float,
    v: float,
    width: int,
    height: int,
    normalized: bool | None = None,
) -> tuple[float, float, float, float]:
    """Map ``(u, v)`` to ``(u_norm, v_norm, x_px, y_px)``.

    When ``normalized`` is None, values inside ``[0, 1]`` are treated as
    normalized image coordinates and anything outside that range as pixels.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    uu, vv = float(u), float(v)
    if normalized is True:
        un, vn = uu, vv
    elif normalized is False:
        un = uu / max(1, w - 1)
        vn = vv / max(1, h - 1)
    elif 0.0 <= uu <= 1.0 and 0.0 <= vv <= 1.0:
        un, vn = uu, vv
    else:
        un = uu / max(1, w - 1)
        vn = vv / max(1, h - 1)
    return un, vn, un * (w - 1), vn * (h - 1)


def project_world_point_to_fov(
    point_xyz: VecLike,
    hmd_matrix: Sequence[Sequence[float]] | None,
    projection: Mapping[str, Any] | None,
    width: int,
    height: int,
    eye: str = "left",
    cropped_16_9: bool = True,
    use_screenshot_fov: bool = False,
) -> dict[str, Any]:
    """Project a standing-space point into mixed-reality pixel space.

    OpenVR GetProjectionRaw left/right are ``x_eye / (-z_eye)``. pfTop/pfBottom
    are DirectX-style Y-down tangents ``y_eye / z_eye``: on Steam Frame
    ``top`` is negative and ``bottom`` is positive, so ``top`` maps to the top
    of the image (v=0) and ``bottom`` to v=1. A point above the HMD
    (y_eye > 0, in front) therefore lands in the upper half (v < 0.5).
    Points with eye-space z >= 0 are behind the camera.

    When ``use_screenshot_fov`` is true (IVRScreenshots ``vr_screenshot``), the
    camera is a centered symmetric pinhole from ``screenshot_fov_*_deg`` instead
    of the asymmetric eye frustum. 3D tip pose composition is unchanged.
    """
    if use_screenshot_fov:
        bounds = screenshot_pinhole_bounds(projection, width, height, eye)
        cropped_16_9 = False
    else:
        bounds = _eye_bounds(projection, eye)
    left = float(bounds["left"])
    right = float(bounds["right"])
    top = float(bounds["top"])
    bottom = float(bounds["bottom"])
    eye_x = float(bounds["eye_to_head_x"])
    ex, ey, ez = world_to_eye(point_xyz, hmd_matrix, eye_x)
    depth_m = -ez
    behind = ez >= -1e-6
    span_x = right - left
    span_y = bottom - top
    if behind or abs(ez) < 1e-8 or abs(span_x) < 1e-8 or abs(span_y) < 1e-8:
        return {
            "x": 0.0,
            "y": 0.0,
            "u": 0.0,
            "v": 0.0,
            "depth_m": depth_m,
            "on_screen": False,
            "eye": "right" if str(eye).lower() == "right" else "left",
        }
    x_ndc = ex / (-ez)
    # DirectX Y-down tangent matching GetProjectionRaw pfTop/pfBottom.
    y_dx = ey / ez
    u = (x_ndc - left) / span_x
    v = (y_dx - top) / span_y
    if cropped_16_9:
        u, v = _crop_uv_16_9(u, v, abs(span_x), abs(span_y))
    w = max(1, int(width))
    h = max(1, int(height))
    x = u * (w - 1)
    y = v * (h - 1)
    on_screen = (not behind) and 0.0 <= u <= 1.0 and 0.0 <= v <= 1.0
    return {
        "x": x,
        "y": y,
        "u": u,
        "v": v,
        "depth_m": depth_m,
        "on_screen": on_screen,
        "eye": "right" if str(eye).lower() == "right" else "left",
    }


def unproject_fov_to_world(
    u: float,
    v: float,
    depth_m: float,
    hmd_matrix: Sequence[Sequence[float]] | None,
    projection: Mapping[str, Any] | None,
    width: int,
    height: int,
    eye: str = "left",
    cropped_16_9: bool = True,
    use_screenshot_fov: bool = False,
    *,
    pixel: bool = False,
) -> dict[str, Any]:
    """Inverse of ``project_world_point_to_fov``.

    ``u, v`` are normalized ``[0, 1]`` unless ``pixel`` is true (then they match
    ``laser_2d['x']`` / ``['y']``). ``depth_m`` is eye-space ``-z`` in metres.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    if pixel:
        u_n = float(u) / max(1, w - 1)
        v_n = float(v) / max(1, h - 1)
    else:
        u_n, v_n = float(u), float(v)
    if use_screenshot_fov:
        bounds = screenshot_pinhole_bounds(projection, w, h, eye)
        cropped_16_9 = False
    else:
        bounds = _eye_bounds(projection, eye)
    left = float(bounds["left"])
    right = float(bounds["right"])
    top = float(bounds["top"])
    bottom = float(bounds["bottom"])
    eye_x = float(bounds["eye_to_head_x"])
    span_x = right - left
    span_y = bottom - top
    if cropped_16_9:
        u_n, v_n = _uncrop_uv_16_9(u_n, v_n, abs(span_x), abs(span_y))
    z = float(depth_m)
    if z <= 1e-8 or abs(span_x) < 1e-8 or abs(span_y) < 1e-8:
        ox, oy, oz = camera_origin_world(hmd_matrix, eye_x)
        return {
            "x": ox,
            "y": oy,
            "z": oz,
            "u": u_n,
            "v": v_n,
            "depth_m": z,
            "valid": False,
            "eye": "right" if str(eye).lower() == "right" else "left",
        }
    x_ndc = left + u_n * span_x
    y_dx = top + v_n * span_y
    ez = -z
    ex = x_ndc * z
    ey = y_dx * ez
    wx, wy, wz = eye_to_world((ex, ey, ez), hmd_matrix, eye_x)
    return {
        "x": wx,
        "y": wy,
        "z": wz,
        "u": u_n,
        "v": v_n,
        "depth_m": z,
        "valid": True,
        "eye": "right" if str(eye).lower() == "right" else "left",
    }


def fov_ray_world(
    u: float,
    v: float,
    hmd_matrix: Sequence[Sequence[float]] | None,
    projection: Mapping[str, Any] | None,
    width: int,
    height: int,
    eye: str = "left",
    cropped_16_9: bool = True,
    use_screenshot_fov: bool = False,
    *,
    pixel: bool = False,
) -> dict[str, Any] | None:
    """Standing-space camera origin and unit ray through image ``(u, v)``."""
    hit = unproject_fov_to_world(
        u,
        v,
        1.0,
        hmd_matrix,
        projection,
        width,
        height,
        eye=eye,
        cropped_16_9=cropped_16_9,
        use_screenshot_fov=use_screenshot_fov,
        pixel=pixel,
    )
    if not hit.get("valid"):
        return None
    if use_screenshot_fov:
        eye_x = 0.0
    else:
        eye_x = float(_eye_bounds(projection, eye)["eye_to_head_x"])
    ox, oy, oz = camera_origin_world(hmd_matrix, eye_x)
    dx, dy, dz = hit["x"] - ox, hit["y"] - oy, hit["z"] - oz
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length < 1e-8:
        return None
    return {
        "origin": {"x": ox, "y": oy, "z": oz},
        "direction": {"x": dx / length, "y": dy / length, "z": dz / length},
        "eye": hit["eye"],
    }


def add_vec(origin: VecLike, direction: VecLike, distance_m: float) -> dict[str, float]:
    ox, oy, oz = _vec3(origin)
    dx, dy, dz = _vec3(direction)
    return {"x": ox + dx * distance_m, "y": oy + dy * distance_m, "z": oz + dz * distance_m}


def _set_pixel(buf: bytearray, width: int, height: int, x: int, y: int, color: tuple[int, int, int, int]) -> None:
    if x < 0 or y < 0 or x >= width or y >= height:
        return
    i = (y * width + x) * 4
    src_a = color[3]
    if src_a >= 255:
        buf[i : i + 4] = bytes(color)
        return
    dst_a = buf[i + 3]
    out_a = src_a + dst_a * (255 - src_a) // 255
    if out_a == 0:
        buf[i : i + 4] = bytes((0, 0, 0, 0))
        return
    inv = 255 - src_a
    buf[i] = (color[0] * src_a + buf[i] * inv) // 255
    buf[i + 1] = (color[1] * src_a + buf[i + 1] * inv) // 255
    buf[i + 2] = (color[2] * src_a + buf[i + 2] * inv) // 255
    buf[i + 3] = out_a


def _draw_disk(
    buf: bytearray,
    width: int,
    height: int,
    cx: int,
    cy: int,
    radius: int,
    color: tuple[int, int, int, int],
    fill: bool,
    thickness: int = 1,
) -> None:
    r2 = radius * radius
    inner = max(0, radius - thickness)
    inner2 = inner * inner
    for y in range(cy - radius, cy + radius + 1):
        for x in range(cx - radius, cx + radius + 1):
            d2 = (x - cx) * (x - cx) + (y - cy) * (y - cy)
            if d2 > r2:
                continue
            if fill or d2 >= inner2:
                _set_pixel(buf, width, height, x, y, color)


def _draw_line(
    buf: bytearray,
    width: int,
    height: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    color: tuple[int, int, int, int],
    thickness: int = 1,
    dashed: bool = False,
) -> None:
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    step = 0
    while True:
        on = (not dashed) or ((step // 4) % 2 == 0)
        if on:
            for oy in range(-thickness // 2, thickness // 2 + 1):
                for ox in range(-thickness // 2, thickness // 2 + 1):
                    _set_pixel(buf, width, height, x + ox, y + oy, color)
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy
        step += 1


def _draw_crosshair(
    buf: bytearray, width: int, height: int, cx: int, cy: int, color: tuple[int, int, int, int]
) -> None:
    # High-contrast reticle: black outline, gold outer plus, cyan inner plus, rings, center dot.
    _draw_disk(buf, width, height, cx, cy, 18, BLACK, fill=False, thickness=3)
    _draw_disk(buf, width, height, cx, cy, 16, GOLD, fill=False, thickness=2)
    _draw_disk(buf, width, height, cx, cy, 10, CYAN, fill=False, thickness=2)
    _draw_line(buf, width, height, cx - 28, cy, cx + 28, cy, BLACK, thickness=5)
    _draw_line(buf, width, height, cx, cy - 28, cx, cy + 28, BLACK, thickness=5)
    _draw_line(buf, width, height, cx - 26, cy, cx + 26, cy, GOLD, thickness=3)
    _draw_line(buf, width, height, cx, cy - 26, cx, cy + 26, GOLD, thickness=3)
    _draw_line(buf, width, height, cx - 16, cy, cx + 16, cy, color, thickness=1)
    _draw_line(buf, width, height, cx, cy - 16, cx, cy + 16, color, thickness=1)
    _draw_disk(buf, width, height, cx, cy, 3, WHITE, fill=True)
    _draw_disk(buf, width, height, cx, cy, 2, CYAN, fill=True)


def _draw_dashed_line_pillow(
    draw: Any,
    origin: tuple[int, int],
    target: tuple[int, int],
    color: tuple[int, int, int, int],
    width: int = 2,
    dash: int = 6,
    gap: int = 6,
) -> None:
    ox, oy = float(origin[0]), float(origin[1])
    cx, cy = float(target[0]), float(target[1])
    dist = ((cx - ox) ** 2 + (cy - oy) ** 2) ** 0.5
    if dist < 1.0:
        return
    dx = (cx - ox) / dist
    dy = (cy - oy) / dist
    t = 0.0
    on = True
    while t < dist:
        seg = float(dash if on else gap)
        t1 = min(dist, t + seg)
        if on:
            draw.line(
                (ox + dx * t, oy + dy * t, ox + dx * t1, oy + dy * t1),
                fill=color,
                width=width,
            )
        t = t1
        on = not on


def _try_pillow_annotate(
    rgba: bytearray,
    width: int,
    height: int,
    target: tuple[int, int],
    origin: tuple[int, int] | None,
    draw_ray: bool,
) -> bool:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return False
    img = Image.frombytes("RGBA", (width, height), bytes(rgba))
    draw = ImageDraw.Draw(img)
    cx, cy = target
    if draw_ray and origin is not None:
        _draw_dashed_line_pillow(draw, origin, (cx, cy), (255, 196, 32, 160), width=2)
    draw.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), outline=BLACK, width=3)
    draw.ellipse((cx - 16, cy - 16, cx + 16, cy + 16), outline=GOLD, width=2)
    draw.ellipse((cx - 10, cy - 10, cx + 10, cy + 10), outline=CYAN, width=2)
    draw.line((cx - 28, cy, cx + 28, cy), fill=BLACK, width=5)
    draw.line((cx, cy - 28, cx, cy + 28), fill=BLACK, width=5)
    draw.line((cx - 26, cy, cx + 26, cy), fill=GOLD, width=3)
    draw.line((cx, cy - 26, cx, cy + 26), fill=GOLD, width=3)
    draw.line((cx - 16, cy, cx + 16, cy), fill=CYAN, width=1)
    draw.line((cx, cy - 16, cx, cy + 16), fill=CYAN, width=1)
    draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=WHITE)
    draw.ellipse((cx - 2, cy - 2, cx + 2, cy + 2), fill=CYAN)
    img_bytes = img.tobytes()
    rgba[:] = img_bytes
    return True


def annotate_fov_png(
    source: Path | str,
    dest: Path | str,
    laser_2d: Mapping[str, Any] | None,
    origin_2d: Mapping[str, Any] | None = None,
    draw_ray: bool = True,
    include_crop: bool = False,
    crop_size: int = 480,
    crop_path: Path | str | None = None,
) -> dict[str, Any]:
    """Draw a cyan/gold laser reticle onto a HeadsetView PNG. Pillow is used when present."""
    src = Path(source)
    out = Path(dest)
    width, height, pixels = read_png_rgba(src)
    buf = bytearray(pixels)
    meta: dict[str, Any] = {
        "width": width,
        "height": height,
        "annotated": False,
        "crop_path": None,
    }
    if not laser_2d or not laser_2d.get("on_screen"):
        write_png_rgba(out, width, height, bytes(buf))
        return meta
    cx = int(round(float(laser_2d["x"])))
    cy = int(round(float(laser_2d["y"])))
    origin_xy: tuple[int, int] | None = None
    if origin_2d and origin_2d.get("on_screen"):
        origin_xy = (int(round(float(origin_2d["x"]))), int(round(float(origin_2d["y"]))))
    if not _try_pillow_annotate(buf, width, height, (cx, cy), origin_xy, draw_ray):
        if draw_ray and origin_xy is not None:
            _draw_line(
                buf,
                width,
                height,
                origin_xy[0],
                origin_xy[1],
                cx,
                cy,
                (255, 196, 32, 160),
                thickness=2,
                dashed=True,
            )
        _draw_crosshair(buf, width, height, cx, cy, CYAN)
    write_png_rgba(out, width, height, bytes(buf))
    meta["annotated"] = True
    if include_crop:
        crop_dest = Path(crop_path) if crop_path else out.with_name(out.stem + "_crop.png")
        half = max(8, crop_size // 2)
        x0 = max(0, min(width - crop_size, cx - half)) if width >= crop_size else 0
        y0 = max(0, min(height - crop_size, cy - half)) if height >= crop_size else 0
        cw = min(crop_size, width)
        ch = min(crop_size, height)
        crop = bytearray(cw * ch * 4)
        for row in range(ch):
            src_off = ((y0 + row) * width + x0) * 4
            dst_off = row * cw * 4
            crop[dst_off : dst_off + cw * 4] = buf[src_off : src_off + cw * 4]
        write_png_rgba(crop_dest, cw, ch, bytes(crop))
        meta["crop_path"] = str(crop_dest)
        meta["crop_width"] = cw
        meta["crop_height"] = ch
    return meta


def scale_laser_2d(laser: Mapping[str, Any] | None, src_w: int, src_h: int, dst_w: int, dst_h: int) -> dict[str, Any] | None:
    if not laser:
        return None
    out = dict(laser)
    if src_w <= 1 or src_h <= 1:
        return out
    sx = (dst_w - 1) / (src_w - 1)
    sy = (dst_h - 1) / (src_h - 1)
    out["x"] = float(laser.get("x", 0.0)) * sx
    out["y"] = float(laser.get("y", 0.0)) * sy
    return out


def maybe_downscale_png(path: Path, max_width: int) -> tuple[int, int]:
    width, height, rgba = read_png_rgba(path)
    new_w, new_h, scaled = downscale_rgba(rgba, width, height, max_width)
    if (new_w, new_h) != (width, height):
        write_png_rgba(path, new_w, new_h, scaled)
    return new_w, new_h
