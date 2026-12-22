"""Reading the sources of the infrastructure map and keeping their last good answer (D154).

Rules of the inventory (D45): a read that failed changes nothing but the note that it failed, and
every part says how old it is. There is no timer: the page asks for a read while someone looks."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import infra_map, machines
from topcoat_hub.chat_store import get_hub_setting, set_hub_setting
from topcoat_hub.live import NodeSessions
from topcoat_hub.models import SYSTEM_ID, Node, NodeInventory
from topcoat_hub.tools import Caller, ToolError, ToolService, enabled, offered
from topcoat_hub.wake import wake_addresses

log = logging.getLogger(__name__)

SETTING_KEY = "infra_map_reads"
# part -> capability, and the inputs to try: a long client list may not fit one answer of a node
PARTS: dict[str, tuple[str, tuple[dict[str, Any], ...]]] = {
    "topology": ("omada.topology", ({},)),
    "devices": ("omada.devices", ({"limit": 200},)),
    "clients": ("omada.clients", ({"limit": 200}, {"limit": 80})),
}
READ_COOLDOWN_SECONDS = 20.0
STALE_AFTER_SECONDS = 600


def utcnow() -> datetime:
    return datetime.now(UTC)


class InfraMapService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        tools: ToolService,
        sessions: NodeSessions,
    ) -> None:
        self.sm = sessionmaker
        self.tools = tools
        self.sessions = sessions
        self._lock = asyncio.Lock()
        self._read_at: datetime | None = None

    async def refresh(self) -> None:
        """Read every connected source now; a second request inside the cooldown reads nothing."""
        async with self._lock:
            now = utcnow()
            if self._read_at and (now - self._read_at).total_seconds() < READ_COOLDOWN_SECONDS:
                return
            async with self.sm() as db:
                rows = await self._sources(db)
                stored = await self._stored(db)
            jobs = [
                (str(node.id), part)
                for node, _ in rows
                if self.sessions.is_connected(node.id)
                for part in PARTS
                if PARTS[part][0] in enabled(node.config or {})
            ]
            results = await asyncio.gather(*(self._read(uuid.UUID(n), p) for n, p in jobs))
            kept = {str(node.id): stored.get(str(node.id), {}) for node, _ in rows}
            for (node_id, part), (output, error) in zip(jobs, results, strict=True):
                entry = {**kept[node_id].get(part, {}), "error": error}
                if output is not None:
                    entry |= {"output": output, "read_at": utcnow().isoformat()}
                kept[node_id] = {**kept[node_id], part: entry}
            async with self.sm() as db:
                await set_hub_setting(db, SETTING_KEY, kept or None)
                await db.commit()
            self._read_at = utcnow()

    async def _read(self, node_id: uuid.UUID, part: str) -> tuple[dict[str, Any] | None, str]:
        capability, inputs = PARTS[part]
        caller, error = Caller(SYSTEM_ID, True, "infra_map"), "failed"
        for body in inputs:
            try:
                result = await self.tools.invoke(caller, node_id, capability, body, quiet=True)
            except ToolError as exc:
                return None, exc.message[:300]
            output = result.get("output")
            if result.get("ok") and isinstance(output, dict):
                return output, ""
            error = str((result.get("error") or {}).get("message") or "failed")[:300]
        log.warning("infra map: %s on node %s failed: %s", capability, node_id, error)
        return None, error

    async def _stored(self, db: AsyncSession) -> dict[str, Any]:
        value = await get_hub_setting(db, SETTING_KEY)
        return value if isinstance(value, dict) else {}

    async def _sources(self, db: AsyncSession) -> list[tuple[Node, dict[str, Any]]]:
        """The nodes that offer the Omada connector, with what their build offers."""
        rows = (
            await db.execute(
                select(Node, NodeInventory.inventory)
                .join(NodeInventory, NodeInventory.node_id == Node.id)
                .order_by(Node.name)
            )
        ).all()
        found = [(node, offered(inventory)) for node, inventory in rows]
        return [(node, off) for node, off in found if PARTS["clients"][0] in off]

    def _part(self, node: Node, off: dict[str, Any], part: str, kept: Any) -> dict[str, Any]:
        capability = PARTS[part][0]
        entry = kept if isinstance(kept, dict) else {}
        read_at, error = entry.get("read_at"), entry.get("error") or None
        age = int((utcnow() - datetime.fromisoformat(read_at)).total_seconds()) if read_at else None
        if capability not in off:
            state = "not_offered"  # an older node build
        elif capability not in enabled(node.config or {}):
            state = "switched_off"
        elif not self.sessions.is_connected(node.id):
            state = "offline"
        elif error:
            state = "failed"
        elif age is None:
            state = "never"
        else:
            state = "stale" if age > STALE_AFTER_SECONDS else "ok"
        output = entry.get("output") or {}
        return {
            "node": node.name,
            "part": part,
            "capability": capability,
            "state": state,
            "error": error if state == "failed" else None,
            "read_at": read_at,
            "age_seconds": age,
            "truncated": output.get("truncated") is True,
            "notes": [str(n)[:300] for n in output.get("notes") or []][:20],
        }

    async def view(self) -> dict[str, Any]:
        async with self.sm() as db:
            sources = await self._sources(db)
            stored = await self._stored(db)
            mapping = machines.load(await get_hub_setting(db, machines.SETTING_KEY))
            rows = (
                await db.execute(
                    select(Node.id, Node.name, NodeInventory.inventory)
                    .outerjoin(NodeInventory, NodeInventory.node_id == Node.id)
                    .order_by(Node.name)
                )
            ).all()
        facts = [
            infra_map.NodeFacts(name, self.sessions.is_connected(node_id), wake_addresses(inv))
            for node_id, name, inv in rows
        ]
        reads, parts = [], []
        for node, off in sources:
            kept = stored.get(str(node.id)) or {}
            reads.append({p: (kept.get(p) or {}).get("output") for p in PARTS})
            parts += [self._part(node, off, p, kept.get(p)) for p in PARTS]
        built = infra_map.build(reads, machines.view(mapping, [f.name for f in facts]), facts)
        return {**built, "sources": parts}
