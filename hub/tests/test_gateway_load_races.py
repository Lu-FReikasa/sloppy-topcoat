"""Model loads that meet on one node: the node's limits hold when two requests ask at the same
moment, a model is loaded once, and a request that is given up does not take the load away from the
others that wait for it. Fakes only; UNVERIFIED on real hardware."""

import asyncio
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub.gateway import (
    PLACED_SECONDS,
    Candidate,
    Gateway,
    GatewayError,
    _NodeView,
    background_work,
)
from topcoat_hub.job_log import _CONTEXT, set_job_context
from topcoat_hub.node_policy import NodePolicy

NODE = uuid.uuid4()
CAND = Candidate(NODE, "node-amd", 2, True)


class FakeNode:
    """A node that takes a moment for a load. ``shown`` is what its last heartbeat said, so a load
    that just ended is not in it until :meth:`heartbeat`."""

    def __init__(self, free_mb: float | None = None, sizes: dict[str, float] | None = None) -> None:
        self.sent: list[tuple[str, str]] = []
        self.held: set[str] = set()  # loaded or loading: what takes memory right now
        self.peak = 0
        self.free_mb, self.sizes = free_mb, sizes or {}
        self.shown: set[str] = set()
        self.shown_loading: set[str] = set()
        self.seen_at: datetime | None = None
        self.release = asyncio.Event()  # a load ends once this is set
        self.error: dict[str, str] | None = None

    def heartbeat(self) -> None:
        self.shown, self.seen_at = set(self.held), datetime.now(UTC)

    async def view(self, all_models: bool = False) -> list[_NodeView]:
        await asyncio.sleep(0)  # the database read: others run meanwhile
        return [
            _NodeView(
                NODE, "node-amd", "available", True, {"models.load", "models.unload"},
                models=dict.fromkeys(self.shown, True), loading=set(self.shown_loading),
                sizes_mb=self.sizes, memory_free_mb=self.free_mb, seen_at=self.seen_at,
            )
        ]  # fmt: skip

    async def dispatch(
        self, _node: uuid.UUID, action: str, args: dict[str, Any], _limit: float
    ) -> dict[str, Any]:
        model = args["model"]
        self.sent.append((action, model))
        if action == "models.unload":
            await asyncio.sleep(0)
            self.held.discard(model)
            self.shown.discard(model)
            return {"ok": True}
        self.held.add(model)
        self.peak = max(self.peak, len(self.held))
        await self.release.wait()
        if self.error is not None:
            self.held.discard(model)
            return {"ok": False, "error": self.error}
        return {"ok": True}


def gateway(node: FakeNode, limit: int | None = 1) -> Gateway:
    settings = SimpleNamespace(
        gateway_keep_loaded_seconds=120, gateway_retry_after_seconds=30,
        gateway_load_timeout_seconds=5, gateway_lease_seconds=1800,
        gateway_load_buffer_percent=0, gateway_min_free_ram_mb=0,
        gateway_queue_max_waiting=10, gateway_queue_max_waiting_per_source=10,
        gateway_queue_aging_seconds=60,
    )  # fmt: skip
    gw = Gateway.__new__(Gateway)
    gw.settings = settings  # type: ignore[assignment]
    gw.sessions = SimpleNamespace(dispatch=node.dispatch)  # type: ignore[assignment]
    gw._nodes = node.view  # type: ignore[method-assign]
    gw._policy = NodePolicy(max_loaded={"node-amd": limit} if limit else {})
    gw._busy, gw._busy_seq, gw._last_used, gw._leases = {}, 0, {}, {}
    gw._loads, gw._load_done, gw._room_locks, gw._room_left = {}, {}, {}, {}
    gw._placed = {}
    gw._pinned_waits, gw._no_fill_nodes, gw._legacy_nodes = {}, set(), set()
    return gw


async def turns(n: int = 20) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


