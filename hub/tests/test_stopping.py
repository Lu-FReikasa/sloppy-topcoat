"""At a stop signal the GUI's live streams end at once (#79 follow-up): the GUI shows the lost hub
straight away, and the stop does not wait out uvicorn's grace time for them."""

import asyncio
import signal
from collections.abc import Iterator

import pytest
import uvicorn

from topcoat_hub import serve, stopping
from topcoat_hub.api.gui import sse_stream
from topcoat_hub.live import EventBus


@pytest.fixture(autouse=True)
def fresh() -> Iterator[None]:
    stopping.reset()
    yield
    stopping.reset()


async def never() -> bool:
    return False


# How long a test waits for what must come "at once". Well below the 60 s keepalive the tests
# tell apart, and far above a loaded CI runner's pauses: a 1 s wait timed out once while the
# event loop was blocked for longer (ledger #586).
PATIENCE = 10


async def test_a_stream_ends_at_the_stop_signal_without_waiting_for_a_keepalive() -> None:
    bus = EventBus()
    stream = sse_stream(bus, never, 60, user_id="u1", stop=stopping.stopping())
    assert (await anext(stream)).startswith("retry:")
    bus.publish("node_updated", {"id": "n"})
    assert (await asyncio.wait_for(anext(stream), PATIENCE)).startswith("event: node_updated")
    waiting = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0.05)
    assert not waiting.done()  # quiet: no keepalive due for a minute
    stopping.begin()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(waiting, PATIENCE)
    assert bus.subscriber_count == 0  # the stream let go of its queue


async def test_a_stream_opened_after_the_signal_ends_at_once() -> None:
    stopping.begin()
    stream = sse_stream(EventBus(), never, 60, stop=stopping.stopping())
    assert (await anext(stream)).startswith("retry:")
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(stream), PATIENCE)


async def test_without_a_stop_event_the_stream_keeps_its_keepalive() -> None:
    stream = sse_stream(EventBus(), never, 0.05)
    await anext(stream)
    assert await asyncio.wait_for(anext(stream), PATIENCE) == ": ping\n\n"


async def test_the_servers_signal_handler_marks_the_stop() -> None:
    event = stopping.stopping()
    server = serve._Server(uvicorn.Config("topcoat_hub.main:app", factory=True))
    server.handle_exit(signal.SIGTERM, None)
    await asyncio.wait_for(event.wait(), PATIENCE)
    assert server.should_exit


async def test_a_stream_cancelled_while_it_waits_leaves_no_task_behind() -> None:
    # Starlette cancels the stream when the client goes away: the queue.get must go with it
    bus = EventBus()
    stream = sse_stream(bus, never, 60, stop=stopping.stopping())
    await anext(stream)
    waiting = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0.05)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    await asyncio.sleep(0)
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    assert others == []
    assert bus.subscriber_count == 0
