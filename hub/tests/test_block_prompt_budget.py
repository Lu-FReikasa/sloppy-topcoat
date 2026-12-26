"""A block ``ask`` step is cut to the context of the node that serves it (#604).

The lead of an issue investigation reads up to 40,000 characters of findings plus the wiki
excerpt and decisions (roughly 13-18k tokens); on a model loaded with 8k or 16k its late rounds
overflowed, because block steps neither fitted their prompt nor asked for a context."""

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_blocks import FakePorts, prog
from topcoat_hub.blocks import prompt_budget, service
from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.gateway import GatewayError
from topcoat_hub.model_resolver import ModelResolver
from topcoat_hub.node_policy import NodePolicy

OK = {"choices": [{"message": {"content": "ok"}}]}


def findings(rounds: int) -> str:
    """Rounds of findings as the investigation writes them: prose, and a quote per round."""
    parts = ["QUESTION: why does the hub drop the session?"]
    for i in range(rounds):
        parts.append(f"round {i}: " + "the reader looked at the gateway and found nothing. " * 20)
        parts.append(f"hub/src/topcoat_hub/gateway_{i}.py:{100 + i} closes the socket early")
    parts.append("NEWEST: the last round's answer")
    return "\n".join(parts)


def test_a_text_that_fits_stays_as_it_is() -> None:
    text = findings(2)
    assert prompt_budget.trim_text(text, len(text)) == text


def test_the_cut_keeps_the_start_the_newest_part_and_the_quotes_between() -> None:
    text = findings(60)
    cut = prompt_budget.trim_text(text, 12_000)
    assert len(cut) <= 12_000
    assert cut.startswith("QUESTION: why does the hub drop the session?")
    assert cut.endswith("NEWEST: the last round's answer")
    assert "characters left out to fit the model's context" in cut
    # a quote from the middle survives without its prose around it
    assert "hub/src/topcoat_hub/gateway_20.py:120 closes the socket early" in cut
    assert "round 20:" not in cut


def test_when_the_quotes_do_not_all_fit_the_newest_are_kept() -> None:
    text = findings(400)
    cut = prompt_budget.trim_text(text, 6_000)
    assert len(cut) <= 6_000
    middle = cut.split("their path:line quotes follow]")[1]
    assert "gateway_399.py:499" in cut and "gateway_10.py:110" not in cut
    assert "gateway_" in middle.split("[... the newest part follows]")[0]


def test_a_time_of_day_is_no_quote() -> None:
    assert prompt_budget.QUOTE.search("the run started at 12:30") is None
    assert prompt_budget.QUOTE.search("see web/src/blocks/edit.ts:41") is not None


def test_the_budget_leaves_room_for_the_answer() -> None:
    chars = prompt_budget.budget_chars(8192, 3500)
    assert chars == int((8192 - 3500 - prompt_budget.MARGIN_TOKENS) * 3.0)
    assert prompt_budget.budget_chars(2048, 3500) == prompt_budget.MIN_CHARS


def test_fit_cuts_the_longest_message_and_leaves_the_system_prompt() -> None:
    system = {"role": "system", "content": "You lead an issue investigation."}
    user = {"role": "user", "content": findings(80)}
    fitted, left_out = prompt_budget.fit([system, user], 10_000)
    assert fitted[0] == system
    assert left_out > 0 and prompt_budget.message_chars(fitted) <= 10_000
    assert user["content"] == findings(80)  # the caller's messages are not changed


def test_a_long_system_prompt_is_never_cut() -> None:
    system = {"role": "system", "content": "RULE: answer with JSON only.\n" + "x" * 20_000}
    user = {"role": "user", "content": findings(80)}
    fitted, _ = prompt_budget.fit([system, user], 10_000)
    assert fitted[0] == system and fitted[1]["content"] != user["content"]
    alone, left_out = prompt_budget.fit([system], 10_000)
    assert alone == [system] and left_out == 0


