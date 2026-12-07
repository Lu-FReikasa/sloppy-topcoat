"""The model downloads of the nodes, for the Verwaltung agent (D134 S2): ``models.downloads``.

A virtual tool of the hub, like ``inventory.list``: it asks no node. It reads the
``download_progress`` events the nodes sent (``node_events``) and gives the latest state of each
download per node, model and kind: status, done and total, speed, time left, how old the last
report is, and ``stalled`` when a running download has not reported for a while (the node reports
about every 2 s while it runs).

Admins only: a download is node-wide, and stopping one is a node action only an admin confirms
(D134 section 8.1). The cancel itself is a ``node_action`` proposal (``node_actions.py``); this
tool is its ground: a download a card stops must have been shown here in the same run.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.models import Node, NodeEvent
from topcoat_hub.node_actions import DOWNLOADS
from topcoat_hub.tools import Caller, ToolError

MODELS_NODE = "models"
MODELS_NODE_ID = uuid.UUID("00000000-0000-4000-8000-00000000a0d7")
CAPABILITY = DOWNLOADS
EVENT = "download_progress"
DOWNLOAD_ACTIONS = frozenset({"models.download", "models.cancel_download"})
STATUSES = ("running", "done", "failed", "cancelled")
# how far back the tool looks: a download that ended longer ago is history, not a download
WINDOW = timedelta(hours=24)
# the node reports about every 2 s while a download runs; a minute and a half without a report is
# a stall the node itself should have caught (60 s without a byte), or a node that went away
STALL_SECONDS = 90
EVENTS_PER_NODE = 500
MB = 1024 * 1024

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "node": {
            "type": "string",
            "maxLength": 63,
            "description": "only this node (its name); default: every node",
        },
        "include_ended": {
            "type": "boolean",
            "description": "also the downloads that ended (done, failed, cancelled) in the last "
            "24 hours; default false: only the running ones",
        },
    },
}
DESCRIPTION = (
    "The model downloads of the nodes, from what the nodes reported (read only, it asks no node): "
    "per node, model and kind the status, MB done of the total, the speed, the time left, how many "
    "seconds ago the node last reported, and stalled=true when a running download has not "
    "reported for a while. Use it for 'is my download running', 'why is it slow', 'how long "
    "still'. A running download can be stopped only by the person's click on a proposal of "
    "models.cancel_download on that node (the node keeps the part already loaded, a later "
    "download of the same file goes on from there); propose it with the model and kind shown here."
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def tool() -> dict[str, Any]:
    return {
        "node_id": str(MODELS_NODE_ID),
        "node": MODELS_NODE,
        "capability": CAPABILITY,
        "description": DESCRIPTION,
        "input_schema": SCHEMA,
    }


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _mb(value: float | None) -> float | None:
    return None if value is None else round(value / MB, 1)


def latest(events: list[NodeEvent]) -> dict[tuple[str, str], NodeEvent]:
    """The newest ``download_progress`` per (model, kind) of one node's events, newest first in."""
    seen: dict[tuple[str, str], NodeEvent] = {}
    for e in events:
        data = e.data if isinstance(e.data, dict) else {}
        model, status = data.get("model"), data.get("status")
        kind = data.get("kind") or "model"
        if not isinstance(model, str) or not model or status not in STATUSES:
            continue
        seen.setdefault((model, str(kind)), e)
    return seen


def row(node: str, e: NodeEvent, now: datetime) -> dict[str, Any]:
    """One download as the agent reads it."""
    data = e.data
    status = str(data.get("status"))
    done, total = _num(data.get("downloaded_bytes")), _num(data.get("total_bytes"))
    speed = _num(data.get("bytes_per_second"))
    at = e.received_at or e.ts
    age = max(0, int((now - at).total_seconds())) if at else None
    out: dict[str, Any] = {
        "node": node,
        "model": data.get("model"),
        "kind": data.get("kind") or "model",
        "status": status,
        "done_mb": _mb(done),
        "total_mb": _mb(total),
    }
    if done is not None and total:
        out["percent"] = round(100 * done / total, 1)
    if status == "running":
        if speed is not None:
            out["mb_per_second"] = round(speed / MB, 2)
            if speed > 0 and done is not None and total:
                out["seconds_left"] = int(max(0.0, total - done) / speed)
        out["stalled"] = age is not None and age > STALL_SECONDS
    if isinstance(data.get("error"), str) and data["error"]:
        out["error"] = data["error"][:300]
    out["last_report_seconds_ago"] = age
    return out


