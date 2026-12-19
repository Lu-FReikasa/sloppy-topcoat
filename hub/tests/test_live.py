import asyncio
import uuid

import pytest

from topcoat_hub.api.gui import sse_stream
from topcoat_hub.live import EventBus, NodeOffline, NodeSession, NodeSessions


async def test_bus_fans_out_and_drops_oldest_when_full() -> None:
    bus = EventBus(queue_size=2)
    a, b = bus.subscribe(), bus.subscribe()
    for i in range(3):
        bus.publish("node_updated", {"i": i})
    assert [a.get_nowait()[1]["i"] for _ in range(2)] == [1, 2]
    assert b.qsize() == 2
    bus.unsubscribe(a)
    assert bus.subscriber_count == 1


async def test_sse_stream_frames_and_keepalive() -> None:
    bus = EventBus()
    disconnected = False

    async def is_disconnected() -> bool:
        return disconnected

    gen = sse_stream(bus, is_disconnected, keepalive_seconds=0.05)
    assert (await anext(gen)).startswith("retry: 3000")
    assert bus.subscriber_count == 1
    assert await anext(gen) == ": ping\n\n"

    bus.publish("node_updated", {"id": "x", "state": "available"})
    frame = await anext(gen)
    assert frame == 'event: node_updated\ndata: {"id":"x","state":"available"}\n\n'

    disconnected = True
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(gen), 1)
    assert bus.subscriber_count == 0


async def test_a_sessions_stream_ends_once_the_session_has_ended() -> None:
    # the admin ended the person's sign-ins (#343) or they signed out: their open stream must not
    # keep delivering the hub's events with the role they had
    bus = EventBus()
    alive = True

    async def never() -> bool:
        return False

    async def signed_in() -> bool:
        return alive

    gen = sse_stream(bus, never, 0.02, signed_in=signed_in, recheck_seconds=0.01)
    assert (await anext(gen)).startswith("retry: 3000")
    await asyncio.sleep(0.02)
    assert await anext(gen) == ": ping\n\n"  # checked, still signed in
    alive = False
    await asyncio.sleep(0.02)
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(gen), 1)
    assert bus.subscriber_count == 0


# --- a node that comes back (#397) --------------------------------------------------------


class _Socket:
    async def send_text(self, text: str) -> None:
        pass


def _session(node_id: uuid.UUID) -> NodeSession:
    return NodeSession(node_id=node_id, websocket=_Socket())  # type: ignore[arg-type]


async def test_wait_back_returns_when_the_node_reconnects() -> None:
    sessions, node = NodeSessions(), uuid.uuid4()
    first = _session(node)
    sessions.add(first)
    assert sessions.left_ago(node) is None
    sessions.remove(first)
    left = sessions.left_ago(node)
    assert left is not None and left < 1

    async def reconnect() -> None:
        await asyncio.sleep(0.05)
        back = _session(node)
        sessions.add(back)
        assert not sessions._ready(node)  # connected, but its config is not sent yet
        await asyncio.sleep(0.05)
        sessions.mark_ready(back)

    task = asyncio.create_task(reconnect())
    assert await sessions.wait_back(node, 2) is True
    await task
    assert sessions.left_ago(node) is None and not sessions._waiting


async def test_wait_back_gives_up_and_leaves_no_waiter() -> None:
    sessions, node = NodeSessions(), uuid.uuid4()
    assert sessions.left_ago(node) is None  # never seen leaving: no reconnect to wait for
    assert await sessions.wait_back(node, 0.05) is False
    assert not sessions._waiting


async def test_a_replaced_session_does_not_count_as_leaving() -> None:
    sessions, node = NodeSessions(), uuid.uuid4()
    old = _session(node)
    sessions.add(old)
    sessions.add(_session(node))
    assert sessions.remove(old) is False  # the old one ends, the node stays connected
    assert sessions.left_ago(node) is None and sessions.is_connected(node)


class _ClosedSocket:
    async def send_text(self, text: str) -> None:
        raise RuntimeError(
            "Unexpected ASGI message 'websocket.send', after sending 'websocket.close'."
        )


async def test_a_send_on_a_closed_socket_is_a_node_that_is_away() -> None:
    """Live 2026-12-19: right after a hub restart a check sent to a session whose socket had
    closed; the RuntimeError ended three chat checks as "internal" instead of trying another
    node."""
    session = NodeSession(node_id=uuid.uuid4(), websocket=_ClosedSocket())  # type: ignore[arg-type]
    with pytest.raises(NodeOffline):
        await session.send({"type": "proxy_request", "v": 1})
