"""Whose turn it is on each task of an Akte: what the board is ordered by (docs/HUB-API.md).

The click and the answer a task waits for are the ones of "Waiting for you" (``overview``), so the
board and that list never tell two stories. The rest follows from the task itself. Read only, and
every query is scoped to the person.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.models import IssueFix, ProjectNode, ProjectRelation
from topcoat_hub.overview import Waiting
from topcoat_hub.project_base import owned

# a fix in one of these states is being worked on by a machine, or has its click and waits in line
_FIX_RUNS = ("applying", "testing", "queued", "waiting")
_FINISHED = ("done", "dropped")
# the card of what waits -> what the person has to do
_ANSWERS = ("question",)


def _task_of(nodes: dict[uuid.UUID, ProjectNode], node_id: uuid.UUID | None) -> uuid.UUID | None:
    """The task this entry belongs to: itself, or the one it stands under or answers."""
    seen: set[uuid.UUID] = set()
    while node_id is not None and node_id not in seen:
        node = nodes.get(node_id)
        if node is None:
            return None
        if node.kind == "task":
            return node.id
        seen.add(node_id)
        node_id = node.in_reply_to or node.parent_id
    return None


def _entry_node(entry: Waiting, by_run: dict[str, uuid.UUID]) -> uuid.UUID | None:
    if entry.kind == "proposal":
        return by_run.get(str(entry.card.get("task_id") or ""))
    if entry.kind in ("release", "question"):
        return uuid.UUID(entry.ref_id)
    node = (entry.open.get("props") or {}).get("node")
    return uuid.UUID(node) if node else None


async def _blockers(
    db: AsyncSession, user_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Task -> the number of an unfinished entry it waits for, in any Akte of the person."""
    pairs: list[tuple[uuid.UUID, uuid.UUID]] = []
    # "node is blocked by other", and "node comes before other"
    for waiting, on, kind in (
        (ProjectRelation.node_id, ProjectRelation.other_id, "blocked_by"),
        (ProjectRelation.other_id, ProjectRelation.node_id, "precedes"),
    ):
        rows = await db.execute(
            select(waiting, on).where(
                ProjectRelation.user_id == user_id,
                ProjectRelation.kind == kind,
                ProjectRelation.valid_to.is_(None),
                waiting.in_(ids),
            )
        )
        pairs += [(a, b) for a, b in rows.all()]
    if not pairs:
        return {}
    rows = await db.execute(
        select(ProjectNode.id, ProjectNode.number).where(
            owned(ProjectNode, user_id),
            ProjectNode.id.in_({b for _, b in pairs}),
            ProjectNode.trashed_at.is_(None),
            ProjectNode.status.notin_(_FINISHED),
        )
    )
    open_ones: dict[uuid.UUID, str] = {node_id: str(number) for node_id, number in rows.all()}
    return {a: open_ones[b] for a, b in pairs if b in open_ones}


async def turns(
    db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID, waiting: Sequence[Waiting]
) -> dict[str, Any]:
    """``waiting`` is the group of that name from :func:`overview.open_things`. A task gets the
    first that fits: ``click``, ``answer``, ``running``, ``stuck``, ``look``, ``idle``, ``done``.
    ``entry`` is where a click or an answer is given: the message or question under the task, or the
    task itself; None for a proposal, which has its card in "Waiting for you" only.
    ``elsewhere`` counts what waits in this Akte and belongs to none of its tasks."""
    nodes = {
        n.id: n
        for n in await db.scalars(
            select(ProjectNode).where(
                owned(ProjectNode, user_id),
                ProjectNode.project_id == project_id,
                ProjectNode.trashed_at.is_(None),
            )
        )
    }
    tasks = {n.id for n in nodes.values() if n.kind == "task"}
    by_run = {str(n.task_id): n.id for n in nodes.values() if n.task_id}
    asks: dict[uuid.UUID, tuple[str, str | None]] = {}
    elsewhere = 0
    for entry in waiting:
        # "review" is the task's own status, which decides below
        if entry.kind == "review" or (entry.akte or {}).get("id") != str(project_id):
            continue
        node_id = _entry_node(entry, by_run)
        task = _task_of(nodes, node_id)
        if task is None:
            elsewhere += 1
        elif entry.kind in _ANSWERS:
            asks.setdefault(task, ("answer", str(node_id)))
        elif task not in asks or asks[task][0] == "answer":  # the newest click, before any answer
            asks[task] = ("click", None if entry.kind == "proposal" else str(node_id))
    fixing = set(
        await db.scalars(
            select(IssueFix.issue_id).where(
                IssueFix.user_id == user_id,
                IssueFix.issue_id.in_(tasks),
                IssueFix.state.in_(_FIX_RUNS),
            )
        )
    )
    blocked_by = await _blockers(db, user_id, tasks)
    out: dict[str, dict[str, str | None]] = {}
    for task in tasks:
        node = nodes[task]
        waits_for = place = None
        if task in asks:
            turn, place = asks[task]
        elif node.status in _FINISHED:
            turn = "done"
        elif task in fixing or node.next_iteration is not None or node.status == "in_progress":
            turn = "running"
        elif node.status == "blocked" and task not in blocked_by:
            turn = "stuck"
        elif node.status == "in_review":
            turn = "look"
        else:
            turn, waits_for = "idle", blocked_by.get(task)
        out[str(task)] = {"turn": turn, "waits_for": waits_for, "entry": place}
    return {"turns": out, "elsewhere": elsewhere}
