"""Which node and model a piece of work uses: one place (consolidation step 3).

Before, the answer to "which model answers?" was spread over a dozen settings and seven copies of
"the hub's default or the environment's". Now a caller names what the model is for (a *role*) and
the application it works for, and gets a :class:`Choice` with the reason. The order of the sources:

1. what the person picked in the conversation (``model`` or ``model@node``), if anything;
2. the **table of applications** (SCH-04, D85): the row of the application, or for the roles
   check and background the rows of that name, if the row has models or nodes. Its models and
   nodes in order are tried model first: the best model the row allows on any node it allows;
   ``same_as_answer`` is the model that wrote the answer, ``all`` the rest of the nodes;
3. the hub's default model, for work whose row says nothing.

(The older lists, the default model per node and the environment variables that steered this are
turned into rows of the table when the hub starts, ``legacy_policy.convert``.)

``auto`` picks, on the node, the largest model that is still fast enough for the role, by the speeds
the hub has measured (:func:`best_model`): a 30B model that crawls at 12 tokens a second does not
answer a chat when a model almost as good gives 200."""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from topcoat_hub import model_facts, node_chain
from topcoat_hub.gateway import GatewayError, may_wake
from topcoat_hub.job_log import job_context
from topcoat_hub.node_policy import (
    ALL_NODES,
    AUTO,
    FAMILY,
    ROLES,
    SAME_AS_ANSWER,
    AppRow,
    Entry,
)

if TYPE_CHECKING:
    from topcoat_hub.gateway import Gateway

log = logging.getLogger(__name__)

# how long a run waits for its first node to end a short question of the hub: 20 s at most, counted
# from its first wait on (a run asks for its model again before every turn)
SIDE_WORK_PAUSE = 0.25
SIDE_WORK_SECONDS = 20.0

# The slowest a model may be (measured tokens per second) to count as fast enough for a role. The
# answer is what a person waits for; background work and the second look may take their time.
MIN_TPS = {"answer": 30.0, "agent": 15.0, "background": 5.0, "check": 5.0}


# names that mark a model that embeds text and cannot chat
def is_embedding_name(name: str) -> bool:
    return "embedding" in model_facts.detect(name)


@dataclass(frozen=True)
class ModelFacts:
    """What the hub knows about one model on one node."""

    name: str
    size_mb: float | None = None
    tps: float | None = None  # measured tokens per second here
    loaded: bool = False


def best_model(models: list[ModelFacts], role: str) -> ModelFacts | None:
    """The model ``auto`` picks on a node for ``role``.

    The largest of the measured models that is fast enough (size stands for quality: a bigger model
    of the same speed class answers better); with none fast enough, the one that is loaded (it is
    what the node runs), then the fastest measured one; without any measurement the smallest, the
    safest first guess. Embedding models never answer."""
    usable = [m for m in models if not is_embedding_name(m.name)]
    if not usable:
        return None
    floor = MIN_TPS.get(role, MIN_TPS["answer"])
    fast = [m for m in usable if m.tps and m.tps >= floor]
    if fast:
        return max(fast, key=lambda m: (m.size_mb or 0.0, m.loaded, m.tps or 0.0))
    loaded = [m for m in usable if m.loaded]
    if loaded:
        return max(loaded, key=lambda m: (m.size_mb or 0.0, m.name))
    measured = [m for m in usable if m.tps]
    if measured:
        return max(measured, key=lambda m: m.tps or 0.0)
    return min(usable, key=lambda m: (m.size_mb if m.size_mb is not None else float("inf"), m.name))


HOUSE_WHERE = "the house models"
_ROW_WHERE = re.compile(r"^the row (.+) of the table$")


def _why(code: str, where: str, **values: str) -> dict[str, Any]:
    """The code of a reason that names where its list came from: the house models (``_house``)
    or a row of the table (with its key)."""
    if where == HOUSE_WHERE:
        return {"why": f"{code}_house", "why_args": values}
    m = _ROW_WHERE.match(where)
    return {"why": code, "why_args": {**values, "row": m.group(1) if m else where}}


