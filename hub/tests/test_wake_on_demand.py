"""A request wakes the sleeping node whose house model it needs (plan step 1.7, issue #26)."""

import threading
import uuid
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually, msg, pair
from topcoat_hub import akten_sorter, gateway
from topcoat_hub.clock import hub_now
from topcoat_hub.gateway import background_work
from topcoat_hub.node_policy import NodePolicy
from topcoat_hub.wake import broadcasts

IDLE = ("sleeping", {"reason": "idle", "idle_seconds": 900})
BY_HAND = ("sleeping", {"reason": "action"})
REFUSED = ("error", {"message": "sleep failed: not allowed"})
LOADED = ("model_loaded", {"model": "big"})
CHAT = {"model": "big@node-a", "messages": [{"role": "user", "content": "Hallo Welt"}]}


class WakeThat:
    """A fake sender; ``on_wake`` plays the machine waking up."""

    def __init__(self, on_wake: Any = None) -> None:
        self.sent: list[tuple[str, str, int]] = []
        self.on_wake = on_wake

    async def send(self, mac: str, broadcast: str, port: int) -> None:
        self.sent.append((mac, broadcast, port))
        if self.on_wake is not None and len(self.sent) == 1:
            threading.Thread(target=self.on_wake, daemon=True).start()


def _asleep(
    client: TestClient, connect, timeout: float, said: tuple[tuple[str, dict[str, Any]], ...] = ()
) -> tuple[str, Any]:
    """node-a, house model ``big``, known to the hub and now offline; ``said``: the events it sent
    before its connection ended."""
    client.app.state.gateway.settings.wake_timeout_seconds = timeout
    client.app.state.gateway.set_policy(NodePolicy(house={"node-a": "big"}))
    node_id, key = pair(client, "node-a")
    node = connect(node_id, key)
    node.handshake()

    def known() -> None:
        assert client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["network"]

    eventually(known)
    for i, (kind, data) in enumerate(said):
        node.send(msg("event", {"kind": kind, "data": data}))
        # every one of its kind so far: the second "sleeping" must be in before the connection ends
        sent = sum(k == kind for k, _ in said[: i + 1])
        eventually(lambda kind=kind, sent=sent: _at_least(sent, _events(client, node_id, kind)))
    node.close()

    def offline() -> None:
        assert client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["connected"] is False
        # stored a moment after the session is gone; the hub reads it to tell why the node left
        assert _events(client, node_id, "disconnected")

    eventually(offline)
    return node_id, key


def _at_least(count: int, events: list[Any]) -> None:
    assert len(events) >= count


def _events(client: TestClient, node_id: str, kind: str) -> list[dict[str, Any]]:
    events = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["events"]
    return [e["data"] for e in events if e["kind"] == kind]


def test_a_request_wakes_the_node_and_waits_for_it(client: TestClient, connect) -> None:
    node_id, key = _asleep(client, connect, timeout=20)
    seen: dict[str, Any] = {}

    def wake_up() -> None:
        # the request waits meanwhile, visible as "waking" in what the nodes do
        def waking() -> None:
            kinds = [(a["node"], a["kind"]) for a in client.app.state.gateway.activity()]
            assert ("node-a", "waking") in kinds

        eventually(waking)
        seen["waking"] = True
        node = connect(node_id, key)
        node.handshake()
        node.loaded = [{"name": "big", "vram_used_mb": 4000}]
        node.serve()
        node.heartbeat()

    client.app.state.wake = WakeThat(wake_up)
    r = client.post("/v1/chat/completions", headers=AUTH, json=CHAT)
    assert r.status_code == 200, r.text
    assert r.headers["x-topcoat-node"] == "node-a"
    assert seen.get("waking") is True
    # the wired address only, once; the activity entry is gone again
    assert client.app.state.wake.sent == [("02:00:00:00:00:01", "255.255.255.255", 9)]
    assert all(a["kind"] != "waking" for a in client.app.state.gateway.activity())
    assert _events(client, node_id, "wake_sent") == [
        {"reason": "demand", "model": "big", "addresses": 1}
    ]


