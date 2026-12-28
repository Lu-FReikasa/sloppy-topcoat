"""Old rows leave the tables that only ever grow (consolidation step 7).

These tables grow with every heartbeat and every call and nothing read them after a while:

* ``node_events`` -- what the nodes reported (a model loaded, a game seen):
  ``retention_node_events_days`` (90) after the hub received it;
* ``tool_calls`` -- the audit log of every capability call (D15, D29):
  ``retention_tool_calls_days`` (365) after the call. This is the record of what the assistant
  looked at, so it is kept for a year; an admin who needs it longer sets the number higher
  (0 = keep for ever);
* ``node_benchmarks`` -- every llama-bench run a node reported: ``retention_node_benchmarks_days``
  (365) after the run, but the newest one with a speed per node and model always stays (the
  gateway's estimates read it, #607);
* ``lab_digests`` -- the scheduled lab digest of each person (D133): ``retention_lab_digests_days``
  (30) after the run; a finding that led to a proposal keeps its evidence in the proposal's rows;
* ``block_steps`` -- what each step of a block program asked its model and got back:
  ``retention_block_steps_days`` (30) after the call.

Rows are deleted in batches so that one run never holds a lock for long. The chats, notes, tasks and
their steps are the person's data and are not touched here."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.config import Settings
from topcoat_hub.models import BlockStep, LabDigest, NodeBenchmark, NodeEvent, ToolCall

log = logging.getLogger(__name__)

BATCH = 5000


class Retention:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self.sessionmaker = sessionmaker
        self.settings = settings

    async def prune(self, now: datetime | None = None) -> dict[str, int]:
        """Delete what is older than the retention; returns how many rows went, per table."""
        now = now or datetime.now(UTC)
        gone = {"node_events": 0, "tool_calls": 0, "node_benchmarks": 0}
        days = self.settings.retention_node_events_days
        if days > 0:
            gone["node_events"] = await self._delete(
                NodeEvent, NodeEvent.id, NodeEvent.received_at, now - timedelta(days=days)
            )
        days = self.settings.retention_tool_calls_days
        if days > 0:
            gone["tool_calls"] = await self._delete(
                ToolCall, ToolCall.id, ToolCall.created_at, now - timedelta(days=days)
            )
        days = self.settings.retention_node_benchmarks_days
        if days > 0:
            # the rows the gateway reads (gateway.newest_benchmarks) stay, however old
            newest = (
                select(NodeBenchmark.id)
                .where(NodeBenchmark.tg_tps > 0)
                .ext(distinct_on(NodeBenchmark.node_id, NodeBenchmark.model))
                .order_by(
                    NodeBenchmark.node_id,
                    NodeBenchmark.model,
                    NodeBenchmark.ts.desc(),
                    NodeBenchmark.id.desc(),
                )
            )
            gone["node_benchmarks"] = await self._delete(
                NodeBenchmark,
                NodeBenchmark.id,
                NodeBenchmark.ts,
                now - timedelta(days=days),
                NodeBenchmark.id.not_in(newest),
            )
        days = self.settings.retention_lab_digests_days
        if days > 0:
            gone["lab_digests"] = await self._delete(
                LabDigest, LabDigest.id, LabDigest.run_at, now - timedelta(days=days)
            )
        days = self.settings.retention_block_steps_days
        if days > 0:
            gone["block_steps"] = await self._delete(
                BlockStep, BlockStep.id, BlockStep.created_at, now - timedelta(days=days)
            )
        if any(gone.values()):
            log.info("retention: removed %s", ", ".join(f"{n} {t}" for t, n in gone.items() if n))
        return gone

    async def _delete(
        self,
        model: type,
        key: object,
        when: object,
        before: datetime,
        keep: ColumnElement[bool] | None = None,
    ) -> int:
        """Delete the rows of ``model`` older than ``before``, in batches; ``keep``: a condition the
        deleted rows must also meet (the rows it is false for stay)."""
        total = 0
        while True:
            async with self.sessionmaker() as db:
                ids = (
                    await db.scalars(
                        select(key)  # type: ignore[call-overload]
                        .where(when < before, *([] if keep is None else [keep]))
                        .order_by(key)
                        .limit(BATCH)
                    )
                ).all()
                if not ids:
                    return total
                await db.execute(delete(model).where(key.in_(ids)))  # type: ignore[attr-defined]
                await db.commit()
            total += len(ids)
            if len(ids) < BATCH:
                return total

    async def scheduler(self) -> None:
        """Once at start (a little later, the hub has other work then) and then every tick."""
        await asyncio.sleep(min(300.0, self.settings.retention_tick_seconds))
        while True:
            try:
                await self.prune()
            except Exception:
                log.exception("retention: pruning failed")
            await asyncio.sleep(self.settings.retention_tick_seconds)
