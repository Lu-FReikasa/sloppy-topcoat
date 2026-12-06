"""Parts of a research team take one node each before a node's second slot (#354 step 5)."""

import asyncio
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_blocks import FakePorts
from topcoat_hub import node_chain, research_profile
from topcoat_hub.blocks import program
from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.gateway import Gateway, GatewayError
from topcoat_hub.job_log import set_job_context
from topcoat_hub.model_resolver import ModelResolver
from topcoat_hub.node_policy import NodePolicy

CHAIN = [("node-amd", "gpt-oss"), ("node-nvidia", "coder"), ("node-c", "small")]


class Nodes:
    """Nodes with free places and agent runs; a node not named cannot take anything now."""

    def __init__(self, free: dict[str, int], runs: dict[str, int]) -> None:
        self.free, self.runs = free, runs
        self.policy = NodePolicy(house={n: m for n, m in CHAIN})
        self.resolver = ModelResolver(self)  # type: ignore[arg-type]
        self.claimed: list[str] = []
        self.settings = SimpleNamespace(research_min_context=0)

    async def route_now(self, requested: str) -> SimpleNamespace:
        node = requested.partition("@")[2]
        if node not in self.free:
            raise GatewayError(503, "model_unavailable", f"{node} is offline")
        return SimpleNamespace(candidates=[SimpleNamespace(name=node)])

    route = route_now

    def _has_room(self, cand: SimpleNamespace) -> bool:
        return self.free[cand.name] > 0

    def free_places(self, cand: SimpleNamespace) -> int:
        return self.free[cand.name]

    def agent_runs(self, node: str) -> int:
        return self.runs.get(node, 0)

    def claim_run(self, node: str) -> None:
        self.claimed.append(node)
        self.runs[node] = self.runs.get(node, 0) + 1


def pick(gw: Nodes, spread: bool) -> node_chain.Pick | None:
    return asyncio.run(node_chain.pick(gw, CHAIN, spread=spread))  # type: ignore[arg-type]


def test_a_part_takes_the_node_with_the_fewest_runs_before_a_second_slot() -> None:
    # node-amd has two slots and runs one part already; node-nvidia is free and runs none
    gw = Nodes({"node-amd": 1, "node-nvidia": 1, "node-c": 1}, {"node-amd": 1, "node-c": 1})
    assert pick(gw, spread=False).node == "node-amd"  # other work: the row's order, as before
    assert pick(gw, spread=True).node == "node-nvidia"
    # every free node runs a part: the row's order decides, the second slot is used
    gw.runs["node-nvidia"] = 1
    assert pick(gw, spread=True).node == "node-amd"


def test_a_full_or_absent_node_is_no_spread_target() -> None:
    gw = Nodes({"node-amd": 1, "node-nvidia": 0}, {"node-amd": 2})
    assert pick(gw, spread=True).node == "node-amd"  # node-nvidia is full, node-c is gone
    gw = Nodes({"node-amd": 0, "node-nvidia": 0}, {})
    assert pick(gw, spread=True).node == "node-amd"  # all full: the first, its queue decides


def test_parts_started_together_spread_over_the_nodes() -> None:
    gw = Nodes({"node-amd": 2, "node-nvidia": 1, "node-c": 1}, {})

    async def three() -> list[str]:
        out = []
        for _ in range(3):  # each part claims its node before the next one asks
            set_job_context(task_id=uuid.uuid4(), application="research", part=True)
            out.append((await gw.resolver.resolve("agent", application="research")).requested)
        return out

    assert asyncio.run(three()) == ["gpt-oss@node-amd", "coder@node-nvidia", "small@node-c"]
    assert gw.claimed == ["node-amd", "node-nvidia", "node-c"]


def test_other_agent_work_keeps_the_rows_order_and_claims_nothing() -> None:
    gw = Nodes({"node-amd": 2, "node-nvidia": 1}, {"node-amd": 1})

    async def one() -> str:
        set_job_context(task_id=uuid.uuid4(), application="research", part=None)
        return (await gw.resolver.resolve("agent", application="research")).node or ""

    assert asyncio.run(one()) == "node-amd" and gw.claimed == []


def test_the_free_places_of_the_row_leave_out_nodes_that_cannot_take_work() -> None:
    gw = Nodes({"node-amd": 2, "node-nvidia": 0}, {})
    places = asyncio.run(node_chain.free_places(gw, CHAIN))  # type: ignore[arg-type]
    assert places == {"node-amd": 2, "node-nvidia": 0}