@dataclass(frozen=True)
class Choice:
    """A node and model for one piece of work, and why."""

    model: str
    node: str | None  # None: any node that has the model (the gateway's order decides)
    reason: str
    fallback_from: str | None = None  # the node that would have answered, if another one does
    fallback_state: str | None = None  # why that one was passed over (``busy_gaming`` ...)
    min_context: int = 0
    # every node the row allows for this model, in the row's order: the request may go to any of
    # them and the pool's queue takes the first that is free (a node is chosen late, not here)
    nodes: tuple[str, ...] = ()
    # the reason as a code and values the GUI words in the person's language (G02); ``reason``
    # stays the hub's own sentence (logs, the API's older readers)
    why: str = ""
    why_args: dict[str, str] = field(default_factory=dict)

    @property
    def requested(self) -> str:
        if self.nodes:
            return f"{self.model}@{','.join(self.nodes)}"
        return f"{self.model}@{self.node}" if self.node else self.model


def _hand_on_targets() -> dict[str, str]:
    """The employees the secretary hands work to (Sheets has no row of its own: D149)."""
    from topcoat_hub import secretary  # late: secretary reaches the chat engine

    return secretary.targets()


class ModelResolver:
    def __init__(self, gateway: "Gateway") -> None:
        self.gateway = gateway
        self._waits_until: dict[uuid.UUID, float] = {}  # per run (_first_after_side_work)

    async def default_model(self) -> str:
        """The model for work that no row of the table decides: the best answering model the pools
        offer (there is no global default to set: models are released per node, then chosen per
        application). With no node serving anything, an empty name (the caller's route check then
        names the reason)."""
        from topcoat_hub.gateway import BLOCKED_STATES  # the gateway imports this module

        views = await self.gateway.node_views()  # the pool only
        # a node with a game on it is passed over while another is free (live 2026-11-18: every
        # block program failed at once with "node is busy" while node-amd ran a game)
        free = [
            v.name
            for v in views
            if v.connected and getattr(v, "state", "available") not in BLOCKED_STATES
        ]
        up = free or [v.name for v in views if v.connected]
        if house := self.house_default(up):
            return house
        facts = {
            v.name: [
                ModelFacts(name, v.sizes_mb.get(name), v.speeds.get(name), loaded)
                for name, loaded in v.models.items()
            ]
            for v in views
            if v.connected
        }
        best = best_model([f for fs in facts.values() for f in fs], "answer")
        return best.name if best is not None else ""

    def house_default(self, connected: Iterable[str]) -> str:
        """The house model of the first connected node that is no worker (workers only when no
        other node is up), or an empty name without house models. Work that no row steers (a
        block program, a script) takes it instead of the fastest measured model: a new house model
        has no speed measured yet and would never win ``best_model``."""
        policy = self.gateway.policy
        up = set(connected)
        order = [n for n in policy.house if n not in policy.workers]
        order += [n for n in policy.house if n in policy.workers]
        return next((policy.house[n] for n in order if n in up), "")

    def min_context(self, role: str, application: str | None = None) -> int:
        """The context a role needs at least: an agent run reads tool results and writes a
        diagnosis; a research run reads whole pages. Others take what the node gives."""
        if role != "agent":
            return 0
        if application == "research":
            return self.gateway.settings.research_min_context
        return self.gateway.settings.agent_min_context

    def row_of(self, role: str, application: str | None) -> tuple[str, AppRow] | None:
        """The row of the table that decides for this work, if it says anything: the rows
        ``check`` and ``background`` for those roles, else the row of the application."""
        # work of no application (a script, the API) is the chat's, as a conversation without one
        key = role if role in ("check", "background") else (application or "chat")
        row = self.gateway.policy.applications.get(key)
        if (row is None or not row.decides) and key in _hand_on_targets():
            # an employee without a row of its own (Sheets) works on the employees' row (D149)
            key, row = "project", self.gateway.policy.applications.get("project")
        return (key, row) if row is not None and row.decides else None

    def house_entries(self, role: str, application: str | None) -> list[Entry]:
        """``(node, house model)`` for the work, or empty without house models. Background work goes
        to the workers first, then to the other nodes; everything else only to the nodes that are
        no worker. A row that names nodes keeps its order and leaves out the rest; a worker it
        names comes last, the fallback when its other nodes are busy or away (issue 2.72, Lu
        2026-12-19: the laptop answers the chat when node-amd is gaming)."""
        policy = self.gateway.policy
        house = policy.house
        if not house:
            return []
        workers = [n for n in policy.workers if n in house]
        main = [n for n in house if n not in workers]
        key = role if role in ("check", "background") else (application or "chat")
        named = policy.row_nodes(key)
        if named:
            main = [n for n in named if n in main] + [n for n in named if n in workers]
        nodes = [*workers, *main] if role == "background" else main
        return [(n, house[n]) for n in nodes]

    async def _row_entries(self, key: str, row: AppRow, same_as: str | None) -> list[Entry]:
        """The row as ``(node, model)`` entries, the best model first: for each model, each node.
        No model means ``auto`` on every node, no node all nodes; ``same_as_answer`` is the model
        of the answer (left out where nobody told it). A family stands for its files on each node
        (:meth:`_family_entries`)."""
        nodes = [n for n in row.nodes if n != ALL_NODES]
        if not nodes or ALL_NODES in row.nodes:
            # the nodes the row does not name come in the configured order, then by name
            known = sorted(
                (v.name for v in await self.gateway.node_views()), key=self.gateway._order_key
            )
            nodes += [n for n in known if n not in nodes]
        models: list[str] = []
        for model in row.models or (AUTO,):
            if model == SAME_AS_ANSWER:
                model = same_as or ""
                if model and "@" in model:
                    model = model.partition("@")[0]
            if model and model not in models:
                models.append(model)
        out: list[Entry] = []
        for model in models:
            if model.startswith(FAMILY):
                out += await self._family_entries(model, nodes)
            else:
                out += [(n, model) for n in nodes]
        return list(dict.fromkeys(out))

    async def _family_entries(self, wanted: str, nodes: list[str]) -> list[Entry]:
        """The quantisations of a family (D143) on each of ``nodes``, in the order of the nodes; of
        several on one node the loaded one first, then the one that is loading (never a second
        load beside it), then the one measured fastest there, then the smallest, which is the
        likeliest to fit. When no node has any, the family itself stands in the list, so the
        refusal names what is missing instead of another model answering unasked, as with a file
        nobody has."""
        views = {v.name: v for v in await self.gateway.node_views()}
        out: list[Entry] = []
        for node in nodes:
            view = views.get(node)
            if view is None:
                continue
            files = [m for m in view.models if FAMILY + model_facts.family(m) == wanted]
            files.sort(
                key=lambda m: (
                    not view.models[m],
                    m not in view.loading,
                    -(view.speeds.get(m) or 0.0),
                    view.sizes_mb.get(m) or float("inf"),
                    m,
                )
            )
            out += [(node, m) for m in files]
        return out or [(n, wanted) for n in nodes]

    async def _stored(
        self, role: str, application: str | None, same_as: str | None = None
    ) -> tuple[list[Entry], str]:
        """The row for the role as a list and where it came from; empty when the row says
        nothing (the caller then uses the hub's default model). With house models the nodes'
        own models decide, the row only names the nodes (:meth:`house_entries`)."""
        if entries := self.house_entries(role, application):
            return entries, HOUSE_WHERE
        if (found := self.row_of(role, application)) is not None:
            key, row = found
            if entries := await self._row_entries(key, row, same_as):
                return entries, f"the row {key} of the table"
        return [], ""

    async def chain(
        self, role: str, application: str | None = None, same_as: str | None = None
    ) -> list[tuple[str, str]]:
        """``[(node, model)]``, best first, with ``auto`` replaced by the model it stands for;
        empty when nothing is ordered for the role (the caller then uses a default).
        ``same_as`` is the model of the answer a check or a summary belongs to."""
        return (await self._chain_from(role, application, same_as))[0]

    async def free_places(self, role: str, application: str | None) -> dict[str, int]:
        """The free places of the nodes of ``role``'s row for ``application`` (node -> places),
        nodes that cannot take work now left out (#354 step 5)."""
        return await node_chain.free_places(self.gateway, await self.chain(role, application))

    async def row_chain(self, role: str, application: str | None) -> list[tuple[str, str]]:
        """``(node, model)`` of the row for ``role`` in its order, as :meth:`resolve` reads it:
        what a caller tries next when the node it chose cannot serve (chat, issue 2.58)."""
        chain, _ = await self._chain_from(role, application)
        return chain

    async def _chain_from(
        self, role: str, application: str | None, same_as: str | None = None
    ) -> tuple[list[tuple[str, str]], str]:
        """The chain and where its list comes from, for the reason of a choice."""
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}")
        entries, where = await self._stored(role, application, same_as)
        out: list[tuple[str, str]] = []
        views = None
        for node, model in entries:
            if model != AUTO:
                out.append((node, model))
                continue
            if views is None:
                views = {v.name: v for v in await self.gateway.node_views()}
            view = views.get(node)
            if view is None:
                continue
            best = best_model(
                [
                    ModelFacts(
                        name,
                        view.sizes_mb.get(name),
                        view.speeds.get(name),
                        loaded,
                    )
                    for name, loaded in view.models.items()
                ],
                role,
            )
            if best is not None:
                out.append((node, best.name))
        if entries and job_context().user_id is not None:
            out, views = await self._for_person(out, role)
        if role == "answer" and self.gateway.choice_mode == "neu" and len(out) > 1:
            # the switch (choice.py): the profile of the answer prefers the best rated model that is
            # loaded; the others stay behind it in the old order
            from topcoat_hub import choice as choice_rules

            if views is None:
                views = {v.name: v for v in await self.gateway.node_views()}
            loaded = {
                (name, model): flag
                for name, view in views.items()
                for model, flag in view.models.items()
            }
            out = choice_rules.order_pairs(
                out,
                {k: bool(v) for k, v in loaded.items()},
                self.gateway.answer_quality,
                choice_rules.profile_for("chat"),
            )
        return out, where

    async def _for_person(
        self, chain: list[tuple[str, str]], role: str
    ) -> tuple[list[tuple[str, str]], dict[str, Any]]:
        """``chain`` without the nodes the person may not use (D156). A guest's own nodes the row
        does not name stand at its end, so work goes on there when no shared node takes it."""
        person = job_context().user_id
        views = {v.name: v for v in await self.gateway.node_views()}
        out = [(node, model) for node, model in chain if node in views]
        listed = {node for node, _ in out}
        wanted = list(dict.fromkeys(model for _, model in chain))
        for name, view in views.items():
            if view.owner_id != person or person in view.admins or name in listed:
                continue
            have = [m for m in wanted if m in view.models]
            if not have:
                best = best_model(
                    [
                        ModelFacts(m, view.sizes_mb.get(m), view.speeds.get(m), loaded)
                        for m, loaded in view.models.items()
                    ],
                    role,
                )
                have = [best.name] if best else []
            out += [(name, m) for m in have]
        return out, views

    async def sleeping_for(
        self, role: str, application: str | None, picked: str | None = None
    ) -> list[str]:
        """The offline nodes that work for ``role`` can only wait for (#948): no node of its row
        (or of the model ``picked``) can take it now, and these are the ones that could, were they
        on. Empty when one can take it, or when no node that is off would help. Nothing is woken."""
        if picked:
            wanted = [picked]
        else:
            chain = await self.row_chain(role, application)
            wanted = [f"{m}@{n}" for n, m in chain] or [await self.default_model()]
            if wanted == [""]:  # no row, and no node that is on has a model: any that is off helps
                views = await self.gateway.node_views()
                return [
                    v.name
                    for v in views
                    if not v.connected and any(not is_embedding_name(m) for m in v.models)
                ]
        off: list[str] = []
        for requested in wanted:
            try:
                await self.gateway.route_now(requested)
                return []
            except GatewayError as exc:
                if exc.code != "model_unavailable":
                    continue  # kept free of this work, no such model: no node coming on helps
            off += [n for n in await self.gateway.offline_nodes(requested) if n not in off]
        return off

    async def _first_after_side_work(self, chain: list[tuple[str, str]]) -> node_chain.Pick | None:
        """The pick of the row (:func:`node_chain.pick`), unless its first node was passed over only
        because it answers one of the hub's own short questions: that ends in seconds, and a run
        stays for minutes where it starts. Live 2026-12-23: every order from the chat began in the
        moment the hub asked where the turn belongs, and went to a node ten times slower. A run that
        already works on another node goes on there, and a first node that is gaming or paused is
        not waited for."""
        side_work = getattr(self.gateway, "only_side_work", None)  # a stand-in may lack it
        run_node = getattr(self.gateway, "run_node", None)
        first = chain[0][0]
        if side_work is None or (run_node is not None and run_node() not in (None, first)):
            return await node_chain.pick(self.gateway, chain)
        until: float | None = None
        while True:  # ends with the pick, after SIDE_WORK_SECONDS at the latest
            # asked before the pick and after it: the question may end or begin while it runs, and
            # a node that got free in that moment must be looked at once more
            before = side_work(first)
            got = await node_chain.pick(self.gateway, chain)
            if (
                got is None
                or got.node == first
                or got.fallback_from is not None  # passed over for more than being full
                or not (before or side_work(first))
            ):
                return got
            until = until or self._wait_until()
            if time.monotonic() >= until:
                return got
            await asyncio.sleep(SIDE_WORK_PAUSE)

    def _wait_until(self) -> float:
        """When the current run stops waiting for its first node: one span for the whole run, or a
        node with one short question after the other would hold up every turn of it."""
        now = time.monotonic()
        task = job_context().task_id
        if task is None:
            return now + SIDE_WORK_SECONDS
        for old, until in list(self._waits_until.items()):
            if now - until > 6 * 3600:
                del self._waits_until[old]
        return self._waits_until.setdefault(task, now + SIDE_WORK_SECONDS)

    def run_ended(self, task_id: uuid.UUID) -> None:
        """The run is over: when the person lets it go on, it may wait for its first node again."""
        self._waits_until.pop(task_id, None)

    async def resolve(
        self,
        role: str,
        *,
        application: str | None = None,
        picked: str | None = None,
        fallback: str | None = None,
        if_none: str = "first",
        same_as: str | None = None,
        avoid: Iterable[str] = (),
    ) -> Choice:
        """The node and model for ``role``. ``picked`` is what a person chose (``model`` or
        ``model@node``); ``fallback`` the model to use when no list is stored (default: the hub's).
        When a list is stored but no node of it can take the work now, ``if_none`` says what comes
        back: ``first`` the first entry (the caller's route check then names the reason), or
        ``default`` the fallback model as if no list were stored. ``avoid``: nodes a run moved off
        (its answer broke off there, or the node yielded); the row's other nodes come first, and
        only a row with no other node gives one of them again."""
        need = self.min_context(role, application)
        if picked:
            model, _, node = picked.partition("@")
            return Choice(
                model, node or None, "chosen by the person", min_context=need, why="person"
            )
        chain, where = await self._chain_from(role, application, same_as)
        skip = set(avoid)
        if skip:
            chain = [(n, m) for n, m in chain if n not in skip] or chain
        if role == "agent" and (application or "chat") != "chat" and may_wake() and chain:
            # work the chat handed on, or a run the person started, wakes the first node of its
            # row instead of falling to the next one that is awake (D149); timers never do
            node, model = chain[0]
            sleeping = getattr(
                self.gateway, "_sleeping_house_nodes", None
            )  # a stand-in may lack it
            asleep = await sleeping(model, node) if sleeping is not None else []
            if any(n.name == node for n in asleep) and not self.gateway.wake_failed_lately(node):
                return Choice(
                    model,
                    node,
                    f"the first of {where}: {node} is asleep and is woken",
                    min_context=need,
                    **_why("wake_first", where, node=node),
                )
        if chain:
            # a part of a research team: the node with the fewest agent runs (#354 step 5)
            spread = bool(job_context().part) and role == "agent"
            if role == "agent" and not spread and (application or "chat") != "chat" and may_wake():
                got = await self._first_after_side_work(chain)
            else:
                got = await node_chain.pick(self.gateway, chain, spread=spread)
            if got is not None:
                reason = f"the first of {where} that can take it now ({got.node})"
                # the model is chosen here, the node later: every node the row names for this
                # model may take the request, whichever has a free place first
                same_model = tuple(dict.fromkeys(n for n, m in chain if m == got.model))
                if spread:  # the part stays on the node chosen for it, not the first free one
                    same_model = ()
                    claim = getattr(self.gateway, "claim_run", None)
                    if claim is not None:
                        claim(got.node)
                return Choice(
                    got.model,
                    got.node,
                    reason,
                    fallback_from=got.fallback_from,
                    fallback_state=got.fallback_state,
                    min_context=need,
                    nodes=same_model if len(same_model) > 1 else (),
                    **_why("first_free", where, node=got.node),
                )
            if if_none == "first":
                node, model = chain[0]
                return Choice(
                    model,
                    node,
                    f"no node of {where} can take it now: the first one",
                    min_context=need,
                    **_why("first_listed", where),
                )
        return Choice(
            fallback or await self.default_model(),
            None,
            f"no row of the table decides for {role}: the hub's default model",
            min_context=need,
            why="default",
            why_args={"role": role},
        )
