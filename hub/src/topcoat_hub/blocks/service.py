"""The hub side of block programs: the ports on the gateway and the agent, and the runs.

A run has the rights of the person who started it (D20): the agent block is a task of that person
with the tools the application's ceiling and the person's grants allow (D116), and nothing a block
does adds to that. Runs are kept in memory while they go and for a while afterwards."""

import asyncio
import json
import logging
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import (
    block_steps,
    model_facts,
    model_profiles,
    node_chain,
    report_pool,
    report_service,
    report_splice,
    research_profile,
    screen_reads,
    tool_groups,
)
from topcoat_hub.agent_service import ORIGIN_BLOCK, AgentService
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.auth import CurrentUser
from topcoat_hub.bench.service import latest_ratings
from topcoat_hub.blocks import bindings, builtin, prompt_budget
from topcoat_hub.blocks import pick as picks
from topcoat_hub.blocks.engine import (
    AgentOutcome,
    BlockEngine,
    BlockFailure,
    EmptyAnswer,
    Progress,
    RunResult,
    ToolOutcome,
)
from topcoat_hub.build_info import BUILD
from topcoat_hub.chat import hub_language
from topcoat_hub.chat_tools import ToolCheck
from topcoat_hub.config import Settings
from topcoat_hub.gateway import (
    BLOCKED_STATES,
    CUT,
    ROOM_CODES,
    Gateway,
    GatewayError,
    Placement,
)
from topcoat_hub.job_log import job_context, set_job_context
from topcoat_hub.report_doc import ReportInput, build_document
from topcoat_hub.report_store import ReportError, ReportStore, utcnow
from topcoat_hub.tools import Caller, ToolError

log = logging.getLogger(__name__)


KEEP_FINISHED_SECONDS = 1800.0
# an agent block whose start is refused because the person's agent runs are full waits and tries
# again (agent_service: "too many tasks are running"); the limit only ends a wait that never ends
BUSY = "too_many_tasks"  # ToolCheck.result.reason of that refusal
AGENT_WAIT_SECONDS = 15.0
# the default of block_agent_wait_seconds (A2-03: it was 3 h, and a probe hung that long unseen)
AGENT_WAIT_LIMIT_SECONDS = 900.0
TOOL_WAIT_SECONDS = 5.0  # a tool block whose capability is not offered (yet) looks again
# the events of a task that show what the agent does now: its start, its plan and calls (tool_step
# carries the node), and the heartbeat while it waits
AGENT_PROGRESS = frozenset({"tools_start", "tool_step", "tools_wait"})
MAX_ACTIVE_PER_USER = 3
# models whose server refused ``response_format`` json_schema (400/422): asked without it until
# the hub restarts, the tolerant JSON reader is the net (as agent_service does for json_object)
_NO_SCHEMA: set[str] = set()
# the row of the table a program's step without a pick follows when its run names no application
WORK_ROW = "project"
# block roles that only choose from a text (search terms, the places to read): the fastest reader
# takes them, from the row READ_ROW (its nodes; their house models), see BlockService._house_target
LIGHT_ROLES = frozenset({"extract"})
READ_ROW = "check"
# families whose schema answers break with thinking on: a schema step runs there with thinking
# off. Bench 2026-11-25 (scripts/dev/schema_bench.py, a plan_v2-like schema): Qwen3-Coder on
# node-tower and gpt-oss-20b on the laptop answered in form with thinking on and off, 8 of 8; none
SCHEMA_WITHOUT_THINKING: frozenset[str] = frozenset()


class BlockError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def failure_text(requested: str, exc: GatewayError) -> str:
    """Why a block step failed, naming the model (and node, when pinned) and the gateway's code,
    so the task's status line says it (#263)."""
    text = f"{requested}: {exc.message}"
    return text if exc.code in text else f"{text} ({exc.code})"


def findings_text(findings: Any) -> str:
    """The findings of an agent run as lines: tag, claim and the sources that back it."""
    lines = []
    for f in findings if isinstance(findings, list) else []:
        if not isinstance(f, dict) or not str(f.get("claim") or "").strip():
            continue
        refs = ", ".join(str(r) for r in f.get("evidence") or [])
        lines.append(f"- [{f.get('tag', '')}] {f['claim']}" + (f" ({refs})" if refs else ""))
    return "\n".join(lines)


def _tell_into(ports: "HubBlockPorts", engine: BlockEngine) -> None:
    """A step's wait for a busy node, or its move to another, shows on the block that waits (an
    ``activity`` event of the run, the programs page's live view)."""
    ports.on_event = lambda what, data: engine._event(
        "activity", {"path": engine._at, "what": what, "data": data}
    )


# programs another part of the hub starts for a moment inside its own work: they are part of it
HELPERS = frozenset({"find_passages"})


async def _own_work(run: "LiveBlockRun", work: Coroutine[Any, Any, None]) -> None:
    """Drive a run under its own name. It keeps the context it was started in, but its requests
    are its own work, not that of the chat that started it ("Running now", D153)."""
    if run.function not in HELPERS:
        set_job_context(program_id=run.run_id)
    await work