def test_the_gateway_counts_leases_turns_and_fresh_claims_per_node() -> None:
    gw: Any = object.__new__(Gateway)
    gw.settings = SimpleNamespace(gateway_lease_seconds=1800.0)
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    gw._leases = {a: ("node-amd", "m", time.monotonic())}
    gw._busy = {1: {"node": "node-amd", "kind": "agent", "task_id": str(a)},  # the same run
                2: {"node": "node-amd", "kind": "agent", "task_id": str(b)},
                3: {"node": "node-amd", "kind": "chat"}}  # fmt: skip
    gw._claims = {}
    assert gw.agent_runs("node-amd") == 2 and gw.agent_runs("node-nvidia") == 0
    set_job_context(task_id=c)
    gw.claim_run("node-nvidia")
    assert gw.agent_runs("node-nvidia") == 0  # the run itself is not counted (review)
    assert gw.run_node() == "node-nvidia"
    set_job_context(task_id=uuid.uuid4())  # another run sees the claim
    assert gw.agent_runs("node-nvidia") == 1
    gw._claims[c] = ("node-nvidia", time.monotonic() - 1000)  # a claim lapses
    assert gw.agent_runs("node-nvidia") == 0
    gw.residents = None
    gw._claims[c] = ("node-nvidia", time.monotonic())
    gw.release_lease(c)  # the run ended
    assert gw.agent_runs("node-nvidia") == 0


def test_only_a_block_programs_part_is_a_part() -> None:
    head = f"{research_profile.depth_line('default')}\n{research_profile.NO_REPORT_LINE}\nq"
    assert research_profile.is_part(head, from_block=True)
    assert not research_profile.is_part(head, from_block=False)  # a person's text never
    assert not research_profile.is_part(f"{research_profile.depth_line('thorough')}\nq", True)


# --- max_parallel: places ------------------------------------------------------------------------


def _loop(width: Any) -> dict[str, Any]:
    return {
        "name": "t",
        "inputs": {"question": "text"},
        "stack": [
            {"b": "ask", "prompt": "split", "as": "texts", "out": "subs"},
            {
                "b": "for_each",
                "in": "subs",
                "as": "sub",
                "max_parallel": width,
                "stack": [{"b": "ask", "prompt": "{{sub}}", "out": "a"}],
            },
        ],
    }


@pytest.mark.parametrize(("places", "width"), [(None, 3), (20, 8), (0, 1), (2, 2)])
def test_places_sets_the_width_from_the_port(places: int | None, width: int) -> None:
    ports = FakePorts(
        lambda m, msgs: (
            '["1","2","3","4","5","6","7","8","9"]' if "split" in msgs[-1]["content"] else "x"
        )
    )
    ports.delay = 0.01
    if places is not None:

        async def free_places() -> int:
            return places

        ports.free_places = free_places  # type: ignore[attr-defined]
    result = asyncio.run(BlockEngine(ports, seed=1).run(_loop("places"), {"question": "q"}))
    assert result.status == "ok", result.error
    assert [s["rounds_at_once"] for s in result.steps if s["event"] == "width"] == [width]
    assert ports.peak == width


def test_the_validator_takes_places_and_numbers_only() -> None:
    program.validate(_loop("places"))
    with pytest.raises(program.ProgramError, match="or places"):
        program.validate(_loop("many"))


class CountingNodes(Nodes):
    """Nodes whose runs and claims are counted by the gateway's own code (review of PR #539)."""

    agent_runs = Gateway.agent_runs
    claim_run = Gateway.claim_run
    run_node = Gateway.run_node
    _live_leases = Gateway._live_leases

    def __init__(self, free: dict[str, int]) -> None:
        super().__init__(free, {})
        self.settings = SimpleNamespace(research_min_context=0, gateway_lease_seconds=1800.0)
        self._leases: dict[uuid.UUID, tuple[str, str, float]] = {}
        self._busy: dict[int, dict[str, Any]] = {}
        self._claims: dict[uuid.UUID, tuple[str, float]] = {}

    async def route_now(self, requested: str) -> SimpleNamespace:
        await asyncio.sleep(0)  # a real route awaits: other parts run in between
        return await super().route_now(requested)

    route = route_now


def test_a_part_asking_again_stays_on_its_node() -> None:
    # the agent loop asks the resolver before every turn (tool mode, then the call itself); the
    # part's own claim and lease must not push it to another node
    gw = CountingNodes({"node-amd": 1, "node-nvidia": 1, "node-c": 1})

    async def turns() -> list[str]:
        set_job_context(task_id=uuid.uuid4(), application="research", part=True)
        out = [(await gw.resolver.resolve("agent", application="research")).node or ""]
        out.append((await gw.resolver.resolve("agent", application="research")).node or "")
        task = next(iter(gw._claims))
        gw._leases[task] = ("node-amd", "gpt-oss", time.monotonic())  # after its first turn
        gw._claims.clear()
        out.append((await gw.resolver.resolve("agent", application="research")).node or "")
        return out

    assert asyncio.run(turns()) == ["node-amd", "node-amd", "node-amd"]


def test_parts_resolving_at_the_same_moment_take_different_nodes() -> None:
    gw = CountingNodes({"node-amd": 2, "node-nvidia": 1, "node-c": 1})

    async def part() -> str:
        set_job_context(task_id=uuid.uuid4(), application="research", part=True)
        return (await gw.resolver.resolve("agent", application="research")).node or ""

    async def three() -> list[str]:
        return list(await asyncio.gather(part(), part(), part()))

    assert sorted(asyncio.run(three())) == ["node-amd", "node-c", "node-nvidia"]