class Gateway:
    """Reserves a node with a small context and records what was sent."""

    def __init__(self, context: int | None, refuse: bool = False, reload: bool = True) -> None:
        self.policy = NodePolicy()
        self.resolver = ModelResolver(self)  # type: ignore[arg-type]
        self.context = context
        self.refuse = refuse
        self.reload = reload  # what upsize does: reload with the floor, or refuse (node busy)
        self.reserved: list[tuple[str, int]] = []
        self.upsized: list[int] = []
        self.sent: list[dict[str, Any]] = []

    async def reserve(self, requested: str, min_context: int = 0) -> SimpleNamespace:
        self.reserved.append((requested, min_context))
        if self.refuse:
            raise GatewayError(503, "busy", "the node is busy")
        return SimpleNamespace(
            context_length=self.context, cand=SimpleNamespace(name="node-a"), model="coder"
        )

    async def upsize(self, cand: Any, model: str, min_context: int, fill: bool = False) -> bool:
        self.upsized.append(min_context)
        if self.reload:
            self.context = min_context
        return self.reload

    async def call_streamed(
        self, requested, path, payload, label="", min_context=0, placement=None
    ):  # type: ignore[no-untyped-def]
        self.sent.append({**payload, "min_context": min_context, "placement": placement})
        return OK


def ports(gateway: Gateway, **settings: Any) -> service.HubBlockPorts:
    return service.HubBlockPorts(gateway, None, None, SimpleNamespace(**settings), None)  # type: ignore[arg-type]


PICKED = SimpleNamespace(requested="coder@node-a", model="coder", exclusive=False, node="node-a")


@pytest.mark.asyncio
async def test_a_long_step_is_cut_to_the_reserved_nodes_context() -> None:
    gw = Gateway(context=8192)
    messages = [{"role": "user", "content": findings(80)}]
    assert await ports(gw).ask(messages, PICKED, 3500, 0.0) == ("ok", "coder")  # type: ignore[arg-type]
    assert gw.reserved == [("coder@node-a", 0)]
    sent = gw.sent[0]
    assert sent["placement"] is not None  # the call goes to the node the budget came from
    assert prompt_budget.message_chars(sent["messages"]) <= prompt_budget.budget_chars(8192, 3500)
    assert sent["messages"][0]["content"].endswith("NEWEST: the last round's answer")


@pytest.mark.asyncio
async def test_the_planner_asks_for_its_context_and_is_budgeted_with_it() -> None:
    gw = Gateway(context=8192)
    messages = [{"role": "user", "content": findings(80)}]
    p = ports(gw, block_planner_min_context=16384)
    await p.ask(messages, PICKED, 3500, 0.0, role="planner")  # type: ignore[arg-type]
    # loaded with 8192: reloaded with the floor, then reserved again to learn the real context
    assert gw.upsized == [16384]
    assert gw.reserved == [("coder@node-a", 16384), ("coder@node-a", 16384)]
    sent = gw.sent[0]
    assert sent["min_context"] == 16384
    assert prompt_budget.message_chars(sent["messages"]) <= prompt_budget.budget_chars(16384, 3500)
    assert prompt_budget.message_chars(sent["messages"]) > prompt_budget.budget_chars(8192, 3500)


@pytest.mark.asyncio
async def test_a_planner_whose_node_is_not_reloaded_fits_the_context_it_has() -> None:
    # the gateway refuses the reload (the node answers somebody, a reload failed a moment ago):
    # the request runs with 8192 tokens, so the prompt must fit 8192, not the floor
    gw = Gateway(context=8192, reload=False)
    messages = [{"role": "user", "content": findings(80)}]
    p = ports(gw, block_planner_min_context=16384)
    await p.ask(messages, PICKED, 3500, 0.0, role="planner")  # type: ignore[arg-type]
    assert gw.upsized == [16384] and gw.reserved == [("coder@node-a", 16384)]
    assert prompt_budget.message_chars(gw.sent[0]["messages"]) <= prompt_budget.budget_chars(
        8192, 3500
    )


