"""Issue 2.58: a chat answer whose place cannot be reserved hands over instead of ending in a 503
without a word. Live 2026-12-13: the Akten chat's row chose node-amd, which had no room for the
model, while node-nvidia (first in the row) slept; nothing was woken,
tried or logged."""

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub.chat_engine.pipeline import reserve
from topcoat_hub.gateway import GatewayError

ROW = [("node-nvidia", "big"), ("node-amd", "big"), ("laptop", "small")]


def no_room(where: str) -> GatewayError:
    return GatewayError(503, "model_unavailable", f"{where} has no room for 'big'")


class Resolver:
    def __init__(self, chain: list[tuple[str, str]]) -> None:
        self.chain = chain

    async def row_chain(self, role: str, application: str | None) -> list[tuple[str, str]]:
        assert role == "answer"
        return self.chain

    async def resolve(self, role: str, **kw: Any) -> SimpleNamespace:
        node, model = self.chain[0]
        return SimpleNamespace(node=node, model=model, requested=f"{model}@{node}")


class Gateway:
    def __init__(self, answers: dict[str, Any], states: dict[str, str]) -> None:
        self.answers, self.states = answers, states
        self.resolver = Resolver(ROW)
        self.asked: list[str] = []

    async def node_state(self, name: str) -> str:
        return self.states.get(name, "offline")

    async def reserve(self, requested: str) -> Any:
        self.asked.append(requested)
        got = self.answers.get(requested, no_room(requested))
        if isinstance(got, Exception):
            raise got
        return got


def turn(requested: str, picked: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        requested=requested, model=requested.partition("@")[0], picked=picked,
        row="project", application="project", chain_from=None, chain_state=None,
    )  # fmt: skip


@pytest.mark.asyncio
async def test_the_rows_next_node_answers_and_a_sleeping_one_is_tried_last(caplog) -> None:  # type: ignore[no-untyped-def]
    gw = Gateway(
        {
            "big@node-amd": no_room("node-amd"),
            "small@laptop": "placed-laptop",
            "big@node-nvidia": "woke",
        },
        {"node-nvidia": "offline", "node-amd": "available", "laptop": "available"},
    )
    t = turn("big@node-amd")
    with caplog.at_level(logging.WARNING, logger="topcoat_hub.chat_engine.pipeline"):
        assert await reserve(SimpleNamespace(gateway=gw), t) == "placed-laptop"
    # the awake node first, the sleeping one would come last
    assert gw.asked == ["big@node-amd", "small@laptop"]
    assert (t.requested, t.model, t.chain_from) == ("small@laptop", "small", "node-amd")
    # (1) the refusal is in the log with model, node and code
    assert any(
        "model=big node=node-amd code=model_unavailable" in r.getMessage() for r in caplog.records
    )


@pytest.mark.asyncio
async def test_with_no_awake_node_left_the_sleeping_house_node_is_woken() -> None:
    gw = Gateway(
        {"big@node-amd": no_room("node-amd"), "big@node-nvidia": "woke"},
        {"node-nvidia": "offline", "node-amd": "available", "laptop": "busy_gaming"},
    )
    t = turn("big@node-amd")
    assert await reserve(SimpleNamespace(gateway=gw), t) == "woke"
    # the gaming laptop is left out, node-nvidia' reservation wakes it (Gateway.candidates)
    assert gw.asked == ["big@node-amd", "big@node-nvidia"]


@pytest.mark.asyncio
async def test_when_no_node_of_the_row_takes_it_the_first_refusal_stands() -> None:
    gw = Gateway({}, {"node-nvidia": "offline", "node-amd": "available", "laptop": "available"})
    with pytest.raises(GatewayError, match="node-amd has no room"):
        await reserve(SimpleNamespace(gateway=gw), turn("big@node-amd"))
    assert gw.asked == ["big@node-amd", "small@laptop", "big@node-nvidia"]


@pytest.mark.asyncio
async def test_a_model_that_is_nowhere_stays_an_error_picked_or_not() -> None:
    """Lu 2026-12-17: a model the person named is not answered by another one in its place."""
    for picked in (False, True):
        gone = GatewayError(404, "model_not_found", "model 'x' is not on any node")
        gw = Gateway({"x@node-amd": gone}, {"node-amd": "available"})
        with pytest.raises(GatewayError) as caught:
            await reserve(SimpleNamespace(gateway=gw), turn("x@node-amd", picked=picked))
        assert caught.value.status == 404 and gw.asked == ["x@node-amd"]


@pytest.mark.asyncio
async def test_a_pick_of_the_person_that_is_busy_still_hands_over_to_the_row() -> None:
    gw = Gateway(
        {
            "mine@node-amd": GatewayError(503, "model_unavailable", "node-amd: busy"),
            "big@node-nvidia": "p",
        },
        {"node-nvidia": "available"},
    )
    t = turn("mine@node-amd", picked=True)
    assert await reserve(SimpleNamespace(gateway=gw), t) == "p"
    assert (t.requested, t.chain_from, t.chain_state) == (
        "big@node-nvidia",
        "node-amd",
        "busy_gaming",
    )


@pytest.mark.asyncio
async def test_the_default_model_without_a_node_hands_over_to_the_row_too() -> None:
    """Live 2026-12-17: node-amd was gaming, no node of the chat row was "able now", the default
    model went out without a node and the chat got a 503."""
    gw = Gateway(
        {"small@laptop": "placed"},
        {"node-nvidia": "busy_gaming", "node-amd": "busy_gaming", "laptop": "available"},
    )
    t = turn("big")
    assert await reserve(SimpleNamespace(gateway=gw), t) == "placed"
    assert gw.asked == ["big", "small@laptop"]
    # the answer says whom it stands in for: the row's first node its owner uses
    assert (t.requested, t.chain_from, t.chain_state) == (
        "small@laptop",
        "node-nvidia",
        "busy_gaming",
    )