class HubBlockPorts:
    """Models through the gateway (the pool only), the agent for one person, the Ablage."""

    def __init__(
        self,
        gateway: Gateway,
        agents: AgentService,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        user: CurrentUser,
        person_text: str | None = None,
    ) -> None:
        self.gateway, self.agents, self.sessionmaker = gateway, agents, sessionmaker
        self.settings, self.user = settings, user
        # what the person wrote for this run (their question in the chat): the URLs in it may be
        # fetched by the agent blocks without a search hit, never those of earlier blocks' output
        self.person_text = person_text
        self.report_id: uuid.UUID | None = None  # the report the agent block's task filed
        self.asked = False  # a person asked for the result itself: the report is theirs
        # a block of this run has read the person's screen (a desktop.* call answered, also inside
        # an agent block's task): nothing of the run goes to the internet any more (D131)
        self.screen_read = False
        # the task the run works for (a project task's program, project_runs): it gets the mark at
        # the read itself (#462 review)
        self.task_id: uuid.UUID | None = None
        self.task_marked = False
        # the run's hold on the large models of its code roles (Gateway.hold), released at its end
        self.hold_id = uuid.uuid4()
        # the run and its program, for the record of its model calls (block_steps.py)
        self.run_id, self.program = uuid.uuid4(), ""
        # where a step's waits and moves are told (the run's live view, BlockRuns.start)
        self.on_event: Callable[[str, dict[str, Any]], None] | None = None

    def name_run(self, program: str) -> uuid.UUID:
        """The run's program, and the run's id (the record of its model calls carries both)."""
        self.program = program
        return self.run_id

    def _tell(self, what: str, data: dict[str, Any]) -> None:
        if self.on_event is not None:
            self.on_event(what, data)

    async def _keep_mark(self) -> None:
        """The run read the screen (or a stored result with screen text): the task it works for
        keeps the mark from the read on, not only when the run ends (#462 review)."""
        if self.screen_read and self.task_id is not None and not self.task_marked:
            async with self.sessionmaker() as db:
                await screen_reads.mark_task(db, self.user.uuid, self.task_id)
                await db.commit()
            self.task_marked = True

    async def candidates(self) -> list[picks.Candidate]:
        out: list[picks.Candidate] = []
        manual = self.gateway.policy.model_kinds
        proven = self.gateway.proven_kinds
        rated: dict[tuple[str, str], dict[str, float]] = {}
        for row in await latest_ratings(self.sessionmaker):
            if row["current"] and not row["variant"]:  # an older suite version or a tried
                # setting does not rank
                rated.setdefault((row["model"], row["node"]), {})[row["suite"]] = row["score"]
        policy = self.gateway.policy
        for view in await self.gateway.node_views():  # the pool only
            if not view.connected:
                continue
            for name, loaded in view.models.items():
                # with house models a node offers its house model and nothing else (a model the
                # node merely holds is not what the admin chose for it)
                if policy.house and policy.house.get(view.name) != name:
                    continue
                out.append(
                    picks.Candidate(
                        name,
                        view.name,
                        model_facts.kinds_of(name, manual, proven, view.gguf.get(name)),
                        view.sizes_mb.get(name),
                        view.speeds.get(name),
                        loaded,
                        rated.get((name, view.name), {}),
                    )
                )
        if policy.house:
            # a worker keeps its small model for background work, as in the resolver: a pick
            # takes it only when it asks for a worker or the pool has nothing else (pick.py)
            out = [replace(c, worker=True) if c.node in policy.workers else c for c in out]
        return out

    async def place(self, picked: picks.Picked) -> picks.Picked:
        """The node an ``exclusive`` pick runs on (#571, :func:`picks.place_exclusive`): a node
        that already holds the model, then an empty one, before the pick's own node unloads its
        other models. What is loaded comes from every model of a node, not only its pool."""
        if not picked.exclusive or picked.pinned or not picked.node:
            return picked
        try:
            candidates = await self.candidates()
            chain = [(c.node, c.model) for c in candidates if c.model == picked.model]
            loaded = {
                v.name: {m for m, on in v.models.items() if on}
                for v in await self.gateway.node_views(all_models=True)
                if v.connected
            }
            free = await node_chain.free_places(self.gateway, chain)
        except (GatewayError, SQLAlchemyError) as exc:  # no better place known: as before
            log.warning("block step: no placement for %s (%s)", picked.requested, exc)
            return picked
        return picks.place_exclusive(picked, candidates, loaded, free)

    async def _house_target(self, without: str = "", role: str = "") -> tuple[str, str] | None:
        """``(model@node, model)`` for a step no pick decides, from the house models of the nodes
        that are no worker, the first with a free place first; ``None`` without house models (the
        bare model name then goes to the gateway as before). Issue 2.24 (live 2026-11-23): only the
        name went to the gateway, which sent it to any node holding that model, the laptop worker
        too, and a foreground step waited for a CPU.

        Lanes by the block's ``role`` (2026-12-15): a light role (:data:`LIGHT_ROLES`: choosing
        search terms and places) goes to the row :data:`READ_ROW`, whose first node is the fastest
        reader (Qwen3.5-9B on node-amd reads ~3700 tokens/s, Qwen4 on node-nvidia ~480). Every other
        role reads and writes code: it takes only the models the work row lists, and waits for
        one of them rather than going to a small model with a free place (live 2026-12-15: issue
        2.58 was planned and written by the 9B model because node-nvidia was busy with 2.56)."""
        light = role in LIGHT_ROLES
        if light:
            key = READ_ROW
            entries = self.gateway.resolver.house_entries(READ_ROW, None)
        else:
            # a program's step is work, not the chat's answer: it follows the row of its
            # application when the run knows one, else the row "project" (live 2026-12-15: with
            # no application it took the chat's row, and when the chat moved to node-amd every dev
            # step went there too)
            key = job_context().application or WORK_ROW
            entries = self.gateway.resolver.house_entries("answer", key)
        chain = [(n, m) for n, m in entries if n != without]
        if not light:
            row = self.gateway.policy.applications.get(key)
            if row is not None and row.models:
                chain = [(n, m) for n, m in chain if row.names(m)] or chain
        if not chain:
            return None
        found = await node_chain.pick(self.gateway, chain)
        if found is None:
            if light:
                return None
            # no node of the work row can take it right now (asleep, busy): pin its first entry,
            # whose route wakes or waits for it (live 2026-12-16: node-nvidia slept, the pick found
            # nothing, and the step fell back to the default model, the 9B: every plan of 2.56 and
            # 2.58 was written by the small model)
            node, model = chain[0]
            return f"{model}@{node}", model
        return f"{found.model}@{found.node}", found.model

    async def _retry_target(
        self, requested: str, model: str, picked: picks.Picked | None, role: str = ""
    ) -> tuple[str, str] | None:
        """Where a step whose answer broke off is tried once more: the same model on another node
        (a pick keeps its model, so its rules, e.g. "other than the author", still hold); without a
        pick the next house model of the nodes that are no worker. ``None``: nowhere else, the
        request itself once more when it named no node (the gateway may route it elsewhere)."""
        node = requested.partition("@")[2]
        if not node:
            return requested, model
        if picked is None:
            return await self._house_target(without=node, role=role)
        found = await self.candidates()
        side = picks.same_side(picked, found) if isinstance(picked, picks.Picked) else found
        for c in side:
            if c.model == model and c.node != node:
                return f"{c.model}@{c.node}", c.model
        return None

    async def _elsewhere(
        self, requested: str, model: str, picked: picks.Picked | None, role: str, exc: GatewayError
    ) -> tuple[str, str] | None:
        """Where a step goes on after its node failed it: its answer broke off (``cut``: a game
        started and the node unloaded the model), or a pinned request found no room there. First
        another place (:meth:`_retry_target`), else the same place once its owner is done with it
        (:meth:`_park`). ``None``: the step fails as before."""
        node = requested.partition("@")[2]
        cut = exc.reason == CUT
        if not cut and not (node and exc.status == 503 and exc.code in ROOM_CODES):
            return None
        again = await self._retry_target(requested, model, picked, role)
        if again is not None and again[0] != requested:
            if node:
                self._tell("node_moved", {"node": node})
            return again
        return await self._park(requested, model)

    async def _park(self, requested: str, model: str) -> tuple[str, str] | None:
        """The step waits for its node while the owner uses it (a game, a yield, a pause:
        ``BLOCKED_STATES``) instead of failing the run: the GPU was freed at once, the work goes on
        when the node is free again, up to ``block_park_seconds``. The live view says so. A node
        that is available again (an answer broke off on a stall) is asked once more at once."""
        node = requested.partition("@")[2]
        state_of = getattr(self.gateway, "node_state", None)  # a stand-in gateway may have none
        if not node or "," in node or state_of is None:
            return None
        bound = float(getattr(self.settings, "block_park_seconds", 0) or 0)
        poll = float(getattr(self.settings, "block_park_poll_seconds", 0) or 30.0)
        clock = asyncio.get_running_loop()
        until = clock.time() + bound
        told = False
        while True:  # bounded: block_park_seconds, and a node that leaves BLOCKED_STATES
            state = await state_of(node)
            if state == "available":
                return requested, model
            left = until - clock.time()
            if state not in BLOCKED_STATES or left <= 0:
                return None
            if not told:
                log.info("block step: %s is %s, the step waits for it", node, state)
                self._tell("node_wait", {"node": node, "state": state})
                told = True
            await asyncio.sleep(min(poll, left))

    async def _call(
        self,
        requested: str,
        model: str,
        payload: dict[str, Any],
        min_context: int = 0,
        placement: Placement | None = None,
    ) -> dict[str, Any]:
        """One request of a block step. No room for the model right now (``ROOM_CODES``) is a
        bounded wait on the gateway's ``retry_after`` (``block_room_wait_seconds``), not a failed
        run (#263); a pinned request waits in the gateway instead."""
        # a pinned request (model@node) has waited in the gateway already (Gateway.forward)
        bound = (
            0.0
            if "@" in requested
            else float(getattr(self.settings, "block_room_wait_seconds", 0) or 0)
        )
        until = asyncio.get_running_loop().time() + bound
        while True:
            try:
                return await self._call_once(requested, model, payload, min_context, placement)
            except GatewayError as exc:
                left = until - asyncio.get_running_loop().time()
                if exc.code not in ROOM_CODES or exc.status != 503 or left <= 0:
                    raise
                pause = min(float(exc.retry_after or 30), left)
                log.info(
                    "block step: no room for %s (%s: %s), waiting %.0f s", requested, exc.code,
                    exc.message, pause,
                )  # fmt: skip
                await asyncio.sleep(pause)

    async def _recorded(
        self,
        role: str,
        requested: str,
        model: str,
        payload: dict[str, Any],
        min_context: int,
        placement: Placement | None,
    ) -> dict[str, Any]:
        """:meth:`_call`, kept with what was asked and what came back."""
        start = asyncio.get_running_loop().time()
        data: dict[str, Any] | None = None
        error: str | None = "cancelled"
        try:
            data = await self._call(requested, model, payload, min_context, placement)
            error = None
            return data
        except GatewayError as exc:
            error = f"{exc.code}: {exc.message}"
            raise
        except Exception as exc:  # a bug, not a stop
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            await block_steps.record(
                self.sessionmaker,
                user_id=getattr(self.user, "uuid", None),  # type: ignore[arg-type]
                run_id=self.run_id,
                task_id=self.task_id,
                program=self.program,
                role=role,
                model=requested,
                messages=payload["messages"],
                data=data,
                error=error,
                duration_ms=int((asyncio.get_running_loop().time() - start) * 1000),
            )

    async def _call_once(
        self,
        requested: str,
        model: str,
        payload: dict[str, Any],
        min_context: int = 0,
        placement: Placement | None = None,
    ) -> dict[str, Any]:
        """One request. A server that refuses the enforced form (400/422 while
        ``response_format`` is set) is asked again without it, and the model is remembered."""
        extra: dict[str, Any] = {"min_context": min_context} if min_context else {}
        if placement is not None:
            extra["placement"] = placement
        try:
            return await self.gateway.call_streamed(
                requested, "/v1/chat/completions", payload, label="block", **extra
            )
        except GatewayError as exc:
            if "response_format" not in payload or exc.status not in (400, 422) or exc.reason:
                raise
            _NO_SCHEMA.add(model)
            payload.pop("response_format")
            log.warning("block step: %s refused json_schema (%s), asked without it", model, exc)
            return await self.gateway.call_streamed(
                requested, "/v1/chat/completions", payload, label="block", **extra
            )

    async def _fit(
        self,
        requested: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        min_context: int,
        memory_error: bool = False,
    ) -> tuple[list[dict[str, str]], Placement | None]:
        """The step's messages cut to the context of the node that will serve it (#604): the
        gateway reserves that node (and loads the model there), so its context length is known
        before the prompt goes out. A prompt that fits every node needs no reservation; a
        reservation that fails leaves the prompt as it is and the call routes as before.
        ``memory_error``: raise when no node has the memory for ``min_context``."""
        if not prompt_budget.may_overflow(messages, max_tokens):
            return messages, None
        try:
            placement = await self.gateway.reserve(requested, min_context)
        except GatewayError as exc:
            if memory_error and exc.reason == "insufficient_memory":
                raise
            log.info("block step: no reservation for %s (%s)", requested, exc.message)
            return messages, None
        context = placement.context_length
        # the model is loaded with less than the floor: reload it with the floor now, so the
        # prompt is cut to what the node really has. The gateway may refuse (the node answers
        # somebody, a reload failed a moment ago): then the request runs with the smaller context
        # and the prompt must fit that one, not the floor.
        if (
            context
            and min_context
            and context < min_context
            and await self.gateway.upsize(placement.cand, placement.model, min_context)
        ):
            try:
                placement = await self.gateway.reserve(requested, min_context)
                context = placement.context_length
            except GatewayError as exc:  # keep the first node and its (smaller) context
                log.info("block step: no reservation for %s (%s)", requested, exc.message)
        if not context:
            return messages, placement
        chars = prompt_budget.budget_chars(context, max_tokens)
        fitted, left_out = prompt_budget.fit(messages, chars)
        if left_out:
            log.warning(
                "block step: %d characters of the prompt left out to fit %s tokens on %s",
                left_out, context, placement.cand.name,
            )  # fmt: skip
        return fitted, placement

    def _think_budget(self, model: str) -> int:
        """The reasoning tokens of a planner step that thinks; 0 for a model that cannot."""
        if model_profiles.family_of(model) == "qwen-coder":
            return 0
        return max(int(getattr(self.settings, "block_planner_think_tokens", 0) or 0), 0)

    async def _prepare(
        self,
        payload: dict[str, Any],
        requested: str,
        messages: list[dict[str, str]],
        budget: int,
        floor: int,
    ) -> tuple[Placement | None, int]:
        """Fit ``messages`` into ``payload`` for the node that will serve it; returns that node
        and the context asked of it. ``budget``: reasoning tokens on top of the answer's
        ``max_tokens`` and of ``floor``. A node that could not be given that much context does
        the step without thinking, as if ``budget`` were 0: its prompt would be cut to pay for
        the reasoning, or the model would not load at all."""
        answer = payload["max_tokens"]
        if budget:
            wanted = floor + budget if floor else 0
            try:
                fitted, placement = await self._fit(
                    requested, messages, answer + budget, wanted, memory_error=True
                )
                context = placement.context_length if placement is not None else None
                chars = prompt_budget.message_chars(messages)
                room = prompt_budget.tokens(chars) + answer + budget + prompt_budget.MARGIN_TOKENS
                if not context or context >= (min(room, wanted) if floor else room):
                    payload["messages"] = fitted
                    payload["max_tokens"] = answer + budget
                    payload["chat_template_kwargs"] = {"enable_thinking": True}
                    payload["reasoning_effort"] = "low"
                    payload["reasoning_budget_tokens"] = budget
                    return placement, wanted
                why = f"{context} tokens of context"
            except GatewayError as exc:
                why = exc.message
            log.info("block step: %s does not think (%s)", requested, why)
        payload["messages"], placement = await self._fit(requested, messages, answer, floor)
        if "reasoning_budget_tokens" in payload or budget:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
            payload.pop("reasoning_effort", None)
            payload.pop("reasoning_budget_tokens", None)
        return placement, floor

    async def ask(
        self,
        messages: list[dict[str, str]],
        picked: picks.Picked | None,
        max_tokens: int,
        temperature: float,
        think: bool | None = None,
        schema: dict[str, Any] | None = None,
        role: str = "",
    ) -> tuple[str, str]:
        """``role``: the block's role; a ``planner`` asks for ``block_planner_min_context``."""
        if picked is not None:
            requested, model = picked.requested, picked.model
        elif (target := await self._house_target(role=role)) is not None:
            requested, model = target
        else:
            model = await self.gateway.resolver.default_model()
            requested = model
        payload: dict[str, Any] = {
            "stream": False,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if schema is not None and model_profiles.family_of(model) in SCHEMA_WITHOUT_THINKING:
            think = False
        budget = self._think_budget(model) if think and role == "planner" else 0
        if role == "planner" and think:
            think = budget > 0
        if think is not None:  # the program's own word on reasoning (a check that must answer JSON)
            payload["chat_template_kwargs"] = {"enable_thinking": think}
        if schema is not None and model not in _NO_SCHEMA:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": schema},
            }
        if picked is not None and picked.exclusive and picked.node:
            await self.gateway.unload_others(picked.node, picked.model)
        floor = int(getattr(self.settings, "block_planner_min_context", 0) or 0)
        floor = floor if role == "planner" else 0
        placement, min_context = await self._prepare(payload, requested, messages, budget, floor)
        try:
            data = await self._recorded(role, requested, model, payload, min_context, placement)
        except GatewayError as exc:
            # the answer broke off on the node (live 2026-11-22: gpt-oss was unloaded on node-desk
            # and two documentation runs lost 45 and 55 finished paragraphs; issue 2.18), or its
            # owner started a game: once more on another place or, with none, on the same once it
            # is free again (2026-12-16); then the run ends as before
            again = await self._elsewhere(requested, model, picked, role, exc)
            if again is None:
                why = exc.message if exc.reason == CUT else failure_text(requested, exc)
                raise BlockFailure(why) from exc
            log.warning("block step: %s broke off (%s), once more on %s", requested, exc, again[0])
            requested, model = again
            # the prompt was cut for the node that broke off: cut it again for the other one
            payload["max_tokens"] = max_tokens
            budget = self._think_budget(model) if budget else 0
            placement, min_context = await self._prepare(
                payload, requested, messages, budget, floor
            )
            try:
                data = await self._recorded(role, requested, model, payload, min_context, placement)
            except GatewayError as exc2:
                raise BlockFailure(
                    f"{exc.message}; once more on {requested}: {exc2.message}"
                ) from exc2
        if role not in LIGHT_ROLES:
            node = requested.partition("@")[2] or (placement.cand.name if placement else "")
            hold = getattr(self.gateway, "hold", None)  # a stand-in gateway may have none
            if node and hold is not None:
                hold(self.hold_id, node, model)
        choices = data.get("choices")
        message = choices[0].get("message") if isinstance(choices, list) and choices else None
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str) or not text.strip():
            finish = (
                choices[0].get("finish_reason") if isinstance(choices, list) and choices else None
            )
            used = (data.get("usage") or {}).get("completion_tokens")
            thought = message.get("reasoning_content") if isinstance(message, dict) else None
            raise EmptyAnswer(
                f"{model} answered with nothing (finish: {finish}, tokens: {used}, "
                f"max_tokens: {payload['max_tokens']})",
                thought if isinstance(thought, str) else "",
            )
        return text, model

    async def agent(
        self,
        prompt: str,
        application: str,
        depth: str,
        picked: picks.Picked | None,
        hooks: dict[str, Any] | None = None,
        progress: Progress | None = None,
        report: bool = True,
    ) -> AgentOutcome:
        if application == research_profile.APPLICATION:
            # a part of the program's research files no report of its own (#354)
            head = research_profile.depth_line(depth)
            if not report:
                head += f"\n{research_profile.NO_REPORT_LINE}"
            prompt = f"{head}\n{prompt}"
        waited = 0.0
        wait_limit = float(
            getattr(self.settings, "block_agent_wait_seconds", AGENT_WAIT_LIMIT_SECONDS)
        )
        while True:
            check = ToolCheck(
                self.agents,
                self.sessionmaker,
                self.user,
                prompt,
                picked.requested if picked else None,
                limits=None,  # type: ignore[arg-type]  # the application's own frame decides
                origin=ORIGIN_BLOCK,
                application=application,
                hooks=hooks,
                person_text=self.person_text,
                screen_read=self.screen_read,
            )
            # the task's own progress (its tool calls with the node they run on, its waits) goes to
            # the live view of the block; the transcript itself is the task's (not copied here)
            try:
                async for event, data in check.events():
                    if progress is not None and event in AGENT_PROGRESS:
                        progress({"what": event, "data": data})
            except asyncio.CancelledError:
                await check.cancel()  # the agent task runs on its own: it stops with the program
                raise
            full = check.result.task is None and check.result.reason == BUSY
            if full and waited >= wait_limit:
                # a visible end instead of a silent hour: the run says why it has no answer
                return AgentOutcome(
                    False,
                    error=f"no_place: the person's agent runs stayed full for {int(waited)} s",
                )
            if not full:
                break
            # the person's agent runs are all taken: wait for a free one instead of giving up
            # (a page of a documentation came out empty when its readings were refused)
            if progress is not None:
                progress(
                    {"what": "tools_wait", "data": {"reason": "agent runs full", "waited": waited}}
                )
            await asyncio.sleep(AGENT_WAIT_SECONDS)
            waited += AGENT_WAIT_SECONDS
        task = check.result.task
        if task is not None and not self.screen_read:
            async with self.sessionmaker() as db:
                self.screen_read = await screen_reads.read_in_run(db, self.user.uuid, task.id)
            await self._keep_mark()
        if task is None or task.status != "done":
            err = check.result.error or (task.error if task else None) or "the task did not finish"
            return AgentOutcome(False, error=err, task_id=str(task.id) if task else "")
        text = task.summary or ""
        table = (task.diagnosis or {}).get("table")
        if "{" not in text and isinstance(table, list) and table and isinstance(table[0], dict):
            # asked for one result object, a model may finish with it as a table row instead
            text = json.dumps(table[0], ensure_ascii=False)
        found = findings_text((task.diagnosis or {}).get("findings"))
        if found:  # what the run found, each with the sources (E1 ...) it kept for it
            text = f"{text}\n\nFindings:\n{found}"
        # a research of the program becomes its report here, filed by the program (#610): the
        # agent task of a block files none itself (agent_loop._finish), so one research gives one
        # report, without waiting for a task that files it a moment later. Every depth but a quick
        # look files one (``research_profile.files_report``, read by ``file_for_task``), as the
        # task did before
        if application == research_profile.APPLICATION and report:
            loop = getattr(self.agents, "loop", None)
            titler = loop.report_titler(self.user.uuid, task.id) if loop is not None else None
            await report_service.try_file_for_task(
                self.sessionmaker,
                self.user.uuid,
                task.id,
                titler,
                getattr(self.settings, "search_mark_engines", ""),
            )
        async with self.sessionmaker() as db:
            store = ReportStore(db, self.user.uuid)
            filed = await store.by_task(task.id)
            if filed is not None:
                if self.asked and not filed.asked:
                    filed.asked = True
                    await db.commit()
                self.report_id = filed.id
                text = (await store.version(filed.id, filed.current_version)).body or text
        return AgentOutcome(True, text, model=picked.model if picked else "", task_id=str(task.id))

    async def tool(
        self, capability: str, tool_input: dict[str, Any], node: str | None, application: str
    ) -> ToolOutcome:
        """One capability, offered and called exactly as for an agent task of ``application``:
        the person's grants (D20), the application's tool ceiling (app_scope) and the node's
        whitelist and schema (tools.invoke). Only what the agent could read, nothing more."""
        caller = replace(Caller.of(self.user, "agent"), application=application)
        scope = await self.agents._within_application(self.user, application, None)
        waited = 0.0
        while True:
            usable = tool_groups.apply_scope(await self.agents.tools.available(caller), scope)
            offers = [
                t
                for t in usable
                if t.get("capability") == capability and (node is None or t.get("node") == node)
            ]
            limit = float(getattr(self.settings, "agent_tools_wait_seconds", 60.0)) * 2
            if offers or waited >= limit:
                break
            # right after a hub restart the nodes connect again: wait for them before giving up
            # (a documentation batch lost 19 pages in seconds to "repo.list is not offered")
            await asyncio.sleep(TOOL_WAIT_SECONDS)
            waited += TOOL_WAIT_SECONDS
        if not offers:
            where = f" on {node}" if node else ""
            raise BlockFailure(
                f"{capability}{where} is not offered here (the person's grants, a connected node "
                f"and the tool ceiling of {application} decide)"
            )
        if node is None and len({t.get("node") for t in offers}) > 1:
            names = ", ".join(sorted(str(t.get("node")) for t in offers))
            raise BlockFailure(f"{capability} is offered on {names}: the block must name the node")
        entry = offers[0]
        if self.screen_read and screen_reads.leaves_network(capability):
            raise BlockFailure(f"{capability}: {screen_reads.REFUSAL}")
        try:
            res = await self.agents.tools.invoke(
                caller,
                uuid.UUID(str(entry["node_id"])),
                capability,
                tool_input,
                # a workshop run with a network is refused after a screen read (D131); a change
                # of the scratch copy marks it (#477)
                offline=self.screen_read
                and (
                    screen_reads.may_leave_network(capability)
                    or screen_reads.marks_worktree(capability)
                ),
            )
        except ToolError as exc:
            raise BlockFailure(f"{capability}: {exc.message}") from exc
        if not res.get("ok", True):
            err = res.get("error") or {}
            message = err.get("message") if isinstance(err, dict) else str(err)
            raise BlockFailure(f"{capability}: {message or 'the call failed'}")
        if screen_reads.reads_screen(capability):
            self.screen_read = True
        output = res.get("output", res)
        if not self.screen_read and screen_reads.reads_stored(capability):
            # a stored result with screen text (a marked project or report, #461) is in the run
            async with self.sessionmaker() as db:
                self.screen_read = await screen_reads.result_marked(
                    db, self.user.uuid, capability, tool_input, output
                )
        await self._keep_mark()
        text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
        call = {"capability": capability, "node": entry.get("node"), "input": tool_input}
        return ToolOutcome(text, str(entry.get("node") or ""), call)

    async def pool_sources(
        self, texts: list[str], tasks: list[list[str]]
    ) -> tuple[str, report_pool.Pool]:
        """The evidence of the part tasks as one source list (D136). Only the person's own tasks
        are read (AgentStore is scoped by user_id): a task id of anyone else is skipped."""
        parts: list[report_pool.Part] = []
        async with self.sessionmaker() as db:
            agents = AgentStore(db, self.user.uuid)
            for i, text in enumerate(texts):
                loaded: list[report_pool.PartTask] = []
                for raw in tasks[i] if i < len(tasks) else []:
                    try:
                        task_id = uuid.UUID(str(raw))
                    except ValueError:
                        continue
                    task = await agents.get(task_id)
                    if task is None:
                        continue
                    evidence = list(await agents.evidence(task_id))
                    diagnosis: dict[str, Any] = task.diagnosis or {}
                    failed = [c for c in diagnosis.get("failed_calls") or [] if isinstance(c, dict)]
                    loaded.append(
                        report_pool.PartTask(
                            task_id=str(task_id),
                            evidence=evidence,
                            findings=[
                                f for f in diagnosis.get("findings") or [] if isinstance(f, dict)
                            ],
                            failed=failed,
                            calls=report_service.call_log(evidence, failed),
                            # the task is the person's (checked above): its model records too
                            models=await report_service._models(db, task_id),
                            started_at=task.started_at,
                            finished_at=task.finished_at,
                            steps=task.step_count,
                            tool_calls=task.tool_calls,
                            stop_reason=task.stop_reason,
                        )
                    )
                parts.append(report_pool.Part(text, loaded))
        pooled = report_pool.pool_parts(parts)
        language = hub_language("", "\n".join(texts)[:2000])
        return report_pool.pooled_text(pooled, language), pooled

    async def free_places(self) -> int:
        """How many parts of a research may start now (``max_parallel: places``, #354 step 5): the
        free places of the Research row's nodes, at most the person's free agent runs. The engine
        keeps it from 1 to 8."""
        places = await self.gateway.resolver.free_places("agent", research_profile.APPLICATION)
        async with self.sessionmaker() as db:
            active = await self.agents.active(AgentStore(db, self.user.uuid), self.user.uuid)
        runs = int(getattr(self.settings, "agent_max_active_per_user", 3)) - active
        log.info("blocks: free places for parts %s, free agent runs %s", places, runs)
        return min(sum(places.values()), runs)

    async def pool_part_texts(self, pooled: report_pool.Pool) -> list[str]:
        """Each part of a pool that found something, as its own chapter writer reads it (#354)."""
        language = hub_language("", "\n".join(pooled.texts)[:2000])
        return report_pool.part_texts(pooled, language)

    async def _file_pooled(
        self, store: ReportStore, title: str, body: str, pooled: report_pool.Pool, author: str
    ) -> uuid.UUID:
        """The report of a run built from the pooled evidence of its parts (D136): sources, claims
        and the backed share come from all part tasks; the text is the program's draft."""
        question = title or "Report"
        language = hub_language("", question)
        data = ReportInput(
            title=report_service.report_title(body, question),
            question=question,
            language=language,
            depth="thorough",
            summary="",
            sections=report_pool.sections_of(
                report_pool.expand_ranges(body), report_service.title_of(question, question)
            ),
            claims=[{"claim": c["claim"], "evidence": c["evidence"]} for c in pooled.claims],
            evidence=pooled.rows,
            open_points=[str(c["claim"]) for c in pooled.claims if c.get("tag") == "assumption"],
            failed=pooled.failed,
            created_at=utcnow(),
            started_at=pooled.started_at,
            finished_at=utcnow(),
            author_model=author.split(",")[0].partition("@")[0] or None,
            steps=pooled.steps,
            tool_calls=pooled.tool_calls,
            models=pooled.models,
            calls=pooled.calls,
            build=BUILD,
            extra_limits=pooled.limits(language),
        )
        data.search_gaps, data.gap_engines = await report_service.search_gaps(
            store.db,
            self.user.uuid,
            pooled.task_ids,
            getattr(self.settings, "search_mark_engines", ""),
        )
        if self.report_id is not None:  # an agent block of this run filed one: its next version
            report = await store.get(self.report_id)
            data.title, data.version = report.title, report.current_version + 1
            doc, meta = build_document(data)
            meta = {**meta, **self._filed_meta(), "pool": pooled.meta()}
            await store.add_version(self.report_id, body=doc, meta=meta, kind="revision")
            return self.report_id
        doc, meta = build_document(data)
        meta = {**meta, **self._filed_meta(), "pool": pooled.meta()}
        created = await store.create(
            title=data.title,
            question=question,
            language=language,
            depth="thorough",
            body=doc,
            meta=meta,
            asked=self.asked,
        )
        return created.id

    def _filed_meta(self) -> dict[str, Any]:
        """What a version this run files says about its origin; the report names no task of the run,
        so the version keeps the screen-read mark itself (D131)."""
        mark = {screen_reads.SCOPE_KEY: True} if self.screen_read else {}
        return {"by": "block program", **mark}

    async def file_report(
        self,
        title: str,
        body: str,
        sources: report_pool.Pool | None = None,
        author: str = "",
    ) -> str | None:
        async with self.sessionmaker() as db:
            store = ReportStore(db, self.user.uuid)
            try:
                if sources is not None:
                    report_id = await self._file_pooled(store, title, body, sources, author)
                elif self.report_id is not None:
                    # the model revised the whole document: only its own parts are taken, the
                    # code's parts (title page, facts, sources, origin) stay (report_splice.py)
                    report = await store.get(self.report_id)
                    current = await store.version(report.id, report.current_version)
                    spliced = report_splice.splice(
                        current.body or "", body, report.language, report.current_version + 1
                    )
                    if spliced is None:
                        raise ReportError("the revision has no foreword and no chapter")
                    body = spliced
                    await store.add_version(
                        self.report_id, body=body, meta=self._filed_meta(), kind="revision"
                    )
                    report_id = self.report_id
                else:
                    created = await store.create(
                        # the block's title is the question: the report names its topic (#828)
                        title=report_service.report_title(body, title) if title else "Report",
                        question=title,
                        language=hub_language("", title),
                        depth="thorough",
                        body=body,
                        meta=self._filed_meta(),
                        asked=self.asked,
                    )
                    report_id = created.id
            except ReportError as exc:  # the text did not change: the report stays as it is
                log.info("blocks: nothing filed: %s", exc)
                return str(self.report_id) if self.report_id else None
            await db.commit()
        return str(report_id)


