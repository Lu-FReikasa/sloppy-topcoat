"""What runs now for a person (#946, the Overview's second block; D153, the view "Running now"):
the answers in the chat, the agent tasks, the block programs (a research), the fixes in the
workshop, the notes taken from chats, and whatever else the machines do (``overview_rest.py``).
One line per piece of work, whose step changes, never one per request. Only work that is going on,
never a status somebody set: an Akte is not "running" because it is open.

Read only, nothing is kept. Where a piece of work waits, the entry says for what, as the queues of
the gateway know it (``Reason``); the web words it. Everything is the person's own (D20); what
stands on the machines (:func:`machines`) is the admin's view, as on the nodes page."""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import overview_rest, work_names
from topcoat_hub import overview_titles as titles
from topcoat_hub.agent_store import ACTIVE, BLOCK_ORIGIN, PROGRAM_KIND
from topcoat_hub.blocks.service import HELPERS
from topcoat_hub.inbox import _applications, akten_of
from topcoat_hub.models import (
    AgentTask,
    Conversation,
    IssueFix,
    Node,
    NodeInventory,
    Order,
    Project,
    ProjectNode,
)
from topcoat_hub.project_base import owned
from topcoat_hub.running_item import Running, ids
from topcoat_hub.views import is_compute, node_summary
from topcoat_hub.work_queues import DIGEST_WORK, Queues, work_of

FIX_STATES = ("applying", "testing", "queued", "waiting")
CHAT_ORIGIN = "chat"  # a check an answer in the chat is based on
ENDED_FOR = timedelta(seconds=30)  # how long a finished piece of work still stands there
ENDS = {"done": "done", "failed": "failed", "canceled": "stopped"}


def _works_for(run: Any) -> str | None:
    """The task of an Akte a block program works for: its own run, or a program that run asked."""
    task = getattr(getattr(run.engine, "ports", None), "task_id", None)
    return str(task) if task is not None else None


def _steps_of(run: Any) -> set[str]:
    """The agent tasks a block program has started so far (its live events name them)."""
    return {
        str(task)
        for _, data in run.events
        if isinstance(inner := data.get("data"), dict) and (task := inner.get("task_id"))
    }


async def _project_nodes(
    db: AsyncSession, user_id: uuid.UUID, tasks: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[ProjectNode, Project]]:
    """The node of an Akte a task works on, by task."""
    rows = await db.execute(
        select(ProjectNode, Project)
        .join(Project, Project.id == ProjectNode.project_id)
        .where(owned(Project, user_id), ProjectNode.task_id.in_(list(tasks)))
        .order_by(Project.confidential)  # a run in two Akten: the confidential one counts
    )
    return {node.task_id: (node, project) for node, project in rows.all() if node.task_id}


async def _places(
    db: AsyncSession, user_id: uuid.UUID, work: list[AgentTask]
) -> dict[uuid.UUID, tuple[ProjectNode | None, Project]]:
    """The Akte each task belongs to, with its node there; no node for a task whose turn is filed
    there or whose run its page started."""
    places: dict[uuid.UUID, tuple[ProjectNode | None, Project]] = {}
    places |= await _project_nodes(db, user_id, {t.id for t in work})
    for task, akte in (await akten_of(db, user_id, work)).items():
        # it may belong to a confidential Akte besides its node's: that one alone is told
        if task not in places or (akte.confidential and not places[task][1].confidential):
            places[task] = (None, akte)
    return places


def _in_akte(entry: Running, node: ProjectNode | None, project: Project, lang: str) -> None:
    entry.akte = {"id": str(project.id), "title": titles.akte(project, lang)}
    if node is not None:
        entry.open = {
            "module": "page.project",
            "props": {"project": str(project.id), "node": str(node.id)},
        }
    if project.confidential:  # its title only (D65)
        entry.title = titles.confidential_run(titles.akte(project, lang), lang)


