from __future__ import annotations

import math
from pathlib import Path

from steam_frame_mcp import tools
from steam_frame_mcp.daemon_client import DaemonClient
from tests.mock_daemon import MockDaemon


def _rotate_yaw(x: float, z: float, yaw: float) -> tuple[float, float]:
    c = math.cos(yaw)
    s = math.sin(yaw)
    return x * c - z * s, x * s + z * c


def surface_corners(cx: float, cy: float, cz: float, width: float, depth: float, yaw: float):
    hx, hz = width / 2.0, depth / 2.0
    local = ((hx, hz), (hx, -hz), (-hx, -hz), (-hx, hz))
    out = []
    for lx, lz in local:
        wx, wz = _rotate_yaw(lx, lz, yaw)
        out.append((cx + wx, cy, cz + wz))
    return out


def resize_surface_corner(cx, cy, cz, width, depth, yaw, corner, px, pz):
    corners = surface_corners(cx, cy, cz, width, depth, yaw)
    fixed = corners[(corner + 2) % 4]
    ncx = (fixed[0] + px) / 2.0
    ncz = (fixed[2] + pz) / 2.0
    lx, lz = _rotate_yaw(px - ncx, pz - ncz, -yaw)
    return ncx, cy, ncz, max(0.08, abs(lx) * 2.0), max(0.08, abs(lz) * 2.0)


def test_corner_handle_drag_resize_math() -> None:
    ncx, ncy, ncz, width, depth = resize_surface_corner(
        0.0, 0.8, 0.0, 0.8, 0.5, 0.0, 0, 0.6, 0.4
    )
    assert ncy == 0.8
    assert abs(ncx - 0.1) < 1e-9
    assert abs(ncz - 0.075) < 1e-9
    assert abs(width - 1.0) < 1e-9
    assert abs(depth - 0.65) < 1e-9
    corners = surface_corners(0.0, 0.8, 0.0, 0.8, 0.5, 0.0)
    assert abs(corners[0][0] - 0.4) < 1e-9
    assert abs(corners[2][0] + 0.4) < 1e-9


def test_mark_list_remove_surfaces(tmp_path: Path) -> None:
    sock = str(tmp_path / "surfaces.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        marked = tools.mark_surface("desk", hand="right", width_m=0.8, depth_m=0.5)
        assert marked["ok"] is True
        assert marked["surface"]["name"] == "desk"
        listed = tools.list_surfaces()
        assert listed["ok"] is True
        assert len(listed["surfaces"]) == 1
        state = tools.get_spatial_state()
        assert len(state["surfaces"]) == 1
        removed = tools.remove_surface(marked["id"])
        assert removed["ok"] is True
        assert tools.list_surfaces()["surfaces"] == []
        assert tools.get_spatial_state()["surfaces"] == []
    finally:
        tools.set_client(None)
        daemon.stop()
