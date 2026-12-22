"""What runs now for a person (#946, the Overview's second block): the agent tasks, the block
programs (a research), the fixes in the workshop and the notes taken from chats. Only work that is
going on, never a status somebody set: an Akte is not "running" because it is open.

Read only, nothing is kept. Where a piece of work waits, the entry says for what, as the queues of
the gateway know it (``Reason``); the web words it. Everything is the person's own (D20); what
stands on the machines (:func:`machines`) is the admin's view, as on the nodes page."""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import overview_titles as titles
from topcoat_hub.agent_store import ACTIVE, BLOCK_ORIGIN, PROGRAM_KIND
from topcoat_hub.inbox import _applications
from topcoat_hub.models import AgentTask, IssueFix, Node, NodeInventory, Project, ProjectNode
from topcoat_hub.project_base import owned
from topcoat_hub.views import is_compute, node_summary

# programs another part of the hub starts for a moment inside its own work
HELPERS = frozenset({"find_passages"})
FIX_STATES = ("applying", "testing", "queued")


@dataclass
class Running:
    """One piece of work. ``stop`` names the route that ends it ({kind, id}), if it can be ended;
    ``reason`` says for what it waits: ``{"code": "node" | "pool" | "machine", …}``."""

    kind: str
    ref_id: str
    title: str
    application: str
    since: datetime | None
    nodes: list[str] = field(default_factory=list)
    reason: dict[str, Any] | None = None
    akte: dict[str, str] | None = None
    open: dict[str, Any] = field(default_factory=dict)
    stop: dict[str, str] | None = None


class Queues:
    """The gateway's live view by task: on which nodes it works, and for what it waits."""

    def __init__(self, gateway: Any, nodes: Iterable[Node]) -> None:
        self._busy = gateway.activity()
        self._pool = gateway.pool_waiting_jobs()
        self._slots = {n.name: gateway.waiting_jobs(n.id) for n in nodes}

    def nodes(self, tasks: set[str]) -> list[str]:
        return sorted({b["node"] for b in self._busy if b.get("task_id") in tasks})

    def reason(self, tasks: set[str]) -> dict[str, Any] | None:
        """Why nothing of these tasks runs on a machine now; None when something does, or when
        they wait for no machine (a tool call, the hub's own work)."""
        if self.nodes(tasks):
            return None
        for node, jobs in self._slots.items():
            for ahead, job in enumerate(jobs):
                if job.get("task_id") in tasks:
                    return {"code": "node", "node": node, "ahead": ahead}
        for job in self._pool:
            if job.get("task_id") in tasks:
                return {"code": "pool", "nodes": list(job["nodes"]), "ahead": job["ahead"]}
        return None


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


def _in_akte(entry: Running, node: ProjectNode, project: Project, lang: str) -> None:
    entry.akte = {"id": str(project.id), "title": project.title}
    entry.open = {
        "module": "page.project",
        "props": {"project": str(project.id), "node": str(node.id)},
    }
    if project.confidential:  # its title only (D65)
        entry.title = titles.confidential_run(project.title, lang)


async def _tasks(
    db: AsyncSession, state: Any, user_id: uuid.UUID, lang: str, queues: Queues
) -> list[Running]:
    programs = state.project_runs.program_runs()
    asked: dict[str, set[str]] = {}  # the steps of the programs that work for a task
    for run in state.blocks.runs_of(user_id):
        if not run.finished and (task := _works_for(run)):
            asked.setdefault(task, set()).update(_steps_of(run))
    rows = list(
        await db.scalars(
            select(AgentTask).where(
                AgentTask.user_id == user_id,
                AgentTask.status.in_(ACTIVE),
                AgentTask.origin != BLOCK_ORIGIN,  # a step of a program, which is listed itself
            )
        )
    )
    checks: dict[uuid.UUID, set[str]] = {}
    for t in rows:  # a coordinator works through the checks it started
        if t.parent_id is not None:
            checks.setdefault(t.parent_id, set()).add(str(t.id))
    work = [t for t in rows if t.parent_id is None]
    places = await _project_nodes(db, user_id, {t.id for t in work})
    apps = await _applications(
        db, user_id, {t.conversation_id for t in work if t.conversation_id is not None}
    )
    out = []
    for t in work:
        place = places.get(t.id)
        app = t.application or apps.get(t.conversation_id or t.id) or "admin"
        entry = Running(
            "task",
            str(t.id),
            titles.run(place[0].title if place else t.title, app, lang),
            app,
            t.started_at or t.created_at,
            open={"module": "page.tasks", "props": {"id": str(t.id)}},
            stop={"kind": "task", "id": str(t.id)},
        )
        mine = {str(t.id)} | checks.get(t.id, set()) | asked.get(str(t.id), set())
        if t.kind == PROGRAM_KIND:
            run = programs.get(t.id)
            # an ended program whose result is still being checked cannot be stopped any more
            going = run is not None and not run.finished
            entry.stop = {"kind": "program", "id": str(run.run_id)} if going else None
        if place is not None:
            _in_akte(entry, *place, lang)
        entry.nodes, entry.reason = queues.nodes(mine), queues.reason(mine)
        if entry.reason is None and t.status == "queued":
            entry.reason = {"code": "machine"}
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
        steps = _steps_of(run)
        out.append(
            Running(
                "program",
                str(run.run_id),
                titles.run(question or run.program.get("title"), app, lang),
                app,
                datetime.fromtimestamp(run.result.started, UTC),
                nodes=queues.nodes(steps),
                reason=queues.reason(steps),
                open={"module": "page.research", "props": {}} if question else {},
                stop={"kind": "program", "id": str(run.run_id)},
            )
        )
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
        )
        _in_akte(entry, issue, project, lang)
        out.append(entry)
    return out


def _digest(status: dict[str, int], lang: str) -> list[Running]:
    """The notes the hub takes from the person's chats, as one entry."""
    running, waiting = status["running"], status["waiting"]
    if not running and not waiting:
        return []
    reason = None if running else {"code": "machine"}
    title = titles.digest_run(running + waiting, lang)
    return [Running("digest", "digest", title, "chat", None, reason=reason)]


async def running(db: AsyncSession, state: Any, user_id: uuid.UUID, lang: str) -> list[Running]:
    """Everything that runs for the person: what works first, then what waits, the longest first."""
    queues = Queues(state.gateway, await db.scalars(select(Node)))
    out = [
        *await _tasks(db, state, user_id, lang, queues),
        *_programs(state.blocks, user_id, lang, queues),
        *await _fixes(db, user_id, lang),
        *_digest(state.digester.status(user_id), lang),
    ]
    late = datetime.max.replace(tzinfo=UTC)
    return sorted(out, key=lambda r: (r.reason is not None, r.since or late))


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
