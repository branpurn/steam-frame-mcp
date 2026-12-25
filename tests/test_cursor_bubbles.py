from pathlib import Path

import pytest

from steam_frame_mcp import tools
from steam_frame_mcp.daemon_client import DaemonClient
from tests.mock_daemon import MockDaemon


@pytest.fixture
def mock_client(tmp_path: Path):
    sock = str(tmp_path / "bubble-tools.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    client = DaemonClient(socket_path=sock)
    tools.set_client(client)
    try:
        yield client
    finally:
        tools.set_client(None)
        daemon.stop()


def test_cursor_bubble_kinds_and_clear(mock_client: DaemonClient) -> None:
    reply = tools.cursor_bubble("Hello from the overlay", kind="reply")
    assert reply["ok"] is True
    assert reply["active_count"] == 1
    assert reply["bubbles"][0]["kind"] == "reply"
    assert reply["bubbles"][0]["ttl_s"] == 12.0

    thought = tools.cursor_bubble("checking depth", kind="thought")
    assert thought["ok"] is True
    assert thought["active_count"] == 2
    assert thought["bubbles"][-1]["kind"] == "thought"
    assert thought["bubbles"][-1]["ttl_s"] == 5.0

    typing = tools.cursor_bubble(kind="typing")
    assert typing["ok"] is True
    assert typing["bubbles"][-1]["kind"] == "typing"
    assert typing["bubbles"][-1]["text"] == "• • •"

    replaced = tools.cursor_bubble("done", kind="reply")
    assert replaced["ok"] is True
    assert all(item["kind"] != "typing" for item in replaced["bubbles"])
    assert replaced["bubbles"][-1]["kind"] == "reply"

    state = tools.get_spatial_state()
    assert state["cursor_bubbles"]["count"] == replaced["active_count"]
    assert state["cursor"]["bubble_count"] == replaced["active_count"]

    cleared = tools.cursor_bubble(clear=True)
    assert cleared["ok"] is True
    assert cleared["active_count"] == 0
    assert cleared["bubbles"] == []


def test_cursor_bubble_validation(mock_client: DaemonClient) -> None:
    missing = tools.cursor_bubble("", kind="reply")
    assert missing["ok"] is False
    assert "text" in missing["error"]

    bad_kind = tools.cursor_bubble("hi", kind="whisper")
    assert bad_kind["ok"] is False
    assert "kind" in bad_kind["error"]

    bad_ttl = tools.cursor_bubble("hi", ttl_s=-1)
    assert bad_ttl["ok"] is False
    assert "ttl_s" in bad_ttl["error"]


def test_cursor_glide_thought(mock_client: DaemonClient) -> None:
    glide = tools.cursor_glide(
        x=0.2, y=1.4, z=-0.8, thought="heading over", thought_ttl_s=4.0
    )
    assert glide["ok"] is True
    assert glide["active_count"] == 1
    assert glide["bubbles"][0]["kind"] == "thought"
    assert glide["bubbles"][0]["text"] == "heading over"
    assert glide["bubbles"][0]["ttl_s"] == 4.0

    hidden = tools.cursor_hide()
    assert hidden["ok"] is True
    state = tools.get_spatial_state()
    assert state["cursor_bubbles"]["count"] == 0


def test_cursor_bubble_never_shows_without_cursor(tmp_path: Path) -> None:
    sock = str(tmp_path / "bubble-cursor.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    client = DaemonClient(socket_path=sock)
    tools.set_client(client)
    try:
        assert daemon.cursor["visible"] is False
        shown = tools.cursor_bubble("hello from nowhere", kind="reply")
        assert shown["ok"] is True
        assert shown["visible"] is True
        assert shown["active_count"] == 1
        state = tools.get_spatial_state()
        assert state["cursor"]["visible"] is True
        assert state["cursor"]["alpha"] == 1.0
        assert state["cursor_bubbles"]["visible"] is True
        assert state["cursor_bubbles"]["count"] == 1

        hidden = tools.cursor_hide()
        assert hidden["ok"] is True
        assert tools.get_spatial_state()["cursor"]["visible"] is False
        assert tools.get_spatial_state()["cursor_bubbles"]["count"] == 0

        typing = tools.cursor_bubble(kind="typing")
        assert typing["ok"] is True
        revived = tools.get_spatial_state()
        assert revived["cursor"]["visible"] is True
        assert revived["cursor_bubbles"]["visible"] is True
        assert revived["cursor_bubbles"]["count"] == 1
    finally:
        tools.set_client(None)
        daemon.stop()


def test_cursor_bubble_stack_cap(tmp_path: Path) -> None:
    sock = str(tmp_path / "bubbles.sock")
    daemon = MockDaemon(sock)
    daemon.start()
    client = DaemonClient(socket_path=sock)
    tools.set_client(client)
    try:
        for i in range(4):
            tools.cursor_bubble(f"line {i}", kind="reply")
        state = tools.get_spatial_state()
        assert state["cursor_bubbles"]["count"] == 3
        texts = [item["text"] for item in state["cursor_bubbles"]["bubbles"]]
        assert texts == ["line 1", "line 2", "line 3"]
    finally:
        tools.set_client(None)
        daemon.stop()
