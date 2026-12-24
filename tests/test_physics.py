from pathlib import Path

from steam_frame_mcp import tools
from steam_frame_mcp.daemon_client import DaemonClient
from tests.mock_daemon import MockDaemon


def test_spawn_physics_and_impulse(tmp_path: Path) -> None:
    sock = str(tmp_path / "phys.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        spawned = tools.spawn_3d_model(
            "unit_cube",
            x=0.0,
            y=1.0,
            z=0.0,
            scale=0.2,
            physics=True,
            mass=1.0,
            restitution=0.45,
            friction=0.6,
            velocity=[0.0, 0.0, 0.0],
            move_cursor=False,
        )
        assert spawned["ok"] is True
        assert spawned["model"]["physics"] is True
        assert spawned["model"]["mass"] == 1.0
        tossed = tools.apply_impulse(spawned["id"], [0.0, 3.0, 0.0])
        assert tossed["ok"] is True
        assert tossed["sleeping"] is False
        assert tossed["velocity"][1] == 3.0
        updated = tools.set_object_physics(spawned["id"], mass=2.0, restitution=0.2)
        assert updated["ok"] is True
        assert updated["model"]["mass"] == 2.0
    finally:
        tools.set_client(None)
        daemon.stop()


def test_spawn_3d_model_obj_aabb_and_surface_id(tmp_path: Path) -> None:
    ball_obj = tmp_path / "ball.obj"
    ball_obj.write_text(
        "v -0.0335 -0.0335 -0.0335\nv 0.0335 0.0335 0.0335\n",
        encoding="utf-8",
    )
    mug_obj = tmp_path / "mug.obj"
    mug_obj.write_text(
        "v -0.05 0.0 -0.05\nv 0.05 0.24 0.05\n",
        encoding="utf-8",
    )

    sock = str(tmp_path / "surf.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    tools.set_client(DaemonClient(socket_path=sock))
    try:
        # Missing surface_id returns error cleanly
        missing = tools.spawn_3d_model(
            str(ball_obj),
            scale=1.0,
            surface_id="nearest",
            move_cursor=False,
        )
        assert missing["ok"] is False

        # Register two surfaces directly on mock daemon
        daemon.surfaces["desk-near"] = {
            "id": "desk-near",
            "name": "desk-near",
            "x": 0.0,
            "y": 0.75,
            "z": -0.5,
            "width_m": 1.0,
            "depth_m": 0.6,
            "yaw_rad": 0.0,
        }
        daemon.surfaces["desk-far"] = {
            "id": "desk-far",
            "name": "desk-far",
            "x": 2.5,
            "y": 0.90,
            "z": -2.5,
            "width_m": 1.0,
            "depth_m": 0.6,
            "yaw_rad": 0.0,
        }

        # Center-pivoted real-size ball at scale=1.0 lands flush on nearest surface
        spawned_ball = tools.spawn_3d_model(
            str(ball_obj),
            scale=1.0,
            surface_id="nearest",
            physics=True,
            move_cursor=False,
        )
        assert spawned_ball["ok"] is True
        assert spawned_ball["surface_id"] == "desk-near"
        assert abs(spawned_ball["model"]["y"] - (0.75 + 0.0335)) < 1e-4
        assert abs(spawned_ball["model"]["bottom_offset_y"] - 0.0335) < 1e-4

        # Bottom-pivoted mug on explicit surface lands flush at surface.y
        spawned_mug = tools.spawn_3d_model(
            str(mug_obj),
            scale=0.5,
            x=2.6,
            surface_id="desk-far",
            move_cursor=False,
        )
        assert spawned_mug["ok"] is True
        assert spawned_mug["surface_id"] == "desk-far"
        assert abs(spawned_mug["model"]["x"] - 2.6) < 1e-4
        assert abs(spawned_mug["model"]["y"] - 0.90) < 1e-4
        assert abs(spawned_mug["model"]["bottom_offset_y"] - 0.0) < 1e-5
    finally:
        tools.set_client(None)
        daemon.stop()
