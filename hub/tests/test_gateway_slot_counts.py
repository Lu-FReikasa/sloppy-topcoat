"""Requests that know different slot counts of one node: an offer keeps the count it had when its
request was made, and the queue must neither spin on that nor go back to an old count."""

import asyncio
import contextlib
import signal
import uuid
from collections.abc import Iterator
from types import FrameType, SimpleNamespace

import pytest

from topcoat_hub.config import Settings
from topcoat_hub.gateway import (
    RANK_LOADED,
    RANK_ON_DISK,
    Candidate,
    Gateway,
    GatewayError,
    NodeOffline,
    background_work,
)
from topcoat_hub.job_queue import PRIORITY_CHAT

NODE = uuid.uuid4()


@contextlib.contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Fail instead of hanging: a loop without an ``await`` stops the event loop, so no asyncio
    timeout would ever fire; a signal interrupts it. It may interrupt any task, so the failure is
    raised at the end of the block, whatever that task did with the interruption."""
    late: list[str] = []

    def stop(_: int, frame: FrameType | None) -> None:
        late.append(frame.f_code.co_name if frame is not None else "?")
        raise TimeoutError("the time limit of the test")

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
        if late:
            pytest.fail(f"not done after {seconds} s, interrupted in {late[0]}")


class SlotGateway(Gateway):
    """The real way of a request through the queue; the node list and the sending are fakes.
    A request ends when the test calls :meth:`finish` with its name."""

    def __init__(self) -> None:
        super().__init__(None, None, Settings())  # type: ignore[arg-type]
        self.now: Candidate = offer(1)  # what the hub knows about the node at the moment
        self.started: dict[str, int] = {}

    async def candidates(self, *_: object, **__: object) -> SimpleNamespace:  # type: ignore[override]
        return SimpleNamespace(candidates=[self.now], preferred=None, preferred_state=None)

    async def _start(self, cand, model, method, path, body, accept, place, *_):  # type: ignore[no-untyped-def,override]
        self.started[model] = place
        return 400, {"code": "test_end"}

    def finish(self, name: str) -> None:
        self._slot(NODE).release(self.started[name])


def offer(slots: int | None, rank: int = RANK_LOADED) -> Candidate:
    return Candidate(NODE, "node-amd", rank, True, slots=slots)


async def ask(gateway: Gateway, name: str) -> None:
    # a request nobody wakes leaves the loop idle: this ends it before the harder time_limit does
    with pytest.raises(GatewayError) as caught:
        async with asyncio.timeout(2):
            await gateway._forward_once(name, "POST", "/v1/embeddings", {}, "", 0, None)
    assert caught.value.code == "test_end"


chore = background_work(ask)


async def settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


@pytest.mark.parametrize(("first", "second"), [(1, 2), (2, 1)])
async def test_two_waiting_requests_with_different_slot_counts_do_not_stop_the_hub(
    first: int, second: int
) -> None:
    gateway = SlotGateway()
    with time_limit(5):
        await ask(gateway, "chat")  # runs: background work waits for it
        tasks = []
        for name, slots in (("one", first), ("two", second)):
            gateway.now = offer(slots)
            tasks.append(asyncio.create_task(chore(gateway, name)))
            await settle()
        assert list(gateway.started) == ["chat"]
        assert gateway._pool.depth() == 2
        assert gateway._slot(NODE).capacity == second  # the newest view of the node

        gateway.finish("chat")
        await settle()
        assert list(gateway.started) == ["chat", "one"]  # background work runs one at a time
        gateway.finish("one")
        await settle()
        assert list(gateway.started) == ["chat", "one", "two"]
        gateway.finish("two")
        await asyncio.gather(*tasks)
        assert gateway._slot(NODE).running() == [0, 0, 0]


async def test_a_higher_slot_count_lets_a_waiting_request_start() -> None:
    gateway = SlotGateway()
    with time_limit(5):
        await ask(gateway, "chat")
        waiting = asyncio.create_task(ask(gateway, "answer"))
        await settle()
        assert not waiting.done()
        gateway.now = offer(3)  # the node reports more slots; the next request brings the news
        await ask(gateway, "late")
        await waiting
        assert gateway._slot(NODE).running()[PRIORITY_CHAT] == 3


async def test_the_end_of_an_old_request_does_not_bring_its_old_slot_count_back() -> None:
    gateway = SlotGateway()
    loading = asyncio.Event()

    async def ensure_loaded(*_: object) -> None:
        await loading.wait()
        raise GatewayError(504, "test_end", "the load failed")

    async def not_loaded(*_: object) -> None:
        return None

    gateway.ensure_loaded = ensure_loaded  # type: ignore[method-assign]
    gateway._loaded_meanwhile = not_loaded  # type: ignore[method-assign]
    gateway.now = offer(1, RANK_ON_DISK)
    old = asyncio.create_task(ask(gateway, "old"))
    await settle()
    gateway.now = offer(2)
    await ask(gateway, "new")
    loading.set()
    await old
    assert gateway._slot(NODE).capacity == 2
    assert gateway._slot(NODE).running() == [1, 0, 0]


async def test_the_start_of_an_old_request_does_not_bring_its_old_slot_count_back() -> None:
    gateway = SlotGateway()
    gateway._slot(NODE, 2)  # a newer request brought the news while this one was on its way
    gateway.sessions = SimpleNamespace(get=lambda _: None)  # type: ignore[assignment]
    assert gateway._slot(NODE).try_acquire(PRIORITY_CHAT)  # the place the queue gave it
    with pytest.raises(NodeOffline):
        await Gateway._start(
            gateway, offer(1), "old", "POST", "/v1/embeddings", b"", "", PRIORITY_CHAT, 0.0
        )
    assert gateway._slot(NODE).capacity == 2
    assert gateway._slot(NODE).running() == [0, 0, 0]
