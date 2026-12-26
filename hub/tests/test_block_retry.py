"""A block step whose answer broke off on the node is tried once more on another place (issue 2.18).

Live 2026-11-22: gpt-oss was unloaded on node-desk during the last step of two documentation runs
(B26 and D8 Sheets, 55 and 45 finished paragraphs) and both runs ended as failed."""

from types import SimpleNamespace

import pytest

from topcoat_hub.blocks import pick as picks
from topcoat_hub.blocks import service
from topcoat_hub.blocks.engine import BlockFailure
from topcoat_hub.gateway import CUT, GatewayError
from topcoat_hub.model_resolver import ModelResolver
from topcoat_hub.node_policy import AppRow, NodePolicy

OK = {"choices": [{"message": {"content": "ok"}}]}


class Gateway:
    def __init__(self, policy: NodePolicy, answers: list[object]) -> None:
        self.policy = policy
        self.resolver = ModelResolver(self)  # type: ignore[arg-type]
        self.answers = answers
        self.sent: list[str] = []
        self.held: list[tuple[str, str]] = []

    def hold(self, owner: object, node: str, model: str) -> None:
        self.held.append((node, model))

    async def route(self, requested: str) -> SimpleNamespace:
        return SimpleNamespace(candidates=[requested.partition("@")[2]])

    def _has_room(self, node: str) -> bool:
        return True

    async def call_streamed(self, requested: str, path: str, payload, label: str):  # type: ignore[no-untyped-def]
        self.sent.append(requested)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def cut() -> GatewayError:
    return GatewayError(502, "model_error", "the node ended the answer: interrupted", reason=CUT)


HOUSE = NodePolicy(house={"node-desk": "gpt-oss", "node-tower": "coder"})
MSGS = [{"role": "user", "content": "x"}]


def ports(gateway: Gateway) -> service.HubBlockPorts:
    return service.HubBlockPorts(gateway, None, None, None, SimpleNamespace())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_cut_answer_is_tried_once_more_on_the_next_house_node() -> None:
    gw = Gateway(HOUSE, [cut(), OK])
    assert await ports(gw).ask(MSGS, None, 100, 0.0) == ("ok", "coder")
    assert gw.sent == ["gpt-oss@node-desk", "coder@node-tower"]


@pytest.mark.asyncio
async def test_a_step_without_a_pick_follows_the_work_row_not_the_chats() -> None:
    """Live 2026-12-15: the chat's row moved to node-desk; every dev step went there too and
    waited for room, while node-tower, the work row's first node, idled."""
    from topcoat_hub.node_policy import AppRow

    policy = NodePolicy(
        house={"node-desk": "gpt-oss", "node-tower": "coder"},
        applications={
            "chat": AppRow(nodes=("node-desk",)),
            "project": AppRow(nodes=("node-tower", "node-desk")),
        },
    )
    gw = Gateway(policy, [OK])
    assert await ports(gw).ask(MSGS, None, 100, 0.0) == ("ok", "coder")
    assert gw.sent == ["coder@node-tower"]


def _lanes() -> NodePolicy:
    from topcoat_hub.node_policy import AppRow

    return NodePolicy(
        house={"node-desk": "small-9b", "node-tower": "big-35b"},
        applications={
            "check": AppRow(nodes=("node-desk", "node-tower")),
            "project": AppRow(models=("big-35b",), nodes=("node-desk", "node-tower")),
        },
    )


@pytest.mark.asyncio
async def test_a_light_role_goes_to_the_fast_reader_a_code_role_to_a_big_model() -> None:
    """2026-12-15: choosing search terms and places is reading (the 9B model reads ~7x faster);
    planning and writing code stay on the models the work row lists, even when a small one is
    first in the row (live: issue 2.58 was written by the 9B model)."""
    gw = Gateway(_lanes(), [OK, OK])
    assert await ports(gw).ask(MSGS, None, 100, 0.0, role="extract") == ("ok", "small-9b")
    assert await ports(gw).ask(MSGS, None, 100, 0.0, role="author") == ("ok", "big-35b")
    assert gw.sent == ["small-9b@node-desk", "big-35b@node-tower"]
    # only the code role holds its model between steps (Gateway.hold): the reader must not keep
    # the big model's node from loading it
    assert gw.held == [("node-tower", "big-35b")]


@pytest.mark.asyncio
async def test_a_family_in_the_work_row_keeps_its_quantisations_and_drops_the_rest() -> None:
    policy = NodePolicy(
        house={"node-desk": "small-9b-Q8_0", "node-tower": "Big-35B-IQ4_XS"},
        applications={"project": AppRow(models=("family:big-35b",))},
    )
    gw = Gateway(policy, [OK])
    assert await ports(gw).ask(MSGS, None, 100, 0.0, role="author") == ("ok", "Big-35B-IQ4_XS")
    assert gw.sent == ["Big-35B-IQ4_XS@node-tower"]