@pytest.mark.asyncio
async def test_a_thinking_planner_gets_room_for_its_reasoning_beside_its_answer() -> None:
    gw = Gateway(context=8192)
    messages = [{"role": "user", "content": "plan this"}]
    p = ports(gw, block_planner_min_context=16384, block_planner_think_tokens=6000)
    await p.ask(messages, PICKED, 3500, 0.0, think=True, role="planner")  # type: ignore[arg-type]
    sent = gw.sent[0]
    assert sent["max_tokens"] == 9500 and sent["reasoning_budget_tokens"] == 6000
    assert sent["reasoning_effort"] == "low"
    assert sent["chat_template_kwargs"] == {"enable_thinking": True}
    assert sent["min_context"] == 22384


@pytest.mark.asyncio
@pytest.mark.parametrize("floor", [16384, 0])
async def test_a_small_node_reads_the_prompt_instead_of_thinking(floor: int) -> None:
    """The node is not reloaded with more context: the reasoning's 6000 tokens would leave the
    prompt 2000 characters of 8192 tokens."""
    gw = Gateway(context=8192, reload=False)
    messages = [{"role": "user", "content": findings(80)}]
    p = ports(gw, block_planner_min_context=floor, block_planner_think_tokens=6000)
    await p.ask(messages, PICKED, 2500, 0.0, think=True, role="planner")  # type: ignore[arg-type]
    sent = gw.sent[0]
    assert sent["max_tokens"] == 2500 and "reasoning_budget_tokens" not in sent
    assert "reasoning_effort" not in sent and sent["min_context"] == floor
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    room = prompt_budget.budget_chars(8192, 2500)
    assert room * 0.8 < prompt_budget.message_chars(sent["messages"]) <= room


@pytest.mark.asyncio
async def test_a_node_without_memory_for_the_reasoning_plans_without_it() -> None:
    """The model is not loaded and fits with the planner's floor only: the step still runs."""

    class Small(Gateway):
        async def reserve(self, requested: str, min_context: int = 0) -> SimpleNamespace:
            if min_context > 16384:
                raise GatewayError(
                    503, "model_unavailable", "no room", reason="insufficient_memory"
                )
            return await super().reserve(requested, min_context)

    gw = Small(context=16384)
    messages = [{"role": "user", "content": findings(80)}]
    p = ports(gw, block_planner_min_context=16384, block_planner_think_tokens=6000)
    await p.ask(messages, PICKED, 2500, 0.0, think=True, role="planner")  # type: ignore[arg-type]
    sent = gw.sent[0]
    assert sent["max_tokens"] == 2500 and sent["min_context"] == 16384
    assert sent["placement"] is not None and "reasoning_budget_tokens" not in sent


@pytest.mark.asyncio
async def test_a_node_that_reloads_with_the_floor_only_gets_the_floor() -> None:
    class Middle(Gateway):
        async def upsize(self, cand: Any, model: str, min_context: int, fill: bool = False) -> bool:
            self.reload = min_context <= 16384
            return await super().upsize(cand, model, min_context, fill)

    gw = Middle(context=8192)
    messages = [{"role": "user", "content": findings(80)}]
    p = ports(gw, block_planner_min_context=16384, block_planner_think_tokens=6000)
    await p.ask(messages, PICKED, 2500, 0.0, think=True, role="planner")  # type: ignore[arg-type]
    assert gw.upsized == [22384, 16384] and gw.sent[0]["max_tokens"] == 2500
    room = prompt_budget.budget_chars(16384, 2500)
    assert room * 0.8 < prompt_budget.message_chars(gw.sent[0]["messages"]) <= room


@pytest.mark.asyncio
async def test_a_model_without_a_thinking_mode_gets_no_room_for_it() -> None:
    gw = Gateway(context=8192)
    coder = SimpleNamespace(
        requested="qwen3-coder@node-a", model="qwen3-coder", exclusive=False, node="node-a"
    )
    p = ports(gw, block_planner_min_context=16384, block_planner_think_tokens=6000)
    messages = [{"role": "user", "content": findings(80)}]
    await p.ask(messages, coder, 2500, 0.0, think=True, role="planner")  # type: ignore[arg-type]
    assert gw.sent[0]["max_tokens"] == 2500 and gw.upsized == [16384]