def test_a_node_that_does_not_come_ends_with_a_clear_error(client: TestClient, connect) -> None:
    _asleep(client, connect, timeout=1.5)
    client.app.state.wake = WakeThat()
    r = client.post("/v1/chat/completions", headers=AUTH, json=CHAT)
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "wake_timeout"
    assert "node-a did not wake within 1 s" in r.json()["error"]["message"]
    assert len(client.app.state.wake.sent) == 1


def test_only_the_house_model_wakes_a_node(client: TestClient, connect) -> None:
    _asleep(client, connect, timeout=20)
    client.app.state.wake = WakeThat()
    r = client.post("/v1/chat/completions", headers=AUTH, json={**CHAT, "model": "small@node-a"})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "model_unavailable"
    assert client.app.state.wake.sent == []


def test_waking_on_demand_can_be_switched_off(client: TestClient, connect) -> None:
    _asleep(client, connect, timeout=0)
    client.app.state.wake = WakeThat()
    r = client.post("/v1/chat/completions", headers=AUTH, json=CHAT)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "model_unavailable"
    assert client.app.state.wake.sent == []


def test_several_broadcast_addresses_are_allowed() -> None:
    assert broadcasts("10.0.0.255, 10.1.0.255") == ["10.0.0.255", "10.1.0.255"]
    assert broadcasts("") == ["255.255.255.255"]


def test_background_work_never_wakes_a_node(client: TestClient, connect) -> None:
    """A timer must not pull a sleeping machine out of its standby (node-nvidia, 2026-12-10); a
    chat request for the same model still does."""
    from topcoat_hub.gateway import GatewayError, background_work

    _asleep(client, connect, timeout=20)
    client.app.state.wake = WakeThat()
    gateway = client.app.state.gateway

    @background_work
    async def summary() -> str:
        try:
            await gateway.route("big@node-a")
        except GatewayError as exc:
            return exc.code
        return "routed"

    assert client.portal.call(summary) == "model_unavailable"
    assert client.app.state.wake.sent == []


def test_background_work_the_person_asked_for_wakes_the_node(client: TestClient, connect) -> None:
    """Lu, 2026-12-16: work I asked for may wake nodes. A project run started by the person runs
    as background work, but asks for the sleeping node's model: the packet goes out (live: the run
    waited 13 minutes in silence while node-nvidia slept)."""
    from topcoat_hub.gateway import GatewayError, asked_by_person, background_work

    _asleep(client, connect, timeout=1)
    client.app.state.wake = WakeThat()
    gateway = client.app.state.gateway

    @background_work
    async def run_step() -> str:
        try:
            await gateway.route("big@node-a")
        except GatewayError as exc:
            return exc.code
        return "routed"

    async def started_by_the_person() -> str:
        with asked_by_person():
            return await run_step()

    client.portal.call(started_by_the_person)  # the node does not come up here: only the packet
    assert len(client.app.state.wake.sent) >= 1


def _filing(client: TestClient) -> Any:
    """The look of the sorter after one turn that needs the question, as background work."""
    sorter = akten_sorter.AktenSorter(
        client.app.state.sessionmaker,
        client.app.state.gateway,
        SimpleNamespace(akten_file_models="big", akten_file_turns=False),
        None,
    )

    async def question(*_: Any) -> tuple[str, str, None]:
        return "The backup failed", "", None

    sorter._question = question  # type: ignore[method-assign, assignment]
    turns = {1: akten_sorter._Turn(uuid.uuid4(), uuid.uuid4(), hub_now())}

    async def look() -> str | None:
        return await background_work(sorter._woken)(turns)

    return look