async def together(node: FakeNode, *asks: Any) -> list[Any]:
    """Ask at the same moment; the loads end once everyone had time to decide."""
    tasks = [asyncio.create_task(a) for a in asks]
    await turns()
    node.release.set()
    return await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_two_models_at_once_keep_to_the_nodes_limit() -> None:
    node = FakeNode()
    gw = gateway(node)
    first, second = await together(
        node, gw.ensure_loaded(CAND, "big-a"), gw.ensure_loaded(CAND, "big-b")
    )
    assert first is None
    assert isinstance(second, GatewayError) and second.code == "node_holds_other_model"
    assert second.retry_after == 30  # it is told to come back, not that it failed for good
    assert node.sent == [("models.load", "big-a")] and node.peak == 1
    # the load is over but no heartbeat shows it yet: it still counts, and goes once it was used
    gw._placed.clear()
    await gw.ensure_loaded(CAND, "big-b")
    assert node.sent[1:] == [("models.unload", "big-a"), ("models.load", "big-b")]
    assert node.peak == 1 and gw._busy == {} and gw._loads == {}


@pytest.mark.asyncio
async def test_a_load_the_node_reports_by_itself_counts_too() -> None:
    node = FakeNode()
    node.shown_loading = {"by-hand"}
    node.release.set()
    with pytest.raises(GatewayError) as refused:
        await gateway(node).ensure_loaded(CAND, "big-b")
    assert refused.value.code == "node_holds_other_model" and node.sent == []


@pytest.mark.asyncio
async def test_the_same_model_asked_twice_at_once_is_loaded_once() -> None:
    node = FakeNode()
    gw = gateway(node)
    asks = [gw.ensure_loaded(CAND, "coder") for _ in range(3)]
    assert await together(node, *asks) == [None, None, None]
    assert node.sent == [("models.load", "coder")]


@pytest.mark.asyncio
async def test_two_loads_do_not_count_on_the_same_free_memory() -> None:
    node = FakeNode(free_mb=10_000, sizes={"big-a": 7000, "big-b": 7000, "small": 2000})
    gw = gateway(node, limit=None)
    first, second, third = await together(
        node,
        gw.ensure_loaded(CAND, "big-a"),
        gw.ensure_loaded(CAND, "big-b"),
        gw.ensure_loaded(CAND, "small"),
    )
    assert first is None and third is None  # what fits beside the first still loads
    assert isinstance(second, GatewayError) and second.code == "node_memory_full"
    assert node.sent == [("models.load", "big-a"), ("models.load", "small")]


@pytest.mark.asyncio
async def test_memory_of_a_model_unloaded_for_the_count_limit_is_free_for_the_next() -> None:
    node = FakeNode(free_mb=9000, sizes={"old": 5000, "tiny": 100, "big-a": 8000, "small": 3000})
    node.held = {"old", "tiny"}
    node.heartbeat()
    gw = gateway(node, limit=2)
    gw._last_used = {("node-amd", "old"): 1.0, ("node-amd", "tiny"): 2.0}
    # big-a fits as it is, "old" goes for the limit: 9000 + 5000 - 8000 stay free
    first = asyncio.create_task(gw.ensure_loaded(CAND, "big-a"))
    await turns()
    node.free_mb = 14_000
    assert await together(node, gw.ensure_loaded(CAND, "small")) == [None]
    await first
    assert node.sent == [
        ("models.unload", "old"), ("models.load", "big-a"),
        ("models.unload", "tiny"), ("models.load", "small"),
    ]  # fmt: skip


@pytest.mark.asyncio
@pytest.mark.parametrize("seen", [False, True], ids=["before the heartbeat", "after it"])
async def test_a_model_loaded_for_a_chat_stays_until_the_chat_used_it(seen: bool) -> None:
    """A chat loads its model, then builds its prompt. Another request in between must not take
    the place; the chat's own memory search may."""
    node = FakeNode()
    node.release.set()
    gw = gateway(node)
    mine = set_job_context(conversation_id=uuid.uuid4())
    await gw.ensure_loaded(CAND, "chat-model")
    if seen:
        node.heartbeat()
    other = set_job_context(conversation_id=uuid.uuid4())
    for ask in (gw.ensure_loaded, background_work(gw.ensure_loaded)):
        with pytest.raises(GatewayError) as refused:
            await ask(CAND, "other")
        assert refused.value.code == "node_holds_other_model"
    assert node.sent == [("models.load", "chat-model")]
    _CONTEXT.reset(other)
    await gw.ensure_loaded(CAND, "embedder")
    assert node.sent[1:] == [("models.unload", "chat-model"), ("models.load", "embedder")]
    # a request that never comes does not keep the place for good
    node.heartbeat()
    at, asker = gw._placed[("node-amd", "embedder")]
    gw._placed[("node-amd", "embedder")] = (at - PLACED_SECONDS, asker)
    set_job_context(conversation_id=uuid.uuid4())
    await gw.ensure_loaded(CAND, "other")
    assert node.sent[-1] == ("models.load", "other")
    _CONTEXT.reset(mine)