@pytest.mark.asyncio
async def test_with_no_think_tokens_the_planner_does_not_think() -> None:
    gw = Gateway(context=8192)
    messages = [{"role": "user", "content": "plan this"}]
    p = ports(gw, block_planner_think_tokens=0)
    await p.ask(messages, PICKED, 3500, 0.0, think=True, role="planner")  # type: ignore[arg-type]
    sent = gw.sent[0]
    assert sent["max_tokens"] == 3500 and "reasoning_budget_tokens" not in sent
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.asyncio
async def test_a_short_step_needs_no_reservation() -> None:
    gw = Gateway(context=8192)
    messages = [{"role": "user", "content": "a short question"}]
    await ports(gw).ask(messages, PICKED, 500, 0.0)  # type: ignore[arg-type]
    assert gw.reserved == [] and gw.sent[0]["messages"] == messages


@pytest.mark.asyncio
async def test_a_failed_reservation_sends_the_prompt_as_before() -> None:
    gw = Gateway(context=8192, refuse=True)
    messages = [{"role": "user", "content": findings(80)}]
    await ports(gw).ask(messages, PICKED, 3500, 0.0)  # type: ignore[arg-type]
    assert gw.sent[0]["messages"] == messages and gw.sent[0]["placement"] is None


class RolePorts(FakePorts):
    def __init__(self) -> None:
        super().__init__(lambda m, msgs: "a plan")
        self.roles: list[str] = []

    async def ask(
        self, messages, picked, max_tokens, temperature, think=None, schema=None, role=""
    ):  # type: ignore[no-untyped-def]
        self.roles.append(role)
        return await super().ask(messages, picked, max_tokens, temperature, think, schema)


def test_the_engine_passes_the_blocks_role_to_a_port_that_takes_it() -> None:
    ports_ = RolePorts()
    p = prog(
        {"b": "ask", "prompt": "{{question}}", "out": "a", "role": "planner"},
        {"b": "ask", "prompt": "{{a}}", "out": "b"},
    )
    result = asyncio.run(BlockEngine(ports_, seed=1).run(p, {"question": "why?"}))
    assert result.status == "ok"
    assert ports_.roles == ["planner", ""]


def test_a_port_without_the_role_parameter_is_called_as_before() -> None:
    ports_ = FakePorts(lambda m, msgs: "a plan")
    p = prog({"b": "ask", "prompt": "{{question}}", "out": "a", "role": "planner"})
    result = asyncio.run(BlockEngine(ports_, seed=1).run(p, {"question": "why?"}))
    assert result.status == "ok"


def test_the_helping_sections_go_first_in_their_order_and_the_task_stays() -> None:
    # live 2026-12-11 (2.34): at 16k the middle of the planner's prompt was cut blindly, the
    # places of the named files with it, while the wiki stayed
    from topcoat_hub.blocks import prompt_budget as pb

    task = "Fix the thing.\n\n"
    places = "## Die Stellen der genannten Dateien\n" + "place line\n" * 300
    cards = "## Was diese Dateien aus anderen Hub-Modulen benutzen (live)\n" + "card\n" * 300
    wiki = "## Aus dem Wiki (beschreibt)\n" + "wiki line\n" * 600
    text = task + places + "\n" + cards + "\n" + wiki
    msgs = [{"role": "system", "content": "rules"}, {"role": "user", "content": text}]
    room = len(text) - len(wiki) + 100  # the wiki has to go, nothing else
    out, left_out = pb.fit(msgs, room)
    got = out[1]["content"]
    assert got.startswith(task + places) and cards in got
    assert "## Aus dem Wiki (beschreibt)\n[left out to fit the model's context]" in got
    assert "wiki line" not in got and left_out == len(text) - len(got)
    # a little too long: the wiki is shortened, not dropped
    out, _ = pb.fit(msgs, len(text) - 500)
    got = out[1]["content"]
    assert "wiki line" in got and "the rest of this part left out" in got and cards in got
    # still too long without wiki and cards: only then the blind cut (system never cut)
    out, _ = pb.fit(msgs, 3000)
    assert out[0]["content"] == "rules" and len(out[1]["content"]) < len(task + places)
