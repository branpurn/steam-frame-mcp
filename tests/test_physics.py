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