@pytest.mark.asyncio
async def test_a_load_that_took_its_memory_already_is_not_counted_twice() -> None:
    node = FakeNode(free_mb=10_000, sizes={"big-a": 7000, "small": 2000})
    gw = gateway(node, limit=None)
    first = asyncio.create_task(gw.ensure_loaded(CAND, "big-a"))
    await turns()
    node.free_mb = 3000  # the heartbeat shows the memory the running load has taken
    assert await together(node, gw.ensure_loaded(CAND, "small")) == [None]
    await first


@pytest.mark.asyncio
async def test_a_request_given_up_leaves_the_load_to_the_others() -> None:
    node = FakeNode()
    gw = gateway(node)
    first = asyncio.create_task(gw.ensure_loaded(CAND, "coder"))
    await turns()
    second = asyncio.create_task(gw.ensure_loaded(CAND, "coder"))
    await turns()
    first.cancel()
    await turns()
    assert first.cancelled() and not second.done()
    node.release.set()
    await second
    assert node.sent == [("models.load", "coder")]
    assert (NODE, "coder") in gw._load_done and gw._busy == {} and gw._loads == {}


@pytest.mark.asyncio
async def test_a_request_given_up_while_room_is_made_leaves_the_turn_to_the_next() -> None:
    node = FakeNode()
    node.held = {"old"}
    node.heartbeat()
    gw = gateway(node)
    first = asyncio.create_task(gw.ensure_loaded(CAND, "coder"))
    second = asyncio.create_task(gw.ensure_loaded(CAND, "coder"))
    await asyncio.sleep(0)
    first.cancel()
    node.release.set()
    await second
    assert first.cancelled() and gw._busy == {}
    assert [a for a in node.sent if a[0] == "models.load"] == [("models.load", "coder")]


@pytest.mark.asyncio
async def test_everyone_who_waits_hears_why_a_load_failed() -> None:
    node = FakeNode()
    node.error = {"code": "insufficient_memory", "message": "out of memory"}
    gw = gateway(node)
    asks = [gw.ensure_loaded(CAND, "coder") for _ in range(2)]
    results = await together(node, *asks)
    assert [getattr(r, "code", r) for r in results] == ["insufficient_memory"] * 2
    assert gw._busy == {} and gw._loads == {}


@pytest.mark.asyncio
async def test_a_refused_background_load_does_not_refuse_the_person_beside_it() -> None:
    """Background work may not push out a model used a moment ago; a person who asks for the same
    model at the same moment may, and is not handed the background work's refusal."""
    node = FakeNode()
    node.held = {"old"}
    node.heartbeat()
    gw = gateway(node)
    gw._untrack(gw._track("node-amd", "old"))  # used just now
    background = background_work(gw.ensure_loaded)
    refused, person = await together(
        node, background(CAND, "coder"), gw.ensure_loaded(CAND, "coder")
    )
    assert isinstance(refused, GatewayError) and refused.code == "node_holds_other_model"
    assert person is None
    assert node.sent == [("models.unload", "old"), ("models.load", "coder")]


@pytest.mark.asyncio
async def test_no_resident_is_loaded_into_the_room_being_made() -> None:
    node = FakeNode()
    gw = gateway(node)
    ask = asyncio.create_task(gw.ensure_loaded(CAND, "coder"))
    await asyncio.sleep(0)  # it reads what the node holds
    assert gw._loads == {} and gw.resident_blocked("node-amd", "house")
    node.release.set()
    await ask
    assert gw.resident_blocked("node-amd", "house") == ""
