"""Pending updates per node, and the research about one of them (D159).

The hub reads ``system.updates`` (read-only) from every connected node that has it switched on, on
a timer and on demand. Nothing is installed or refreshed.

A research starts only on a person's click. What it is told, and therefore what it can search for,
is the package name, the installed and the new version and the distribution release: the question is
built here from those four values after each has passed its own pattern (a node's answer is data,
never text for a model). The run gets the two web tools and nothing else, and every query still
passes the private-data guard of ``web_access``.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.agent_service import AgentService
from topcoat_hub.auth import CurrentUser
from topcoat_hub.config import Settings
from topcoat_hub.live import NodeSessions
from topcoat_hub.models import SYSTEM_ID, Node, NodeSystemUpdates, SystemUpdateResearch
from topcoat_hub.tools import Caller, ToolError, ToolService, enabled

log = logging.getLogger(__name__)

CAPABILITY = "system.updates"
RESEARCH_CAPABILITIES = ["web.search", "web.fetch"]
TICK_SECONDS = 60.0
MAX_PACKAGES = 500

_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.\-]{0,100}")
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+:~\-]{0,79}")
_DISTRO = re.compile(r"[A-Za-z]{1,30}( [0-9]{1,4}(\.[0-9]{1,4})?)?")

_QUESTION = {
    "de": (
        "Gibt es bekannte Fehler oder Probleme beim Update des Pakets {package} von Version "
        "{old} auf Version {new} unter {distro}? Suche nur mit Paketname, Versionsnummern und "
        "Distribution. Nenne zu jeder Quelle das Datum. Findest du nichts, schreibe "
        "„nichts gefunden“; das heißt nicht, dass das Update sicher ist."
    ),
    "en": (
        "Are there known bugs or problems with updating the package {package} from version {old} "
        "to version {new} on {distro}? Search only with the package name, the version numbers and "
        "the distribution. Give the date of every source. If you find nothing, say so; that does "
        "not mean the update is safe."
    ),
}


def _match(pattern: re.Pattern[str], value: Any) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _list(out: dict[str, Any], key: str) -> tuple[list[Any], bool, str | None]:
    """One section of the node's answer: its rows, whether it was cut, or why there are none."""
    sec = out.get(key)
    if not isinstance(sec, dict) or sec.get("ok") is not True:
        why = sec.get("error") if isinstance(sec, dict) else None
        return [], False, str(why or "could not be read")[:300]
    data = sec.get("data")
    rows: list[Any] = data if isinstance(data, list) else []
    return rows[:MAX_PACKAGES], bool(sec.get("truncated")) or len(rows) > MAX_PACKAGES, None


def clean(out: dict[str, Any]) -> dict[str, Any]:
    """The node's answer reduced to values of the expected shape; a bad row is dropped."""
    rows, truncated, packages_error = _list(out, "packages")
    packages = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = _match(_PACKAGE, row.get("name"))
        new, old = _match(_VERSION, row.get("version")), _match(_VERSION, row.get("from"))
        if name and new and old:
            packages.append({"name": name, "version": new, "old": old})
    held_rows, _, held_error = _list(out, "held")
    driver_rows, _, drivers_error = _list(out, "drivers")
    flag = out.get("reboot")
    reboot: dict[str, Any] = flag if isinstance(flag, dict) else {}
    return {
        "distro": _match(_DISTRO, out.get("distro")),
        "lists_updated_at": _timestamp(out.get("lists_updated_at")),
        "packages": packages,
        "truncated": truncated,
        "held": [h for h in held_rows if _match(_PACKAGE, h)],
        "drivers": [
            {"gpu": str(d.get("gpu"))[:100], "version": d["version"]}
            for d in driver_rows
            if isinstance(d, dict) and _match(_VERSION, d.get("version"))
        ],
        "reboot_required": reboot.get("required") is True,
        "errors": {
            k: v
            for k, v in (
                ("packages", packages_error),
                ("held", held_error),
                ("drivers", drivers_error),
            )
            if v
        },
    }


def _timestamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).astimezone(UTC).isoformat()
    except ValueError:
        return None


def question(package: dict[str, str], distro: str, language: str) -> str:
    return _QUESTION.get(language, _QUESTION["en"]).format(
        package=package["name"], old=package["old"], new=package["version"], distro=distro
    )


