"""The hub gives the word for a resident's reload (D129, R2 step 2): a node in hub mode says
``reload_ready``; the hub loads the model only when no lease holds the node for another model, no
pinned run waits for room there and the resident still has ``auto_reload``. Fakes only;
UNVERIFIED on real hardware."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually, msg, pair
from topcoat_hub.gateway import Gateway, GatewayError
from topcoat_hub.node_policy import NodePolicy
from topcoat_hub.protocol import config_hash
from topcoat_hub.resident_keeper import READY_FRESH_SECONDS, ResidentKeeper, session_config

NODE = uuid.uuid4()


def test_only_a_node_that_offers_it_is_switched_to_hub_mode() -> None:
    stored = {"runner": {"type": "fake"}, "pressure": {"sustain_seconds": 5}}
    assert session_config(stored, frozenset()) == (stored, None)
    sent, hash_ = session_config(stored, frozenset({"hub_reload"}))
    assert sent["pressure"] == {"sustain_seconds": 5, "reload_by": "hub"}
    assert hash_ == config_hash(sent)
    assert "reload_by" not in stored["pressure"]  # the stored config stays as it was
    # a value set by hand wins
    by_hand = {"pressure": {"reload_by": "node"}}
    assert session_config(by_hand, frozenset({"hub_reload"})) == (by_hand, None)


def fake_gateway() -> tuple[Gateway, list[tuple[str, dict[str, Any]]]]:
    gw = Gateway.__new__(Gateway)
    sent: list[tuple[str, dict[str, Any]]] = []

    async def dispatch(node_id: uuid.UUID, action: str, args: dict[str, Any], _limit: float):
        sent.append((action, args))
        return {"ok": True, "result": {"model": args["model"]}}

    gw.settings = SimpleNamespace(gateway_load_timeout_seconds=5, gateway_lease_seconds=1800)
    gw.sessions = SimpleNamespace(dispatch=dispatch)
    gw._busy, gw._busy_seq, gw._last_used, gw._leases, gw._load_done = {}, 0, {}, {}, {}
    gw._loads, gw._pinned_waits, gw.residents = {}, {}, None
    gw._room_left, gw._placed = {}, {}
    return gw, sent


def keeper(
    gw: Gateway, residents: list[dict[str, Any]], state: str = "available"
) -> ResidentKeeper:
    k = ResidentKeeper(gw)
    node = SimpleNamespace(id=NODE, name="node-amd", state=state, config={"residents": residents})

    async def lookup(node_id: uuid.UUID) -> Any:
        return node if node_id == NODE else None

    k._node = lookup  # type: ignore[method-assign]
    return k


HOUSE = [{"model": "house", "priority": 50, "auto_reload": True}]


@pytest.mark.asyncio
async def test_a_ready_resident_is_loaded() -> None:
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE)
    assert await k.on_ready(NODE, {"model": "house", "free_mb": 9000, "since": "x"}) is True
    assert sent == [("models.load", {"model": "house"})]
    assert gw._busy == {}  # the load was tracked and is over


@pytest.mark.asyncio
async def test_a_manual_unload_or_an_unknown_model_is_not_reloaded() -> None:
    gw, sent = fake_gateway()
    off = keeper(gw, [{"model": "house", "priority": 50, "auto_reload": False}])
    assert await off.on_ready(NODE, {"model": "house"}) is False
    assert await keeper(gw, HOUSE).on_ready(NODE, {"model": "other"}) is False
    assert sent == []


@pytest.mark.asyncio
async def test_a_lease_on_another_model_holds_the_node_until_it_ends() -> None:
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE)
    gw.residents = k
    run = uuid.uuid4()
    gw._leases[run] = ("node-amd", "coder", time.monotonic())
    assert gw.resident_blocked("node-amd", "house")
    assert not gw.resident_blocked("node-other", "house")
    assert await k.on_ready(NODE, {"model": "house"}) is False
    assert sent == []
    # the run ends: the node said a moment ago that the house model fits
    gw.release_lease(run)
    for _ in range(20):
        if sent:
            break
        await asyncio.sleep(0.01)
    assert sent == [("models.load", {"model": "house"})]


@pytest.mark.asyncio
async def test_after_a_lease_only_a_recent_ready_counts() -> None:
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE)
    k._ready[NODE] = ("house", time.monotonic() - READY_FRESH_SECONDS - 1)
    assert await k.on_lease_end("node-amd") is False
    k.forget(NODE)
    assert await k.on_lease_end("node-amd") is False
    assert sent == []


@pytest.mark.asyncio
async def test_a_pinned_run_waiting_for_room_holds_the_node() -> None:
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE)
    gw._pinned_waits["node-amd", "coder"] = 1
    assert await k.on_ready(NODE, {"model": "house"}) is False
    gw._pinned_waits.clear()
    # a run that waits for the resident itself: its reload is what the run waits for
    gw._pinned_waits["node-amd", "house"] = 1
    assert await k.on_ready(NODE, {"model": "house"}) is True
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_two_runs_that_wait_for_the_resident_get_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live 2026-12-23: two orders pinned to the node waited for its resident, and their waits kept
    the resident out until the node fell asleep."""
    gw, sent = fake_gateway()
    gw.settings.gateway_pinned_wait_seconds = 5
    gw.settings.gateway_retry_after_seconds = 0.05

    async def once(*_args: Any) -> str:
        if not sent:
            raise GatewayError(503, "model_unavailable", "no room")
        return "answered"

    monkeypatch.setattr(gw, "_forward_once", once)
    asks = [
        asyncio.create_task(
            gw.forward("house@node-amd", "POST", "/v1/chat/completions", {}, wait_pinned=True)
        )
        for _ in range(2)
    ]
    await asyncio.sleep(0.02)
    assert gw._pinned_waits == {("node-amd", "house"): 2}
    assert await keeper(gw, HOUSE).on_ready(NODE, {"model": "house"}) is True
    assert await asyncio.gather(*asks) == ["answered"] * 2
    assert gw._pinned_waits == {}