def _follow(entry: Running, queues: Queues) -> None:
    """Where the machines are with it: its nodes, its step and for what it waits."""
    entry.nodes, entry.reason = queues.nodes(entry.covers), queues.reason(entry.covers)
    entry.step = queues.step(entry.covers)


async def _titles_of(
    db: AsyncSession, user_id: uuid.UUID, conversations: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    rows = await db.execute(
        select(Conversation.id, Conversation.title).where(
            Conversation.user_id == user_id, Conversation.id.in_(conversations)
        )
    )
    return {conversation: title for conversation, title in rows.all()}


async def _answers(
    db: AsyncSession, state: Any, user_id: uuid.UUID, lang: str, queues: Queues
) -> list[Running]:
    """The answers being written in the person's chats, each with the checks it is based on."""
    runs = state.runs.of_person(user_id)
    if not runs:
        return []
    chats = {r.conversation_id for r in runs}
    named = await _titles_of(db, user_id, chats)
    checks: dict[uuid.UUID, set[str]] = {}
    rows = await db.execute(
        select(AgentTask.conversation_id, AgentTask.id).where(
            AgentTask.user_id == user_id,
            AgentTask.conversation_id.in_(chats),
            AgentTask.origin == CHAT_ORIGIN,
            AgentTask.status.in_(ACTIVE),
        )
    )
    for chat, check in rows.all():
        if chat is not None:
            checks.setdefault(chat, set()).add(str(check))
    out = []
    for r in runs:
        what = "after" if r.answered else "answer"
        entry = Running(
            "answer",
            str(r.message_id),
            work_names.in_chat(what, named.get(r.conversation_id, ""), lang),
            "chat",
            r.since,
            open={"module": "page.chat", "props": {"id": str(r.conversation_id)}},
            stop={"kind": "answer", "id": str(r.message_id)},
            origin="chat",
            covers=ids(r.conversation_id) | checks.get(r.conversation_id, set()),
        )
        _follow(entry, queues)
        out.append(entry)
    return out


async def _orders(
    db: AsyncSession, user_id: uuid.UUID, messages: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[Order, Project | None]]:
    """The order a message of an Akte carries, with the Akte it belongs to."""
    rows = await db.execute(
        select(Order, Project)
        .outerjoin(Project, (Project.id == Order.project_id) & (Project.user_id == user_id))
        .where(Order.user_id == user_id, Order.message_id.in_(messages))
    )
    return {o.message_id: (o, project) for o, project in rows.all() if o.message_id}


def _of_order(entry: Running, order: Order, akte: Project | None, lang: str) -> None:
    """An order is named after what the person asked for and leads back to its chat."""
    entry.title = titles.run(order.topic, entry.application, lang)
    entry.akte = {"id": str(akte.id), "title": titles.akte(akte, lang)} if akte else None
    if order.conversation_id is not None:
        entry.origin = "chat"
        entry.open = {"module": "page.chat", "props": {"id": str(order.conversation_id)}}
    if akte is not None and akte.confidential:  # its title only (D65)
        entry.title = titles.confidential_run(titles.akte(akte, lang), lang)


async def _task_rows(db: AsyncSession, user_id: uuid.UUID) -> list[AgentTask]:
    """The person's tasks that go on, or ended a moment ago."""
    just = datetime.now(UTC) - ENDED_FOR
    return list(
        await db.scalars(
            select(AgentTask).where(
                AgentTask.user_id == user_id,
                AgentTask.status.in_(ACTIVE)
                | (AgentTask.finished_at.is_not(None) & (AgentTask.finished_at > just)),
                AgentTask.origin != BLOCK_ORIGIN,  # a step of a program, which is listed itself
            )
        )
    )


async def _tasks(
    db: AsyncSession, state: Any, user_id: uuid.UUID, lang: str, queues: Queues, answers: set[str]
) -> list[Running]:
    """``answers``: what the lines of the chat's answers stand for; their checks have no other."""
    programs = state.project_runs.program_runs()
    asked: dict[str, set[str]] = {}  # the steps of the programs that work for a task
    for run in state.blocks.runs_of(user_id):
        if not run.finished and (task := _works_for(run)):
            asked.setdefault(task, set()).update(ids(run.run_id) | _steps_of(run))
    rows = await _task_rows(db, user_id)
    checks: dict[uuid.UUID, set[str]] = {}
    for t in rows:  # a coordinator works through the checks it started
        if t.parent_id is not None:
            checks.setdefault(t.parent_id, set()).add(str(t.id))
    work = [t for t in rows if t.parent_id is None and str(t.id) not in answers]
    places = await _places(db, user_id, work)
    orders = await _orders(db, user_id, {node.id for node, _ in places.values() if node})
    chats = {t.conversation_id for t in work if t.conversation_id is not None}
    apps = await _applications(db, user_id, chats)
    named = await _titles_of(db, user_id, chats)
    out = []
    for t in work:
        ended = None if t.status in ACTIVE else ENDS.get(t.status, "done")
        if ended and t.origin == CHAT_ORIGIN:
            continue  # the answer that asked for it says what came of it
        node, akte = places.get(t.id, (None, None))
        app = t.application or apps.get(t.conversation_id or t.id) or "admin"
        entry = Running(
            "task",
            str(t.id),
            titles.run(node.title if node else t.title, app, lang),
            app,
            t.started_at or t.created_at,
            open={"module": "page.tasks", "props": {"id": str(t.id)}},
            stop={"kind": "task", "id": str(t.id)},
            covers=ids(t.id) | checks.get(t.id, set()) | asked.get(str(t.id), set()),
        )
        if t.origin == CHAT_ORIGIN and t.conversation_id is not None:
            # its own title is the prompt the hub wrote
            entry.title = work_names.in_chat("check", named.get(t.conversation_id, ""), lang)
            entry.origin = "chat"
        if t.kind == PROGRAM_KIND:
            run = programs.get(t.id)
            # an ended program whose result is still being checked cannot be stopped any more
            going = run is not None and not run.finished
            entry.stop = {"kind": "program", "id": str(run.run_id)} if going else None
        if akte is not None:
            _in_akte(entry, node, akte, lang)
            if node is not None and node.id in orders and not akte.confidential:
                _of_order(entry, *orders[node.id], lang)
        _follow(entry, queues)
        if entry.reason is None and t.status == "queued":
            entry.reason, entry.step = {"code": "machine"}, {"code": "queued", "node": None}
        if ended:
            entry.ended, entry.since = ended, t.finished_at
            entry.stop = entry.reason = entry.step = None
        out.append(entry)
    return out


def _programs(blocks: Any, user_id: uuid.UUID, lang: str, queues: Queues) -> list[Running]:
    """The block programs that work for no task of an Akte (such a one is part of its entry)."""
    out = []
    for run in blocks.runs_of(user_id):
        if run.finished or _works_for(run) or run.function in HELPERS:
            continue
        question = str(run.inputs.get("question") or "")
        app = "research" if question else "admin"
        entry = Running(
            "program",
            str(run.run_id),
            titles.run(question or run.program.get("title"), app, lang),
            app,
            datetime.fromtimestamp(run.result.started, UTC),
            open={"module": "page.research", "props": {}} if question else {},
            stop={"kind": "program", "id": str(run.run_id)},
            covers=ids(run.run_id) | _steps_of(run),
        )
        _follow(entry, queues)
        out.append(entry)
    return out


async def _fixes(db: AsyncSession, user_id: uuid.UUID, lang: str) -> list[Running]:
    rows = await db.execute(
        select(IssueFix, ProjectNode, Project)
        .join(ProjectNode, ProjectNode.id == IssueFix.issue_id)
        .join(Project, Project.id == ProjectNode.project_id)
        .where(
            IssueFix.user_id == user_id,
            owned(Project, user_id),
            IssueFix.state.in_(FIX_STATES),
        )
    )
    out = []
    for fix, issue, project in rows.all():
        entry = Running(
            "fix",
            str(fix.id),
            titles.fix_run(fix.state == "queued", issue.number, issue.title, lang),
            "dev",
            fix.updated_at,
            step={"code": "working", "node": None},
        )
        if fix.state == "waiting":  # a click in line: nothing runs for it yet
            entry.reason, entry.step = {"code": "machine"}, {"code": "queued", "node": None}
        _in_akte(entry, issue, project, lang)
        out.append(entry)
    return out


def _digest(digester: Any, user_id: uuid.UUID, lang: str, queues: Queues) -> list[Running]:
    """The notes the hub takes from the person's chats, as one entry."""
    status, chats = digester.status(user_id), digester.active_of(user_id)
    running, waiting = status["running"], status["waiting"]
    if not running and not waiting:
        return []
    reason = None if running else {"code": "machine"}
    mine = (b for b in queues.busy() if b.get("conversation_id") in chats)
    nodes = sorted({b["node"] for b in mine if work_of(b) in DIGEST_WORK})
    title = titles.digest_run(running + waiting, lang)
    entry = Running("digest", "digest", title, "chat", None, nodes=nodes, reason=reason)
    entry.origin = "hub"
    return [entry]


def _name_what_is_ahead(found: list[Running]) -> None:
    """What waits for its place on a machine says which work has it."""
    has: dict[str, str] = {}
    for entry in found:
        for node in entry.nodes:
            has.setdefault(node, entry.title)
    for entry in found:
        if entry.reason and entry.reason["code"] == "node":
            entry.reason["before"] = has.get(entry.reason["node"])


async def running(
    db: AsyncSession, state: Any, user_id: uuid.UUID, lang: str, everything: bool = False
) -> list[Running]:
    """Everything that runs for the person: what works first, then what waits, then what ended a
    moment ago, the longest first. ``everything`` (an admin): also the hub's own work, the nodes'
    own, and that somebody else's runs, without a word of it."""
    nodes = list(await db.scalars(select(Node)))
    queues = Queues(state.gateway, nodes)
    answers = await _answers(db, state, user_id, lang, queues)
    out = [
        *answers,
        *await _tasks(db, state, user_id, lang, queues, set().union(*(a.covers for a in answers))),
        *_programs(state.blocks, user_id, lang, queues),
        *await _fixes(db, user_id, lang),
        *_digest(state.digester, user_id, lang, queues),
    ]
    told = DIGEST_WORK if any(e.kind == "digest" for e in out) else frozenset()
    # an ended one too: its last request may still be on its way out
    covered = set().union(*(e.covers for e in out))
    out += await overview_rest.rest(
        db, user_id, lang, queues.rest(covered), told, everything, state.blocks.owners()
    )
    if everything:
        out += await overview_rest.nodes_own(db, state, nodes, lang)
    _name_what_is_ahead(out)
    late = datetime.max.replace(tzinfo=UTC)
    return sorted(out, key=lambda r: (bool(r.ended), r.reason is not None, r.since or late))


async def machines(db: AsyncSession, state: Any) -> list[dict[str, Any]]:
    """One line per compute node: its state, the models it holds, whether it works now."""
    rows = await db.execute(
        select(Node, NodeInventory)
        .outerjoin(NodeInventory, NodeInventory.node_id == Node.id)
        .order_by(Node.name)
    )
    busy = {b["node"] for b in state.gateway.activity()}
    out = []
    for node, inventory in rows.all():
        summary = node_summary(node, inventory, state.sessions.is_connected(node.id))
        if is_compute(summary):
            loaded = [m["name"] for m in summary["models"] if m.get("loaded")]
            out.append(
                {
                    "name": node.name,
                    "state": summary["state"],
                    "models": loaded,
                    "busy": node.name in busy,
                }
            )
    return out
