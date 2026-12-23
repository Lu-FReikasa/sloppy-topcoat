"""The notice of a research a person started on the Research page: the report is there, or why not.

A chat that starts a research writes its end into the conversation (``chat_engine/answer.py``). A
research started on the page had no such place: whoever left the page never heard of the end (live
2026-12-23: the person asked by voice where the result was, and a second research started)."""

import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import research_profile
from topcoat_hub.blocks.service import LiveBlockRun
from topcoat_hub.inbox import (
    KIND_RESEARCH_DONE,
    KIND_RESEARCH_FAILED,
    Candidate,
    InboxStore,
)
from topcoat_hub.models import InboxItem, Report

log = logging.getLogger(__name__)

SOURCE_REPORT = "report"
SOURCE_RUN = "block_run"
_WATCHERS: set["asyncio.Task[None]"] = set()


def report_ref(report_id: uuid.UUID | str, title: str) -> dict[str, Any]:
    """What a click on the notice opens: the document itself, not the list it stands in."""
    return {
        "module": "page.document",
        "props": {"kind": "report", "id": str(report_id), "title": title},
    }


async def _candidate(db: AsyncSession, user_id: uuid.UUID, run: LiveBlockRun) -> Candidate | None:
    """The notice of an ended run; ``None`` when there is nothing to tell."""
    result = run.result
    question = " ".join(str(run.inputs.get("question") or "").split())
    if run.stopped or result.status not in ("ok", "failed"):
        return None  # stopped by the person, or cut by a restart of the hub
    filed = result.filed[-1] if result.filed else getattr(run.engine.ports, "report_id", None)
    if filed is not None:
        report = await db.scalar(
            select(Report).where(Report.id == uuid.UUID(str(filed)), Report.user_id == user_id)
        )
        if report is None or report.read_at is not None:
            return None  # deleted, or the person has it open already
        return Candidate(
            KIND_RESEARCH_DONE,
            SOURCE_REPORT,
            str(report.id),
            report.title,
            application=research_profile.APPLICATION,
            ref=report_ref(report.id, report.title),
        )
    return Candidate(
        KIND_RESEARCH_FAILED,
        SOURCE_RUN,
        str(run.run_id),
        question,
        str(result.error or result.reason or ""),
        application=research_profile.APPLICATION,
        ref={"module": "page.research"},
    )


async def tell(
    sessionmaker: async_sessionmaker[AsyncSession], bus: Any, user_id: uuid.UUID, run: LiveBlockRun
) -> None:
    """Wait for the end of the run, then put the notice into the person's inbox."""
    if run.task is not None:
        await asyncio.wait({run.task})
    try:
        async with sessionmaker() as db:
            found = await _candidate(db, user_id, run)
            if found is None:
                return
            await InboxStore(db, user_id).add(found)
            await db.commit()
        bus.publish("inbox", {"_user": str(user_id)})
    except Exception:  # the report is filed either way
        log.exception("research: no notice for run %s", run.run_id)


def watch(
    sessionmaker: async_sessionmaker[AsyncSession], bus: Any, user_id: uuid.UUID, run: LiveBlockRun
) -> None:
    task = asyncio.ensure_future(tell(sessionmaker, bus, user_id, run))
    _WATCHERS.add(task)
    task.add_done_callback(_WATCHERS.discard)


async def settle(db: AsyncSession, user_id: uuid.UUID, report_id: uuid.UUID) -> None:
    """The person opened the report, by whatever way, or deleted it: its notice is read."""
    store = InboxStore(db, user_id)
    for item in await db.scalars(
        select(InboxItem).where(
            InboxItem.user_id == user_id,
            InboxItem.kind == KIND_RESEARCH_DONE,
            InboxItem.source_type == SOURCE_REPORT,
            InboxItem.source_ref == str(report_id),
            InboxItem.read_at.is_(None),
        )
    ):
        await store.open(item.id)