@pytest.mark.asyncio
async def test_a_load_already_running_is_not_doubled() -> None:
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE)
    gw._loads[(NODE, "house")] = object()  # type: ignore[assignment]
    assert await k.on_ready(NODE, {"model": "house"}) is False
    assert sent == []


def test_a_node_in_hub_mode_gets_its_house_model_on_its_word(client: TestClient, connect) -> None:
    """End to end over the node socket: the config says hub mode, reload_ready leads to
    models.load, and the question leaves no row in the node's events."""
    node_id, key = pair(client, "node-a")
    client.app.state.gateway.set_policy(NodePolicy(house={"node-a": "big"}))
    node = connect(node_id, key)
    node.features = ["hub_reload"]
    config = node.handshake()
    assert config["body"]["config"]["pressure"]["reload_by"] == "hub"
    assert config["body"]["config_hash"] == config_hash(config["body"]["config"])
    stored = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()
    assert "reload_by" not in (stored["config"].get("pressure") or {})

    node.serve_actions(1)
    node.send(
        msg(
            "event",
            {
                "kind": "reload_ready",
                "data": {"model": "big", "free_mb": 9000, "since": "2026-11-30T20:00:00Z"},
            },
        )
    )
    node.join()
    assert node.received[0]["body"] == {"name": "models.load", "args": {"model": "big"}}

    def no_row() -> None:
        events = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["events"]
        assert not [e for e in events if e["kind"] == "reload_ready"]

    eventually(no_row)
    node.close()


def test_a_node_without_the_feature_keeps_its_own_reloads(client: TestClient, connect) -> None:
    node_id, key = pair(client, "node-a")
    node = connect(node_id, key)
    config = node.handshake()
    assert "reload_by" not in (config["body"]["config"].get("pressure") or {})
    node.close()


@pytest.mark.asyncio
async def test_the_nodes_flap_guard_is_not_lifted_by_the_hub() -> None:
    """A hub load counts as a manual one on the node and would lift the flap guard's pause."""
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE)
    k._ready[NODE] = ("house", time.monotonic())
    until = (datetime.now(UTC) + timedelta(minutes=60)).isoformat()
    k.on_paused(NODE, {"model": "house", "until": until, "yields": 3})
    assert await k.on_lease_end("node-amd") is False  # the earlier ready no longer holds
    assert await k.on_ready(NODE, {"model": "house"}) is False  # nor a new one, until it ends
    k._paused[(NODE, "house")] = datetime.now(UTC) - timedelta(seconds=1)
    assert await k.on_ready(NODE, {"model": "house"}) is True
    assert sent == [("models.load", {"model": "house"})]


@pytest.mark.asyncio
async def test_after_a_lease_a_node_that_is_no_longer_available_is_left_alone() -> None:
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE, state="yielded")
    k._ready[NODE] = ("house", time.monotonic())
    assert await k.on_lease_end("node-amd") is False
    assert sent == []


@pytest.mark.asyncio
async def test_a_load_of_another_model_on_the_node_holds_it() -> None:
    """A run's first load comes before its lease: the resident does not squeeze in beside it."""
    gw, sent = fake_gateway()
    k = keeper(gw, HOUSE)
    tracked = gw._track("node-amd", "coder", "load")
    assert gw.resident_blocked("node-amd", "house")
    assert await k.on_ready(NODE, {"model": "house"}) is False
    gw._untrack(tracked)
    assert await k.on_ready(NODE, {"model": "house"}) is True
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_a_request_waiting_on_a_failed_resident_load_hears_the_failure() -> None:
    from topcoat_hub.gateway import Candidate, GatewayError

    gw, _sent = fake_gateway()
    release = asyncio.Event()

    async def refused(node_id: uuid.UUID, action: str, args: dict[str, Any], _limit: float):
        await release.wait()
        return {"ok": False, "error": {"code": "load_failed", "message": "out of memory"}}

    gw.sessions = SimpleNamespace(dispatch=refused)
    loading = asyncio.create_task(gw.load_resident(NODE, "node-amd", "house"))
    await asyncio.sleep(0)
    assert (NODE, "house") in gw._loads
    cand = Candidate.__new__(Candidate)
    cand.node_id = NODE
    waiting = asyncio.create_task(gw.ensure_loaded(cand, "house"))
    await asyncio.sleep(0)
    release.set()
    assert await loading is False
    with pytest.raises(GatewayError):
        await waiting
    assert gw._loads == {} and gw._busy == {}


def test_a_queued_reload_ready_is_stale_and_a_pause_reaches_the_keeper(
    client: TestClient, connect
) -> None:
    """Events queued while the hub was away: a reload_ready is dropped (no load, no row), an
    auto_reload_paused is stored and keeps the hub from lifting the node's flap guard."""
    node_id, key = pair(client, "node-a")
    node = connect(node_id, key)
    node.features = ["hub_reload"]
    node.handshake()
    until = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
    ready = msg("event", {"kind": "reload_ready", "data": {"model": "big", "free_mb": 9000}})
    paused = msg("event", {"kind": "auto_reload_paused", "data": {"model": "big", "until": until}})
    node.send(msg("queued_events", {"events": [ready, paused]}))
    keeper_ = client.app.state.gateway.residents

    def stored() -> None:
        events = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["events"]
        kinds = [e["kind"] for e in events]
        assert "auto_reload_paused" in kinds and "reload_ready" not in kinds

    eventually(stored)
    assert keeper_._ready == {}
    assert keeper_.paused(uuid.UUID(node_id), "big")
    node.close()
