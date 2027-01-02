"""A new issue runs by itself to a tested draft (D165): the investigation, then the plan carried
out; the draft is tested without a click (D160). Taking a draft over and rolling it out stay the
person's clicks.

Only an issue filed from now on carries the mark (``run.auto``, set by
:func:`~topcoat_hub.project_issues.file_issue`), so no older issue starts by itself. The marked
issues of a person go one after the other, oldest first. The mark says what comes next:
``investigate``, then ``plan``, then ``drafting``; it goes when there is nothing left to start."""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select

from topcoat_hub.gateway import asked_by_person
from topcoat_hub.models import ProjectNode
from topcoat_hub.project_iterations import IterationStore
from topcoat_hub.project_store import ProjectStore

if TYPE_CHECKING:
    from topcoat_hub.project_runs import RunService

log = logging.getLogger(__name__)


async def waiting(runs: RunService) -> list[uuid.UUID]:
    """The people who have a marked issue."""
    async with runs._sessionmaker() as db:
        return list(
            await db.scalars(
                select(ProjectNode.user_id)
                .where(ProjectNode.run["auto"].astext.is_not(None))
                .distinct()
            )
        )


async def advance(runs: RunService, user_id: uuid.UUID) -> None:
    """Start what the person's oldest marked issue needs next; nothing while a run of it goes."""
    async with runs.auto_lock:
        async with runs._sessionmaker() as db:
            ids = list(
                await db.scalars(
                    select(ProjectNode.id)
                    .where(
                        ProjectNode.user_id == user_id,
                        ProjectNode.kind == "task",
                        ProjectNode.trashed_at.is_(None),
                        ProjectNode.run["auto"].astext.is_not(None),
                    )
                    .order_by(ProjectNode.created_at)
                )
            )
        for node_id in ids:
            if await _step(runs, user_id, node_id):
                return


async def _mark(
    runs: RunService, user_id: uuid.UUID, node_id: uuid.UUID, stage: str | None
) -> None:
    store = ProjectStore(runs._sessionmaker, runs._store.actor)
    node, _project = await runs._store.load(user_id, node_id)
    run = {k: v for k, v in (node.run or {}).items() if k != "auto"}
    if stage:
        run["auto"] = stage
    await store.update_node(user_id, node_id, revision=node.revision, fields={"run": run})


async def _step(runs: RunService, user_id: uuid.UUID, node_id: uuid.UUID) -> bool:
    """One marked issue. True: it holds the queue (its run goes, or no place is free)."""
    from topcoat_hub.project_runs import ProgramsBusy

    node, _project = await runs._store.load(user_id, node_id)
    stage = (node.run or {}).get("auto")
    if node.status == "in_progress":
        return True
    try:
        if node.status in ("done", "dropped"):
            await _mark(runs, user_id, node_id, None)
            return False
        if stage == "investigate" and node.status == "todo":
            with asked_by_person():  # the person filed it: it may wake a sleeping node
                await runs.start_node(user_id, node_id)
            await _mark(runs, user_id, node_id, "plan")
            return True
        if stage in ("investigate", "plan") and await runs.issue_plan(user_id, node_id):
            iterations = IterationStore(runs._sessionmaker, runs._store.actor)
            await iterations.begin(
                user_id, node_id, based_on=None, feedback="", keep=False, rating=None
            )
            try:
                with asked_by_person():
                    await runs.start_node(user_id, node_id, iterate=True, program="issue_plan")
            except Exception:
                await iterations.cancel(user_id, node_id)
                raise
            await _mark(runs, user_id, node_id, "drafting")
            return True
        await _mark(runs, user_id, node_id, None)
    except ProgramsBusy:
        return True  # the next end of a run, or the next node, asks again
    except Exception:
        log.exception("issue %s did not go on by itself", node.number)
        await _mark(runs, user_id, node_id, None)  # it must not hold up the ones behind it
    return False