@dataclass
class LiveBlockRun:
    run_id: uuid.UUID
    user_id: uuid.UUID
    program: dict[str, Any]
    engine: BlockEngine
    task: asyncio.Task[Any] | None = None
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    # what it was started with (the question of a research, for its list in the application)
    inputs: dict[str, Any] = field(default_factory=dict)
    # the function it ran for (D115, X3): the built-in's name, also when a bound copy ran
    function: str = ""
    # taken off the person's list by hand (#622); still found by id until its time is up, so a
    # chat that watches it still writes its report line
    hidden: bool = False
    # ended by :meth:`BlockService.stop`, not by the hub going down (which leaves the same status)
    stopped: bool = False

    @property
    def result(self) -> RunResult:
        return self.engine.result

    @property
    def finished(self) -> bool:
        return self.task is not None and self.task.done()


class BlockService:
    def __init__(
        self,
        gateway: Gateway,
        agents: AgentService,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
    ) -> None:
        self.gateway, self.agents, self.sessionmaker, self.settings = (
            gateway,
            agents,
            sessionmaker,
            settings,
        )
        self._runs: dict[uuid.UUID, LiveBlockRun] = {}

    def free_places(self, user_id: uuid.UUID) -> int:
        """How many more runs the person may start now."""
        active = sum(1 for r in self._runs.values() if r.user_id == user_id and not r.finished)
        return max(0, self.places() - active)

    def places(self) -> int:
        """Runs one person may have at once: the live setting, else :data:`MAX_ACTIVE_PER_USER`."""
        return int(getattr(self.settings, "programs_max_active_per_user", MAX_ACTIVE_PER_USER))

    def programs(self) -> dict[str, dict[str, Any]]:
        return builtin.PROGRAMS

    async def program_for(self, function: str) -> tuple[dict[str, Any], str | None]:
        """The program to run for a function: the saved copy the admin bound to it, else the
        built-in; and why a binding could not be used (none when it could, or when there is
        none). See :mod:`topcoat_hub.blocks.bindings`."""
        from topcoat_hub.chat_store import get_hub_setting

        if function not in bindings.BINDABLE:
            return builtin.PROGRAMS[function], None
        async with self.sessionmaker() as db:
            bound = await get_hub_setting(db, bindings.BINDINGS_KEY)
            saved = await get_hub_setting(db, bindings.CUSTOM_KEY) if bound else None
        program, note = bindings.resolve(function, bound, saved)
        if note:
            log.warning("blocks: %s: %s", function, note)
        return program, note

    async def start_function(
        self,
        user: CurrentUser,
        function: str,
        inputs: dict[str, Any],
        person_text: str | None = None,
        *,
        screen_read: bool = False,
        asked: bool = False,
    ) -> LiveBlockRun:
        """Start the program bound to a function (:meth:`program_for`). ``screen_read`` and
        ``asked``: see :meth:`start`."""
        program, note = await self.program_for(function)
        return self.start(
            user, program, inputs, person_text, function=function, note=note,
            screen_read=screen_read, asked=asked,
        )  # fmt: skip

    def runs_of(self, user_id: uuid.UUID, program: str | None = None) -> list[LiveBlockRun]:
        """This person's runs the hub still holds (running, or finished a little while ago),
        of one program if named; the newest first."""
        mine = [
            r
            for r in self._runs.values()
            if r.user_id == user_id and not r.hidden and (program is None or r.function == program)
        ]
        return list(reversed(mine))

    def owners(self) -> dict[str, uuid.UUID]:
        """Whose the runs are that the hub still holds, by run."""
        return {str(r.run_id): r.user_id for r in self._runs.values()}

    def get(self, user_id: uuid.UUID, run_id: uuid.UUID) -> LiveBlockRun | None:
        run = self._runs.get(run_id)
        return run if run is not None and run.user_id == user_id else None

    def has_room(self, user_id: uuid.UUID) -> bool:
        """May this person start one more run now (``programs_max_active_per_user``)?"""
        active = sum(1 for r in self._runs.values() if r.user_id == user_id and not r.finished)
        return active < self.places()

    def _active(self, user_id: uuid.UUID) -> int:
        return sum(1 for r in self._runs.values() if r.user_id == user_id and not r.finished)

    def start(
        self,
        user: CurrentUser,
        program: dict[str, Any],
        inputs: dict[str, Any],
        person_text: str | None = None,
        *,
        function: str | None = None,
        note: str | None = None,
        screen_read: bool = False,
        asked: bool = False,
    ) -> LiveBlockRun:
        """Start a run. ``person_text``: what the person wrote themselves for it
        (``AgentService.start``); none for a program whose inputs a model or the hub wrote.
        ``function``: what it runs for (default: the program's name); ``note``: why a bound
        program could not be used (:meth:`program_for`), the run's first note. ``screen_read``:
        it starts from screen text (a marked project, #456): nothing goes to the internet (D131).
        ``asked``: a person asked for it, the report is theirs."""
        from topcoat_hub.blocks import program as prog

        try:
            checked = prog.validate(program)  # what runs is always valid
        except prog.ProgramError as exc:
            raise BlockError(422, "invalid_program", str(exc)) from exc
        if self._active(user.uuid) >= self.places():
            raise BlockError(429, "too_many_runs", "too many runs are going; wait or stop one")
        ports = HubBlockPorts(
            self.gateway, self.agents, self.sessionmaker, self.settings, user, person_text
        )
        ports.screen_read, ports.asked = screen_read, asked
        engine = BlockEngine(
            ports,
            seed=uuid.uuid4().int & 0xFFFFFFFF,
            # the hub's bounds of every program run (R3, D84): admin settings, no numbers in code
            loop_ceiling=int(getattr(self.settings, "programs_loop_ceiling", 0) or 0),
            budget_seconds=float(getattr(self.settings, "programs_time_budget_seconds", 0) or 0),
        )
        run = LiveBlockRun(
            ports.name_run(str(checked["name"])),
            user.uuid,
            checked,
            engine,
            inputs=dict(inputs),
            function=function or str(checked["name"]),
        )
        self._runs[run.run_id] = run
        _tell_into(ports, engine)

        async def drive() -> None:
            try:
                await engine.run(checked, inputs, lambda e, d: run.events.append((e, d)))
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # BlockFailure is handled in the engine; this is a bug
                log.exception("blocks: run %s crashed", run.run_id)
                engine.result.status, engine.result.error = "failed", f"{type(exc).__name__}: {exc}"
            finally:
                self._release_hold(ports)
                if note:  # the engine starts a fresh result: the note goes in when it ends
                    engine.result.notes.insert(0, note)
                asyncio.get_running_loop().call_later(
                    KEEP_FINISHED_SECONDS, self._runs.pop, run.run_id, None
                )

        run.task = asyncio.ensure_future(_own_work(run, drive()))
        return run

    def _release_hold(self, ports: HubBlockPorts) -> None:
        """The run ended: the models its code roles held may be unloaded again (Gateway.hold)."""
        release = getattr(self.gateway, "release_hold", None)  # a stand-in gateway may have none
        if release is not None:
            release(ports.hold_id)

    def forget(
        self, user_id: uuid.UUID, run_id: uuid.UUID, function: str | None = None
    ) -> bool | None:
        """Take one of this person's ENDED runs (of ``function``, if named) off their list before
        its time is up (#622). True when it was taken off, False when it still runs (stop it
        first), None when there is none (or it is already off the list). The run itself stays
        until :data:`KEEP_FINISHED_SECONDS`: a chat that started it may still be about to read
        its result (``_research_watch``). Its report stays in the shelf."""
        run = self.get(user_id, run_id)
        if run is None or run.hidden or (function is not None and run.function != function):
            return None
        if not run.finished:
            return False
        run.hidden = True
        return True

    async def stop(self, user_id: uuid.UUID, run_id: uuid.UUID, wait: float = 10.0) -> bool:
        run = self.get(user_id, run_id)
        if run is None or run.finished or run.task is None:
            return False
        run.stopped = True
        run.task.cancel()
        await asyncio.wait({run.task}, timeout=wait)
        return True

    async def shutdown(self, grace: float = 5.0) -> None:
        tasks = [r.task for r in self._runs.values() if r.task is not None and not r.task.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=grace)