@pytest.mark.asyncio
async def test_a_second_cut_ends_the_step_and_says_both() -> None:
    gw = Gateway(HOUSE, [cut(), cut()])
    with pytest.raises(BlockFailure, match="once more on coder@node-tower"):
        await ports(gw).ask(MSGS, None, 100, 0.0)
    assert len(gw.sent) == 2


@pytest.mark.asyncio
async def test_other_errors_are_not_repeated() -> None:
    gw = Gateway(HOUSE, [GatewayError(503, "context_full", "the context is full")])
    with pytest.raises(BlockFailure):
        await ports(gw).ask(MSGS, None, 100, 0.0)
    assert gw.sent == ["gpt-oss@node-desk"]


@pytest.mark.asyncio
async def test_a_pick_keeps_its_model_and_only_changes_the_node(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    gw = Gateway(NodePolicy(), [cut(), OK])
    p = ports(gw)

    async def candidates() -> list[picks.Candidate]:
        return [
            picks.Candidate("gpt-oss", "node-desk"),
            picks.Candidate("coder", "node-tower"),
            picks.Candidate("gpt-oss", "node-laptop"),
        ]

    monkeypatch.setattr(p, "candidates", candidates)
    picked = SimpleNamespace(
        requested="gpt-oss@node-desk", model="gpt-oss", node="node-desk", exclusive=False
    )
    assert await p.ask(MSGS, picked, 100, 0.0) == ("ok", "gpt-oss")  # type: ignore[arg-type]
    assert gw.sent == ["gpt-oss@node-desk", "gpt-oss@node-laptop"]
    # no other node with that model: the step ends after the first cut
    gw2 = Gateway(NodePolicy(), [cut()])
    p2 = ports(gw2)

    async def alone() -> list[picks.Candidate]:
        return [picks.Candidate("gpt-oss", "node-desk")]

    monkeypatch.setattr(p2, "candidates", alone)
    with pytest.raises(BlockFailure):
        await p2.ask(MSGS, picked, 100, 0.0)  # type: ignore[arg-type]
    assert gw2.sent == ["gpt-oss@node-desk"]


# #263: a run pinned to a node without room for the model ended "blocked" within 30 s
def busy() -> GatewayError:
    return GatewayError(
        503, "model_unavailable", "no connected node can serve 'm' right now (node-amd: yielded)",
        retry_after=30,
    )  # fmt: skip


def waiting_ports(
    gateway: Gateway, bound: float, monkeypatch
) -> tuple[service.HubBlockPorts, list[float]]:  # type: ignore[no-untyped-def]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(service.asyncio, "sleep", sleep)
    settings = SimpleNamespace(block_room_wait_seconds=bound)
    return service.HubBlockPorts(gateway, None, None, settings, SimpleNamespace()), slept  # type: ignore[arg-type]


PINNED = SimpleNamespace(requested="m@node-amd", model="m", node="node-amd", exclusive=False)
ANY = SimpleNamespace(requested="m", model="m", node="", exclusive=False)


@pytest.mark.asyncio
async def test_no_room_for_the_model_is_a_wait_on_retry_after(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    gw = Gateway(NodePolicy(), [busy(), busy(), OK])
    p, slept = waiting_ports(gw, 600, monkeypatch)
    assert await p.ask(MSGS, ANY, 100, 0.0) == ("ok", "m")  # type: ignore[arg-type]
    assert gw.sent == ["m"] * 3 and slept == [30, 30]
    # a pinned step has waited in the gateway already (Gateway.forward): no second wait here; with
    # no other node for its model and a gateway that cannot say the node's state, it fails
    gw = Gateway(NodePolicy(), [busy()])
    p, slept = waiting_ports(gw, 600, monkeypatch)

    async def alone() -> list[picks.Candidate]:
        return [picks.Candidate("m", "node-amd")]

    monkeypatch.setattr(p, "candidates", alone)
    with pytest.raises(BlockFailure, match=r"m@node-amd: .*node-amd: yielded"):
        await p.ask(MSGS, PINNED, 100, 0.0)  # type: ignore[arg-type]
    assert slept == []


@pytest.mark.asyncio
async def test_the_wait_is_bounded_and_the_failure_names_model_node_and_state(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    gw = Gateway(NodePolicy(), [busy() for _ in range(100)])
    p, slept = waiting_ports(gw, 0, monkeypatch)
    with pytest.raises(BlockFailure, match=r"m: .*node-amd: yielded"):
        await p.ask(MSGS, ANY, 100, 0.0)  # type: ignore[arg-type]
    assert slept == [] and len(gw.sent) == 1


@pytest.mark.asyncio
async def test_a_refusal_no_wait_ends_fails_at_once(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for refusal in (
        GatewayError(503, "node_kept_free", "the nodes that have 'm' are not in the row 'dev'", 30),
        GatewayError(404, "model_not_found", "model 'm' is not on any node"),
    ):
        gw = Gateway(NodePolicy(), [refusal])
        p, slept = waiting_ports(gw, 600, monkeypatch)
        with pytest.raises(BlockFailure, match=f"m@node-amd: .*{refusal.code}"):
            await p.ask(MSGS, PINNED, 100, 0.0)  # type: ignore[arg-type]
        assert slept == [] and len(gw.sent) == 1


@pytest.mark.asyncio
async def test_a_pinned_request_waits_in_the_gateway_for_room(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from topcoat_hub import gateway as gw_mod

    slept: list[float] = []

    waiting: list[dict[tuple[str, str], int]] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        waiting.append(dict(fake._pinned_waits))

    monkeypatch.setattr(gw_mod.asyncio, "sleep", sleep)
    answers: list[object] = []
    calls: list[str] = []

    async def once(requested, *args):  # type: ignore[no-untyped-def]
        calls.append(requested)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    fake = SimpleNamespace(
        settings=SimpleNamespace(gateway_pinned_wait_seconds=900, gateway_retry_after_seconds=30),
        _forward_once=once,
        _pinned_waits={},
    )
    # pinned: no room twice, then the node is free
    answers[:] = [busy(), busy(), "upstream"]
    got = await gw_mod.Gateway.forward(
        fake, "m@node-amd", "POST", "/v1/chat/completions", {}, wait_pinned=True
    )  # type: ignore[arg-type]
    assert got == "upstream" and slept == [30, 30] and len(calls) == 3
    # while it waits, the node counts as wanted by a pinned run: no resident is put there (D129)
    assert waiting == [{("node-amd", "m"): 1}] * 2 and fake._pinned_waits == {}
    # a chat answer or a /v1 client (no wait_pinned) hears it at once and retries itself
    answers[:], slept[:], calls[:] = [busy()], [], []
    with pytest.raises(GatewayError):
        await gw_mod.Gateway.forward(fake, "m@node-amd", "POST", "/v1/chat/completions", {})  # type: ignore[arg-type]
    assert slept == []
    # not pinned: answered at once (the candidates already took every node that has the model)
    answers[:], slept[:], calls[:] = [busy()], [], []
    with pytest.raises(GatewayError):
        await gw_mod.Gateway.forward(fake, "m", "POST", "/v1/chat/completions", {})  # type: ignore[arg-type]
    assert slept == []
    # a refusal no wait ends, pinned or not
    kept = GatewayError(503, "node_kept_free", "kept free", retry_after=30)
    answers[:] = [kept]
    with pytest.raises(GatewayError, match="kept free"):
        await gw_mod.Gateway.forward(
            fake, "m@node-amd", "POST", "/v1/chat/completions", {}, wait_pinned=True
        )  # type: ignore[arg-type]
    assert slept == []


@pytest.mark.asyncio
async def test_a_cut_answer_moves_between_workers_when_only_workers_are_left(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """#636 review: every GPU node gone, the pool holds only workers (marked as such); a pick
    without ``worker`` landed on one of them and its retry still finds the other."""
    gw = Gateway(NodePolicy(), [cut(), OK])
    p = ports(gw)
    pool = [
        picks.Candidate("small", "node-laptop", worker=True),
        picks.Candidate("small", "node-cpu", worker=True),
    ]

    async def candidates() -> list[picks.Candidate]:
        return pool

    monkeypatch.setattr(p, "candidates", candidates)
    picked = picks.evaluate({}, pool)
    assert picked and not picked.worker
    assert await p.ask(MSGS, picked, 100, 0.0) == ("ok", "small")
    assert len(gw.sent) == 2 and gw.sent[0] != gw.sent[1]
    # a worker pick's retry stays on the workers; a staff pick's never goes there
    staff = [picks.Candidate("small", "node-a"), *pool]
    gw2 = Gateway(NodePolicy(), [cut(), cut()])
    p2 = ports(gw2)

    async def mixed() -> list[picks.Candidate]:
        return staff

    monkeypatch.setattr(p2, "candidates", mixed)
    on_a = picks.Picked("small", "node-a", "best of the pool")
    with pytest.raises(BlockFailure):
        await p2.ask(MSGS, on_a, 100, 0.0)
    assert gw2.sent == ["small@node-a"]  # no other non-worker node: no retry onto a worker


@pytest.mark.asyncio
async def test_a_code_role_waits_for_the_work_rows_model_when_its_node_sleeps() -> None:
    """Live 2026-12-16: node-nvidia slept, the pick found no node that could take it now, and the
    plan steps fell back to the default model (the 9B). A code role stays pinned to the big model
    (the gateway's pinned route wakes or waits); a light role may go elsewhere."""

    class Asleep(Gateway):
        async def route(self, requested: str) -> SimpleNamespace:
            if requested.endswith("@node-tower"):
                raise GatewayError(503, "node_offline", "node-tower: offline")
            return await super().route(requested)

    gw = Asleep(_lanes(), [OK])
    assert await ports(gw).ask(MSGS, None, 100, 0.0, role="author") == ("ok", "big-35b")
    assert gw.sent == ["big-35b@node-tower"]


# 2026-12-16: a game on the node of a picked step. The node frees its GPU at once (it unloads the
# model, the answer breaks off); the step goes elsewhere or waits for the node, the run lives on.
class Gaming(Gateway):
    def __init__(self, answers: list[object], states: list[str]) -> None:
        super().__init__(NodePolicy(), answers)
        self.states = states
        self.asked: list[str] = []

    async def node_state(self, name: str) -> str:
        self.asked.append(name)
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


def parking_ports(
    gateway: Gateway, monkeypatch, bound: float = 3600.0
) -> tuple[service.HubBlockPorts, list[float], list[tuple[str, dict]]]:  # type: ignore[no-untyped-def,type-arg]
    slept: list[float] = []
    told: list[tuple[str, dict]] = []  # type: ignore[type-arg]

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(service.asyncio, "sleep", sleep)
    settings = SimpleNamespace(
        block_room_wait_seconds=0, block_park_seconds=bound, block_park_poll_seconds=30
    )
    p = service.HubBlockPorts(gateway, None, None, settings, SimpleNamespace())  # type: ignore[arg-type]
    p.on_event = lambda what, data: told.append((what, data))

    async def alone() -> list[picks.Candidate]:
        return [picks.Candidate("m", "node-amd")]

    monkeypatch.setattr(p, "candidates", alone)
    return p, slept, told


ON_LU = picks.Picked("m", "node-amd", "fixed")


@pytest.mark.asyncio
async def test_a_step_cut_by_a_game_waits_for_its_node_and_goes_on(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    gw = Gaming([cut(), OK], ["busy_gaming", "busy_gaming", "available"])
    p, slept, told = parking_ports(gw, monkeypatch)
    assert await p.ask(MSGS, ON_LU, 100, 0.0) == ("ok", "m")
    assert gw.sent == ["m@node-amd", "m@node-amd"] and slept == [30, 30]
    # the live view says it once, with the node and its state
    assert told == [("node_wait", {"node": "node-amd", "state": "busy_gaming"})]


@pytest.mark.asyncio
async def test_a_pinned_step_with_no_room_while_gaming_parks_too(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The gateway waited its bound for room on the gaming node; the step parks, not fails."""
    gw = Gaming([busy(), OK], ["busy_gaming", "available"])
    p, slept, _ = parking_ports(gw, monkeypatch)
    assert await p.ask(MSGS, ON_LU, 100, 0.0) == ("ok", "m")
    assert gw.sent == ["m@node-amd", "m@node-amd"] and slept == [30]


@pytest.mark.asyncio
async def test_the_park_is_bounded_and_an_offline_node_is_not_waited_for(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    gw = Gaming([cut()], ["busy_gaming"])
    p, slept, _ = parking_ports(gw, monkeypatch, bound=0)
    with pytest.raises(BlockFailure):
        await p.ask(MSGS, ON_LU, 100, 0.0)
    assert gw.sent == ["m@node-amd"] and slept == []
    gw = Gaming([cut()], ["offline"])
    p, slept, _ = parking_ports(gw, monkeypatch)
    with pytest.raises(BlockFailure):
        await p.ask(MSGS, ON_LU, 100, 0.0)
    assert gw.sent == ["m@node-amd"] and slept == []


@pytest.mark.asyncio
async def test_a_cut_on_a_node_that_is_free_again_is_asked_once_more_there(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    gw = Gaming([cut(), OK], ["available"])
    p, slept, told = parking_ports(gw, monkeypatch)
    assert await p.ask(MSGS, ON_LU, 100, 0.0) == ("ok", "m")
    assert gw.sent == ["m@node-amd", "m@node-amd"] and slept == [] and told == []


@pytest.mark.asyncio
async def test_a_step_that_moves_to_another_node_says_so() -> None:
    gw = Gateway(HOUSE, [cut(), OK])
    p = ports(gw)
    told: list[tuple[str, dict]] = []  # type: ignore[type-arg]
    p.on_event = lambda what, data: told.append((what, data))
    assert await p.ask(MSGS, None, 100, 0.0) == ("ok", "coder")
    assert told == [("node_moved", {"node": "node-desk"})]