class SystemUpdateService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        tools: ToolService,
        sessions: NodeSessions,
        settings: Settings,
        publish: Callable[..., Any] | None = None,
    ) -> None:
        self.sm = sessionmaker
        self.tools = tools
        self.sessions = sessions
        self.settings = settings
        self.publish = publish
        self._task: asyncio.Task[None] | None = None

    async def collect(self, node_id: uuid.UUID) -> None:
        """Read one node now. A failed attempt keeps what the last good one brought."""
        data, error = None, None
        try:
            result = await self.tools.invoke(
                Caller(SYSTEM_ID, True, "inventory"), node_id, CAPABILITY, {}, quiet=True
            )
            if result.get("ok") and isinstance(result.get("output"), dict):
                data = clean(result["output"])
            else:
                error = str((result.get("error") or {}).get("message") or "failed")[:500]
        except ToolError as exc:
            error = exc.message[:500]
        now = datetime.now(UTC)
        async with self.sm() as db:
            if await db.get(Node, node_id) is None:
                return
            row = await db.get(NodeSystemUpdates, node_id)
            if row is None:
                row = NodeSystemUpdates(node_id=node_id)
                db.add(row)
            row.attempted_at, row.error = now, error
            if data is not None:
                row.data, row.collected_at = data, now
            await db.commit()
        if self.publish is not None:
            self.publish("system_updates", {"node_id": str(node_id)})

    async def collect_due(self) -> int:
        interval = self.settings.system_updates_interval_seconds
        now = datetime.now(UTC)
        async with self.sm() as db:
            nodes = list((await db.scalars(select(Node))).all())
            rows = {r.node_id: r for r in await db.scalars(select(NodeSystemUpdates))}
        due = [
            n.id
            for n in nodes
            if self.sessions.get(n.id) is not None
            and CAPABILITY in enabled(n.config or {})
            and (
                (row := rows.get(n.id)) is None
                or row.attempted_at is None
                or (now - row.attempted_at).total_seconds() >= interval
            )
        ]
        for node_id in due:  # one after the other: nothing here is urgent
            try:
                await self.collect(node_id)
            except Exception:
                log.exception("system updates: reading node %s failed", node_id)
        return len(due)

    def start(self) -> None:
        """Read on a timer, unless the interval is 0 (only on demand)."""
        if self.settings.system_updates_interval_seconds > 0:
            self._task = asyncio.create_task(self._scheduler())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _scheduler(self) -> None:
        while True:  # until stop() cancels it
            try:
                await self.collect_due()
            except Exception:
                log.exception("system updates: the periodic read failed")
            await asyncio.sleep(TICK_SECONDS)

    async def view(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        """Every node that has the capability switched on or has answered before, with this
        person's researches."""
        async with self.sm() as db:
            nodes = list((await db.scalars(select(Node).order_by(Node.name))).all())
            rows = {r.node_id: r for r in await db.scalars(select(NodeSystemUpdates))}
            research = (
                await db.scalars(
                    select(SystemUpdateResearch)
                    .where(SystemUpdateResearch.user_id == user_id)
                    .order_by(SystemUpdateResearch.id)
                )
            ).all()
        latest = {(r.node_id, r.package, r.version): str(r.task_id) for r in research}
        out = []
        for node in nodes:
            row = rows.get(node.id)
            on = CAPABILITY in enabled(node.config or {})
            if not on and row is None:
                continue
            data = (row.data if row else None) or {}
            out.append(
                {
                    "node_id": str(node.id),
                    "node": node.name,
                    "online": self.sessions.get(node.id) is not None,
                    "enabled": on,
                    "collected_at": row.collected_at.isoformat()
                    if row and row.collected_at
                    else None,
                    "error": row.error if row else None,
                    "distro": data.get("distro"),
                    "lists_updated_at": data.get("lists_updated_at"),
                    "reboot_required": data.get("reboot_required", False),
                    "truncated": data.get("truncated", False),
                    "held": data.get("held", []),
                    "drivers": data.get("drivers", []),
                    "section_errors": data.get("errors", {}),
                    "packages": [
                        {**p, "research_task_id": latest.get((node.id, p["name"], p["version"]))}
                        for p in data.get("packages", [])
                    ],
                }
            )
        return out

    async def research(
        self,
        agents: AgentService,
        user: CurrentUser,
        node_id: uuid.UUID,
        package: str,
        language: str,
    ) -> uuid.UUID | None:
        """Start a research about one pending update of a node; None when the node has no such
        update or its answer names no distribution. Raises ``AgentError`` when no run can start."""
        async with self.sm() as db:
            row = await db.get(NodeSystemUpdates, node_id)
        data = (row.data if row else None) or {}
        found = next((p for p in data.get("packages", []) if p["name"] == package), None)
        if found is None or not data.get("distro"):
            return None
        task = await agents.start(
            user,
            question(found, data["distro"], language),
            None,
            application="research",
            capabilities=RESEARCH_CAPABILITIES,
        )
        async with self.sm() as db:
            db.add(
                SystemUpdateResearch(
                    user_id=user.uuid,
                    node_id=node_id,
                    package=found["name"],
                    version=found["version"],
                    task_id=task.id,
                )
            )
            await db.commit()
        return task.id