class DownloadsService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.sessionmaker = sessionmaker

    async def offer(self, caller: Caller) -> list[dict[str, Any]]:
        """For an admin, while at least one node may download models (or stop a download)."""
        if not caller.admin:
            return []
        async with self.sessionmaker() as db:
            configs = (await db.scalars(select(Node.config))).all()
        downloads = any(
            isinstance(c, dict) and DOWNLOAD_ACTIONS & set(c.get("allowed_actions") or [])
            for c in configs
        )
        return [tool()] if downloads else []

    async def rows(
        self, node_filter: str | None = None, include_ended: bool = False
    ) -> list[dict[str, Any]]:
        """Every download of the last day (running ones only unless ``include_ended``)."""
        now = utcnow()
        out: list[dict[str, Any]] = []
        async with self.sessionmaker() as db:
            nodes = (await db.scalars(select(Node).order_by(Node.name))).all()
            for node in nodes:
                if node_filter and node.name.lower() != node_filter.strip().lower():
                    continue
                events = (
                    await db.scalars(
                        select(NodeEvent)
                        .where(
                            NodeEvent.node_id == node.id,
                            NodeEvent.kind == EVENT,
                            NodeEvent.received_at > now - WINDOW,
                        )
                        .order_by(NodeEvent.id.desc())
                        .limit(EVENTS_PER_NODE)
                    )
                ).all()
                for e in latest(list(events)).values():
                    r = row(node.name, e, now)
                    if include_ended or r["status"] == "running":
                        out.append(r)
        return out

    async def running(self, node_id: uuid.UUID, model: str, kind: str) -> bool:
        """Whether the node's newest report of this download says it runs (the click's re-check)."""
        async with self.sessionmaker() as db:
            events = (
                await db.scalars(
                    select(NodeEvent)
                    .where(
                        NodeEvent.node_id == node_id,
                        NodeEvent.kind == EVENT,
                        NodeEvent.received_at > utcnow() - WINDOW,
                    )
                    .order_by(NodeEvent.id.desc())
                    .limit(EVENTS_PER_NODE)
                )
            ).all()
        e = latest(list(events)).get((model, kind))
        return e is not None and e.data.get("status") == "running"

    async def run_tool(self, caller: Caller, tool_input: dict[str, Any]) -> dict[str, Any]:
        if not caller.admin:
            raise ToolError(403, "admin_only", "only an admin sees the downloads of the nodes")
        unknown = set(tool_input) - set(SCHEMA["properties"])
        if unknown:
            raise ToolError(
                422,
                "invalid_input",
                f"unknown input: {', '.join(sorted(unknown))}; remove it. {CAPABILITY} takes "
                f"only: {', '.join(SCHEMA['properties'])}",
            )
        node = tool_input.get("node")
        ended = tool_input.get("include_ended", False)
        if node is not None and (not isinstance(node, str) or len(node) > 63):
            raise ToolError(422, "invalid_input", "node must be a node's name")
        if not isinstance(ended, bool):
            raise ToolError(422, "invalid_input", "include_ended must be true or false")
        rows = await self.rows(node, ended)
        out: dict[str, Any] = {"downloads": rows, "count": len(rows)}
        if not rows:
            out["note"] = (
                "no download "
                + ("reported in the last 24 hours" if ended else "is running")
                + (f" on {node}" if node else "")
            )
        return {"ok": True, "output": out, "at": utcnow().isoformat(), "bytes": len(str(out))}
