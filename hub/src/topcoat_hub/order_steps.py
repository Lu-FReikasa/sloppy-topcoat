"""What an open order is doing right now, for its work card in the chat (D112): "wakes node-nvidia",
"loads the model", "writes the change" instead of only "works on it". Read only and computed each
time from the live state of the gateway and the run's own steps; nothing is kept."""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.agent_store import ACTIVE
from topcoat_hub.models import AgentStep, AgentTask, Node, Order, ProjectNode
from topcoat_hub.work_queues import Queues

AT_WORK = ("queued", "running")  # an order that waits for the person, or is over, has no step
SHEET_READ = "sheets.read"


async def _runs(
    db: AsyncSession, user_id: uuid.UUID, orders: Sequence[Order]
) -> dict[uuid.UUID, AgentTask]:
    """The run of each order that is at work. An order can stay "running" when its run ended without
    telling it (live 2026-12-22, three of them for days): nothing works on it, so it has none."""
    asked = {o.message_id: o.id for o in orders if o.status in AT_WORK and o.message_id}
    if not asked:
        return {}
    rows = await db.execute(
        select(ProjectNode.id, AgentTask)
        .join(AgentTask, AgentTask.id == ProjectNode.task_id)
        .where(
            ProjectNode.id.in_(list(asked)),
            ProjectNode.user_id == user_id,
            AgentTask.user_id == user_id,
            AgentTask.status.in_(ACTIVE),
        )
    )
    return {asked[message]: task for message, task in rows.all()}


async def _parts(
    db: AsyncSession, user_id: uuid.UUID, runs: list[uuid.UUID]
) -> dict[uuid.UUID, set[str]]:
    """The checks a run split its work into, by run: a machine that works for one works for it."""
    out: dict[uuid.UUID, set[str]] = {}
    rows = await db.execute(
        select(AgentTask.parent_id, AgentTask.id).where(
            AgentTask.user_id == user_id, AgentTask.parent_id.in_(runs)
        )
    )
    for parent, task in rows.all():
        if parent is not None:
            out.setdefault(parent, set()).add(str(task))
    return out


async def _sheet_read(
    db: AsyncSession, user_id: uuid.UUID, runs: list[uuid.UUID]
) -> set[uuid.UUID]:
    """The runs that have read a sheet: what they write from here on is the change."""
    if not runs:
        return set()
    return set(
        await db.scalars(
            select(AgentStep.task_id).where(
                AgentStep.user_id == user_id,
                AgentStep.task_id.in_(runs),
                AgentStep.kind == "observation",
                AgentStep.data["tool"]["capability"].astext == SHEET_READ,
                AgentStep.data["evidence"].astext.is_not(None),  # a refused read has none
            )
        )
    )


async def steps(
    db: AsyncSession, gateway: Any, user_id: uuid.UUID, orders: Sequence[Order]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Per order at work: ``{"code": …, "node": <name or None>}``. For Sheets ``working`` is told
    apart as ``reading`` and ``writing``."""
    runs = await _runs(db, user_id, orders)
    if not runs:
        return {}
    queues = Queues(gateway, await db.scalars(select(Node)))
    parts = await _parts(db, user_id, [t.id for t in runs.values()])
    read = await _sheet_read(
        db, user_id, [t.id for t in runs.values() if t.application == "sheets"]
    )
    out = {}
    for order_id, task in runs.items():
        step = queues.step({str(task.id)} | parts.get(task.id, set()))
        if step["code"] == "working":
            if task.status == "queued":
                step = {"code": "queued", "node": None}  # waits for a free place in the hub
            elif task.application == "sheets":
                step["code"] = "writing" if task.id in read else "reading"
        out[order_id] = step
    return out