def test_filing_a_turn_wakes_the_node_and_waits_for_its_model(
    client: TestClient, connect, monkeypatch
) -> None:
    """D138 step 5 (2026-12-22): the sorter runs as background work and wakes all the same."""
    node_id, key = _asleep(client, connect, timeout=20, said=(IDLE,))

    def wake_up() -> None:
        node = connect(node_id, key)
        node.handshake()
        node.loaded = [{"name": "big", "vram_used_mb": 4000}]
        node.serve()
        node.heartbeat()

    client.app.state.wake = WakeThat(wake_up)
    monkeypatch.setattr(akten_sorter, "LOAD_POLL_SECONDS", 0.05)
    look, gateway = _filing(client), client.app.state.gateway
    house = gateway.policy
    # an admin paused background work: the real gateway refuses, and nothing is woken
    gateway.set_policy(replace(house, paused_until=hub_now() + timedelta(hours=1)))
    assert client.portal.call(look) is None
    assert client.app.state.wake.sent == []
    gateway.set_policy(house)
    assert client.portal.call(look) == "big@node-a"
    assert len(client.app.state.wake.sent) == 1


@pytest.mark.parametrize(
    ("said", "by_itself"),
    [
        ((IDLE,), True),
        ((BY_HAND,), False),
        ((), False),
        ((IDLE, REFUSED), False),
        # a short sleep that the connection outlived, then it was switched off
        ((IDLE, LOADED), False),
        # the idle rule speaks up in the seconds in which the machine goes to sleep by hand
        ((BY_HAND, IDLE), False),
        ((BY_HAND, LOADED, IDLE), True),
    ],
    ids=[
        "idle",
        "by hand",
        "unknown",
        "the sleep failed",
        "awake again",
        "by hand, then idle",
        "by hand earlier, idle now",
    ],
)
def test_filing_wakes_only_a_node_that_fell_asleep_by_itself(
    client: TestClient, connect, said: Any, by_itself: bool
) -> None:
    """Lu, 2026-12-22: a machine put to sleep by hand stays off for filing, and so does one that is
    gone for a reason the hub does not know. Work the person asked for still wakes it."""
    _asleep(client, connect, timeout=1, said=said)
    client.app.state.wake = WakeThat()
    gateway = client.app.state.gateway
    assert client.portal.call(gateway.fell_asleep_by_itself, "node-a") is by_itself
    assert client.portal.call(_filing(client)) is None  # the machine does not come up here
    assert len(client.app.state.wake.sent) == (1 if by_itself else 0)
    gateway._wake_failed.clear()
    client.app.state.wake.sent.clear()
    client.post("/v1/chat/completions", headers=AUTH, json=CHAT)
    assert len(client.app.state.wake.sent) >= 1


def test_an_old_word_of_sleep_does_not_explain_a_later_end(
    client: TestClient, connect, monkeypatch
) -> None:
    """It slept, woke and was shut down later: the reason of now is unknown."""
    node_id, key = _asleep(client, connect, timeout=1, said=(IDLE,))
    asleep = client.app.state.gateway.fell_asleep_by_itself
    assert client.portal.call(asleep, "node-a") is True
    # the connection outlived a short sleep and ended much later
    with monkeypatch.context() as m:
        m.setattr(gateway, "ASLEEP_WITHIN", timedelta(0))
        assert client.portal.call(asleep, "node-a") is False
    # it came back and then went without a word
    node = connect(node_id, key)
    node.handshake()
    node.close()

    def offline() -> None:
        assert client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["connected"] is False
        assert len(_events(client, node_id, "disconnected")) == 2

    eventually(offline)
    assert client.portal.call(asleep, "node-a") is False


def test_a_word_of_sleep_kept_from_before_does_not_explain_the_end(
    client: TestClient, connect
) -> None:
    """It fell asleep while it had no connection. It says so when it is back, and is switched off
    by hand a moment later."""
    node_id, key = _asleep(client, connect, timeout=1)
    node = connect(node_id, key)
    node.handshake()
    kept = msg("event", {"kind": IDLE[0], "data": IDLE[1]})
    kept["ts"] = (hub_now() - timedelta(hours=2)).isoformat()
    node.send(kept)
    eventually(lambda: _at_least(1, _events(client, node_id, "sleeping")))
    node.close()

    def offline() -> None:
        assert len(_events(client, node_id, "disconnected")) == 2

    eventually(offline)
    asleep = client.app.state.gateway.fell_asleep_by_itself
    assert client.portal.call(asleep, "node-a") is False
