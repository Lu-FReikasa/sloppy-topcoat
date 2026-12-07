"""The scheduled lab digest (ARCHITECTURE D133 stage 2): every hour while nobody chats and once at
night the hub reads each node's ``logs.digest``, ``health.check`` and ``kuma.monitors`` once, with
no model, and files a digest per person whose grants cover them.

* **One call per node and section, one audit row per person.** A section is read with the first
  reader's grants; every other person whose grant covers it at run time gets their own copy of the
  ``tool_calls`` row (``via = "digest"``), so a person's ``tool_call_ids`` point only at their own
  rows (D20). A person whose grant does not cover a section does not get that section.
* **The window** of a node starts where its previous run that read it ended (an offline or failed
  run does not move it), at most :data:`MAX_WINDOW` back.
* **Offline nodes** are listed as ``offline``; the run does not wait for them.
* **Reading.** :class:`LabDigestStore` reads one person's rows and checks the grants again on every
  read: a section of a node the person may no longer read is not shown.

The scan over people and nodes is the scheduler's one unscoped query (like ``project_tick``); every
call after it runs with that person's grants. Findings, rules and the inbox item are stage 3."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.background import current
from topcoat_hub.config import Settings
from topcoat_hub.memory_care_service import night_boundary
from topcoat_hub.models import CapabilityGrant, LabDigest, Node, NodeInventory, ToolCall, User
from topcoat_hub.tools import ACTION, Caller, ToolError, ToolService, granted, offered

log = logging.getLogger(__name__)

TASK = "lab_digest"
VIA = "digest"
# section -> the capability that fills it (D133 §4; ``network`` joins with Omada in round 2)
SECTIONS: dict[str, str] = {
    "logs": "logs.digest",
    "health": "health.check",
    "monitors": "kuma.monitors",
}
MAX_WINDOW = timedelta(hours=24)
# the sections that read a window of time (monitors are the state now)
WINDOWED = ("logs", "health")


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Reader:
    """A person the run reads for: their id, whether they are an admin, their grants per node."""

    user_id: uuid.UUID
    admin: bool
    grants: dict[uuid.UUID, set[str]]

    def caller(self) -> Caller:
        return Caller(self.user_id, self.admin, VIA)

    def may(self, node_id: uuid.UUID, capability: str) -> bool:
        return granted(self.caller(), self.grants.get(node_id, set()), capability)


def callable_on(config: dict[str, Any], inventory: dict[str, Any] | None, capability: str) -> bool:
    """Does this node take the call at all: capability calls allowed, the capability switched on
    and offered. A node that does not is skipped without an audit row (nothing was asked)."""
    return (
        ACTION in (config or {}).get("allowed_actions", [])
        and capability in (config or {}).get("capabilities", [])
        and capability in offered(inventory)
    )


def tool_input(capability: str, start: datetime, end: datetime) -> dict[str, Any]:
    """What a section asks for: the window since the previous run."""
    if capability == "logs.digest":
        return {"since": _rfc3339(start), "until": _rfc3339(end)}
    if capability == "health.check":
        # a duration, so its problem lines read "in the last 65m"
        return {"since": f"{max(1, int((end - start).total_seconds() // 60))}m"}
    return {}


def _rfc3339(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def readers_of(db: AsyncSession) -> list[Reader]:
    """Everyone whose digest is on, with their grants (the scheduler's unscoped scan)."""
    people = (
        await db.execute(select(User.id, User.role).where(User.lab_digest_off.is_(False)))
    ).all()
    if not people:
        return []
    ids = [uid for uid, _ in people]
    grants: dict[uuid.UUID, dict[uuid.UUID, set[str]]] = {uid: {} for uid in ids}
    rows = await db.execute(
        select(CapabilityGrant.user_id, CapabilityGrant.node_id, CapabilityGrant.capability).where(
            CapabilityGrant.user_id.in_(ids)
        )
    )
    for uid, nid, cap in rows.all():
        grants[uid].setdefault(nid, set()).add(cap)
    return [Reader(uid, role == "admin", grants[uid]) for uid, role in people]


class LabDigests:
    """The scheduled run and its tick."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        tools: ToolService,
        connected: Callable[[uuid.UUID], bool],
        settings: Settings,
        idle: Callable[[], bool] = lambda: True,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.tools = tools
        self.connected = connected
        self.settings = settings
        self.idle = idle  # nobody chatted a moment ago
        self._last: datetime | None = None
        self._loaded = False
        self._lock = asyncio.Lock()

    async def scheduler(self) -> None:
        interval = self.settings.lab_digest_tick_seconds
        while True:
            await asyncio.sleep(interval)
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("lab digest tick failed")

    async def tick(self, now: datetime | None = None) -> int:
        """One look: a run when the night hour passed since the last one, or the idle interval is
        up, and nobody chats. Returns the rows written (0 = no run or nothing to read)."""
        bg = current(self, TASK)
        if not bg.on or not bg.step("collect").on or not self.idle():
            return 0
        now = now or utcnow()
        if await self.due(now) is None:
            return 0
        return await self.run(now)

    async def due(self, now: datetime) -> str | None:
        if not self._loaded:
            async with self.sessionmaker() as db:
                self._last = await db.scalar(select(func.max(LabDigest.run_at)))
            self._loaded = True
        bg = current(self, TASK)
        boundary = night_boundary(now, bg.hour) if bg.hour >= 0 else None
        if boundary is not None and (self._last is None or self._last < boundary):
            return "nightly"
        if bg.every_hours > 0 and (
            self._last is None or now - self._last >= timedelta(hours=bg.every_hours)
        ):
            return "idle"
        return None

    async def run(self, now: datetime | None = None) -> int:
        """One run over every node; the rows written. A second run while one is going does
        nothing."""
        if self._lock.locked():
            return 0
        async with self._lock:
            now = now or utcnow()
            self._last, self._loaded = now, True
            async with self.sessionmaker() as db:
                readers = await readers_of(db)
                nodes = (
                    await db.execute(
                        select(Node, NodeInventory.inventory).outerjoin(
                            NodeInventory, NodeInventory.node_id == Node.id
                        )
                    )
                ).all()
                # only a run that read the node moves the window on: an offline or failed run
                # leaves its time to the next run (the logs of an outage are the interesting ones)
                read = or_(*(LabDigest.sections[s]["status"].astext == "ok" for s in WINDOWED))
                ends = dict(
                    (
                        await db.execute(
                            select(LabDigest.node_id, func.max(LabDigest.window_end))
                            .where(read)
                            .group_by(LabDigest.node_id)
                        )
                    ).all()
                )
            if not readers:
                return 0
            written = 0
            for node, inventory in nodes:
                try:
                    written += await self._node(node, inventory, readers, ends.get(node.id), now)
                except Exception:
                    log.exception("lab digest: node %s failed", node.name)
            return written

    async def _node(
        self,
        node: Node,
        inventory: dict[str, Any] | None,
        readers: list[Reader],
        previous_end: datetime | None,
        now: datetime,
    ) -> int:
        start = max(previous_end or now - MAX_WINDOW, now - MAX_WINDOW)
        per_section: dict[str, list[Reader]] = {}
        for section, cap in SECTIONS.items():
            if not callable_on(node.config, inventory, cap):
                continue
            who = [r for r in readers if r.may(node.id, cap)]
            if who:
                per_section[section] = who
        if not per_section:
            return 0
        online = self.connected(node.id)
        sections: dict[uuid.UUID, dict[str, Any]] = {}
        calls: dict[uuid.UUID, list[int]] = {}
        for section, who in per_section.items():
            cap = SECTIONS[section]
            if not online:
                for r in who:
                    sections.setdefault(r.user_id, {})[section] = {"status": "offline"}
                continue
            body, call_id, failure = await self._call(who[0], node.id, cap, start, now)
            ids = {who[0].user_id: call_id} if call_id is not None else {}
            ids.update(await self._copy_audit(call_id, failure, who[1:], node, cap, start, now))
            for r in who:
                sections.setdefault(r.user_id, {})[section] = body
                if ids.get(r.user_id) is not None:
                    calls.setdefault(r.user_id, []).append(ids[r.user_id])
        async with self.sessionmaker() as db:
            for uid, secs in sections.items():
                db.add(
                    LabDigest(
                        user_id=uid,
                        node_id=node.id,
                        node=node.name,
                        run_at=now,
                        window_start=start,
                        window_end=now,
                        sections=secs,
                        findings=[],
                        tool_call_ids=calls.get(uid, []),
                    )
                )
            await db.commit()
        return len(sections)

    async def _call(
        self, reader: Reader, node_id: uuid.UUID, cap: str, start: datetime, end: datetime
    ) -> tuple[dict[str, Any], int | None, tuple[str, str] | None]:
        """One section read: its body, the first reader's audit row, and (code, message) when it
        failed in a way that left no row id to copy."""
        try:
            res = await self.tools.invoke(
                reader.caller(), node_id, cap, tool_input(cap, start, end)
            )
        except ToolError as exc:
            status = "offline" if exc.code == "node_offline" else "unavailable"
            return {"status": status, "reason": exc.code}, None, (exc.code, exc.message)
        if not res.get("ok"):
            code = (res.get("error") or {}).get("code") or "error"
            return {"status": "unavailable", "reason": code}, res.get("call_id"), None
        return {"status": "ok", "data": res.get("output")}, res.get("call_id"), None

    async def _copy_audit(
        self,
        call_id: int | None,
        failure: tuple[str, str] | None,
        others: list[Reader],
        node: Node,
        cap: str,
        start: datetime,
        end: datetime,
    ) -> dict[uuid.UUID, int]:
        """The audit row of a shared call, once per other person who reads it (D133 §4)."""
        if not others or (call_id is None and failure is None):
            return {}
        async with self.sessionmaker() as db:
            first = await db.get(ToolCall, call_id) if call_id is not None else None
            rows: dict[uuid.UUID, ToolCall] = {}
            for r in others:
                if first is not None:
                    row = ToolCall(
                        user_id=r.user_id,
                        node_id=first.node_id,
                        node_name=first.node_name,
                        capability=first.capability,
                        input=first.input,
                        via=VIA,
                        ok=first.ok,
                        code=first.code,
                        error=first.error,
                        output_bytes=first.output_bytes,
                        output_excerpt=first.output_excerpt,
                        duration_ms=first.duration_ms,
                    )
                else:
                    code, message = failure or ("error", "")
                    row = ToolCall(
                        user_id=r.user_id,
                        node_id=node.id,
                        node_name=node.name,
                        capability=cap,
                        input=tool_input(cap, start, end),
                        via=VIA,
                        ok=False,
                        code=code,
                        error=message,
                    )
                db.add(row)
                rows[r.user_id] = row
            await db.flush()
            ids = {uid: row.id for uid, row in rows.items()}
            await db.commit()
        return ids


class LabDigestStore:
    """One person's digests (D20: every query filtered by ``user_id``)."""

    def __init__(self, db: AsyncSession, user_id: uuid.UUID, admin: bool = False) -> None:
        self.db = db
        self.user_id = user_id
        self.admin = admin

    async def _reader(self) -> Reader:
        rows = await self.db.execute(
            select(CapabilityGrant.node_id, CapabilityGrant.capability).where(
                CapabilityGrant.user_id == self.user_id
            )
        )
        grants: dict[uuid.UUID, set[str]] = {}
        for nid, cap in rows.all():
            grants.setdefault(nid, set()).add(cap)
        return Reader(self.user_id, self.admin, grants)

    async def newest(
        self,
        node: str | None = None,
        since: datetime | None = None,
        limit: int = 20,
        scope: set[tuple[uuid.UUID, str]] | None = None,
    ) -> list[LabDigest]:
        """The newest digest per node (or every run of one node since ``since``), newest first,
        with the sections the person may still read; a row with none left is not shown.
        ``scope``: a chat's (node, capability) pairs; a section outside them is not shown either
        (the person narrowed the chat to some machines or tool groups)."""
        q = select(LabDigest).where(LabDigest.user_id == self.user_id)
        if node:
            q = q.where(LabDigest.node == node)
        if since is not None:
            q = q.where(LabDigest.run_at >= since)
        rows = list(await self.db.scalars(q.order_by(LabDigest.run_at.desc()).limit(200)))
        if not node and since is None:
            seen: set[str] = set()
            latest = []
            for row in rows:
                if row.node not in seen:
                    seen.add(row.node)
                    latest.append(row)
            rows = latest
        reader = await self._reader()
        out: list[LabDigest] = []
        for row in rows:
            if row.node_id is None:
                continue  # the node is gone: nobody may read it any more
            keep = {
                k: v
                for k, v in (row.sections or {}).items()
                if k in SECTIONS
                and reader.may(row.node_id, SECTIONS[k])
                and (scope is None or (row.node_id, SECTIONS[k]) in scope)
            }
            if not keep:
                continue
            self.db.expunge(row)  # shown with fewer sections, never written back
            row.sections = keep
            out.append(row)
            if len(out) >= limit:
                break
        return out
