"""One-off folder releases (ARCHITECTURE D137, build step 3: the hub).

The agent may ask, with a reason, to read a folder of a node that no lasting read root covers (a
game's own log folder). It cannot release it: it proposes a ``folder_release`` (``files.release``
on the card), and only the person's click on that card creates a release (D15, D83). A release is
read-only (``files.list``, ``files.read``, ``files.search``), for one task, until it expires (30
minutes, at most 2 hours) or its task ends, within caps the card shows (200 reads, 20 MB).

- **Which task.** The card comes at the end of the run that asked; the click binds the release to
  the conversation of that run. The first task of that conversation that reads inside the folder
  is bound to it (``task_id``) and no other task may read under it; another task needs a new card.
- **Where it goes.** The hub adds the live releases of a node to the config it sends
  (``tools.temp_read_roots``); they are never part of the stored config, and an admin's config
  cannot carry them. The node keeps its own expiry (never past 2 h after it saw the release),
  counts the caps itself and checks the deny list on every read
  (``node/internal/tools/release.go``).
- **What it refuses here.** A path the hub can tell is wrong: not a plain drive-letter path, a drive
  root, the Windows folder or the profiles folder (step 4 reads profile folders through the desktop
  helper), and every name of ``proto/files/release-deny.json``. The node checks again, on the
  resolved path, with what only it knows (the real Windows and profiles folders, the drive type).
- **The mark.** A task that read under a release carries D131's no-network mark from that call on
  (``screen_reads.mark_task``): what it read may be private.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path, PureWindowsPath
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.config import REPO_ROOT
from topcoat_hub.desktop_guide import local_path_ok
from topcoat_hub.models import AgentTask, FolderRelease, Node, Order, ProjectNode

log = logging.getLogger(__name__)

FOLDER_RELEASE = "folder_release"  # the proposal kind
CAPABILITY = "files.release"  # the name the card and the model use
READS = ("files.list", "files.read", "files.search")
# asks the node before a card whether it would take the folder (``check_release``, D137)
CHECK_CAPABILITY = "files.list"
MINUTES = 30
MAX_MINUTES = 120  # the node ends a release 2 h after it saw it, whatever the hub says
MAX_READS = 200
MAX_BYTES = 20 << 20
MAX_LIVE_PER_NODE = 20  # config.tools.temp_read_roots holds at most 20
SWEEP_SECONDS = 30
MAX_REASON = 300
ENDED_TASK = ("done", "failed", "canceled", "cancelled", "interrupted", "expired")

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["path"],
    "properties": {
        "path": {
            "type": "string",
            "minLength": 4,
            "maxLength": 260,
            "description": "the folder as a full drive-letter path, e.g. "
            "D:\\SteamLibrary\\steamapps\\common\\<game>\\logs (not a drive root, not the Windows "
            "folder, not a user profile)",
        },
    },
}
DESCRIPTION = (
    "Ask the person to release one folder of this node for reading, once (D137): when the answer "
    "needs files in a folder that files.list does not show (a game's or program's own log or crash "
    "folder). Give the full folder path and, as the proposal's reason, why you need to read it. "
    "Nothing is read until the person clicks the card; then the next question in this "
    "conversation may read that folder (files.list, files.read, files.search) for 30 minutes. "
    "Password stores, browser data, keys and the like are never released."
)

_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "effect": "Topcoat may read the folder {path} on {node}: list it, read and search its "
        "files, nothing else. Only the next question in this conversation may read it, for "
        "{minutes} minutes and at most {reads} reads and {mb} MB. Password stores, browser data "
        "and keys inside it stay closed. Nothing on {node} changes. {node} checks the folder "
        "again at every read and refuses it if it is reached through a link (a junction).",
        "who_notices": "Nobody: reading changes nothing. What is read stays in Topcoat, and that "
        "run makes no web call afterwards.",
        "way_back": "The release ends by itself after {minutes} minutes or when that question is "
        "answered. You can end it earlier under the node's folder releases.",
    },
    "de": {
        "effect": "Topcoat darf den Ordner {path} auf {node} lesen: auflisten, Dateien lesen und "
        "durchsuchen, sonst nichts. Nur die nächste Frage in diesem Gespräch darf ihn lesen, "
        "{minutes} Minuten lang und höchstens {reads} Lesezugriffe und {mb} MB. Passwortspeicher, "
        "Browserdaten und Schlüssel darin bleiben zu. Auf {node} ändert sich nichts. {node} prüft "
        "den Ordner bei jedem Lesen erneut und lehnt ihn ab, wenn er über einen Link (eine "
        "Verknüpfung, Junction) erreicht wird.",
        "who_notices": "Niemand: Lesen ändert nichts. Was gelesen wird, bleibt in Topcoat, und "
        "dieser Lauf macht danach keinen Webzugriff.",
        "way_back": "Die Freigabe endet von selbst nach {minutes} Minuten oder wenn die Frage "
        "beantwortet ist. Früher beenden geht unter den Ordnerfreigaben des Nodes.",
    },
}


def texts(node: str, path: str, language: str | None) -> dict[str, str]:
    """The card's fixed sentences in the person's language; only the reason is the model's."""
    by_lang = _TEXTS["de" if language == "de" else "en"]
    values = {
        "node": node,
        "path": path,
        "minutes": MINUTES,
        "reads": MAX_READS,
        "mb": MAX_BYTES >> 20,
    }
    return {k: v.format(**values) for k, v in by_lang.items()}


@functools.cache
def deny() -> tuple[frozenset[str], tuple[str, ...]]:
    """``proto/files/release-deny.json``: folder names and file globs no release reads."""
    root = os.environ.get("TOPCOAT_PROTO_ROOT")
    path = (Path(root) if root else REPO_ROOT / "proto") / "files" / "release-deny.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    return frozenset(n.lower() for n in d["dir_names"]), tuple(g.lower() for g in d["file_globs"])


def _denied(segment: str) -> bool:
    dirs, globs = deny()
    s = segment.lower()
    if s in dirs:
        return True
    return any(fnmatchcase(s, g) for g in globs)


# the folders the hub can tell by name (the node checks the real ones, D137 item 2)
_SYSTEM = (
    "windows",
    "users",
    "documents and settings",
    "$recycle.bin",
    "system volume information",
)


def path_refused(path: Any) -> str:
    """Why this folder may not go on a card, or ""."""
    if not isinstance(path, str) or not local_path_ok(path):
        return "the path must be a full drive-letter path such as D:\\Games\\<game>\\logs"
    segments = [s for s in path[3:].split("\\") if s]
    if not segments:
        return "a whole drive is never released"
    if segments[0].lower() in _SYSTEM:
        return (
            "the Windows folder and user profiles are not released this way "
            "(profile folders come with the desktop helper, D137 step 4)"
        )
    if segments[0].lower() == "programdata" and len(segments) < 2:
        return "a whole system folder is never released"
    if any(_denied(s) for s in segments):
        return (
            "this folder is on the list of what is never released (passwords, browser data, keys)"
        )
    return ""


def normal_path(path: Any) -> Any:
    """A Windows path with doubled (or longer runs of) backslashes as a model writes it when it
    escapes JSON twice: ``C:\\\\X\\\\y`` -> ``C:\\X\\y``. Anything else is returned as it is."""
    if not isinstance(path, str):
        return path
    return re.sub(r"\\{2,}", r"\\", path.strip())


def covers(root: str, path: Any) -> bool:
    """Whether ``path`` is ``root`` or lies below it (Windows: case-insensitive, both separators).
    The node decides on the resolved path; this only picks the release to name."""
    if not isinstance(path, str) or not path:
        return False
    try:
        r, p = PureWindowsPath(root), PureWindowsPath(path)
    except ValueError:
        return False
    rp = [s.lower() for s in r.parts]
    pp = [s.lower() for s in p.parts]
    return ".." not in pp and len(pp) >= len(rp) and pp[: len(rp)] == rp


def with_releases(config: dict[str, Any], roots: list[dict[str, Any]]) -> dict[str, Any]:
    """The config a node is sent: the stored one with the live releases (never stored)."""
    out = dict(config)
    tools = dict(out.get("tools") or {})
    tools.pop("temp_read_roots", None)
    if roots:
        tools["temp_read_roots"] = roots
    if tools or "tools" in out:
        out["tools"] = tools
    return out


def utcnow() -> datetime:
    return datetime.now(UTC)


def view(r: FolderRelease) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "node_id": str(r.node_id),
        "node": r.node_name,
        "path": r.path,
        "reason": r.reason,
        "task_id": str(r.task_id) if r.task_id else None,
        "conversation_id": str(r.conversation_id) if r.conversation_id else None,
        "max_reads": r.max_reads,
        "max_bytes": r.max_bytes,
        "uses": r.uses,
        "expires_at": r.expires_at.isoformat(),
        "ended_at": r.ended_at.isoformat() if r.ended_at else None,
        "end_reason": r.end_reason,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@dataclass(frozen=True)
class Bound:
    """The release a call reads under."""

    id: uuid.UUID
    task_id: uuid.UUID


async def conversation_of(db: AsyncSession, task: AgentTask) -> uuid.UUID | None:
    """The conversation a task works for: its own (a check of a chat, a hand-over), else the one
    the secretary handed its request on from (D112: the employee's task carries none itself; live
    D137: a release proposed by such a task could never be read, and its card never reached the
    chat)."""
    if task.conversation_id is not None:
        return task.conversation_id
    return await db.scalar(
        select(Order.conversation_id)
        .join(ProjectNode, ProjectNode.id == Order.message_id)
        .where(
            ProjectNode.task_id == task.id,
            ProjectNode.user_id == task.user_id,
            Order.user_id == task.user_id,
        )
        .limit(1)
    )


class ReleaseError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class FolderReleases:
    """Every statement filters by ``user_id`` (D20), except the node-wide list the config needs."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        push: Callable[[uuid.UUID], Awaitable[None]] | None = None,
        publish: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.sessionmaker = sessionmaker
        # sends a node its config again (with the live releases); set by main
        self.push = push
        self.publish = publish

    async def _push(self, node_id: uuid.UUID) -> None:
        if self.push is not None:
            try:
                await self.push(node_id)
            except Exception:  # the node gets it with its next config; the sweep tries again
                log.exception("folder releases: could not send node %s its config", node_id)

    def _announce(self, r: FolderRelease) -> None:
        if self.publish is not None:
            self.publish("folder_release", {**view(r), "_user": str(r.user_id)})

    async def create(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        path: str,
        reason: str,
        proposal_id: uuid.UUID | None,
        source_task: uuid.UUID | None,
    ) -> dict[str, Any]:
        """The click on a ``folder_release`` card (``ProposalService.execute`` calls this after it
        claimed the proposal and checked its hash)."""
        why = path_refused(path)
        if why:
            raise ReleaseError(422, "release_refused", why)
        async with self.sessionmaker() as db:
            node = await db.get(Node, node_id)
            if node is None:
                raise ReleaseError(404, "not_found", "unknown node")
            conversation = None
            if source_task is not None:
                task = await db.get(AgentTask, source_task)
                if task is not None and task.user_id == user_id:
                    conversation = await conversation_of(db, task)
            live = await self._live(db, node_id)
            if len(live) >= MAX_LIVE_PER_NODE:
                raise ReleaseError(409, "too_many", "this node has too many folder releases open")
            r = FolderRelease(
                id=uuid.uuid4(),
                user_id=user_id,
                node_id=node_id,
                node_name=node.name,
                path=path,
                reason=" ".join(reason.split())[:MAX_REASON],
                proposal_id=proposal_id,
                conversation_id=conversation,
                max_reads=MAX_READS,
                max_bytes=MAX_BYTES,
                expires_at=utcnow() + timedelta(minutes=MINUTES),
            )
            db.add(r)
            await db.commit()
            await db.refresh(r)
            out = view(r)
        self._announce(r)
        return out

    async def _live(self, db: AsyncSession, node_id: uuid.UUID) -> list[FolderRelease]:
        rows = await db.scalars(
            select(FolderRelease)
            .where(
                FolderRelease.node_id == node_id,
                FolderRelease.ended_at.is_(None),
                FolderRelease.expires_at > utcnow(),
            )
            .order_by(FolderRelease.created_at)
        )
        return list(rows)

    async def roots(self, node_id: uuid.UUID) -> list[dict[str, Any]]:
        """``tools.temp_read_roots`` for a node: its live releases that a task is bound to (an
        unbound one waits for its task; the node learns it when it is bound)."""
        async with self.sessionmaker() as db:
            live = await self._live(db, node_id)
        return [
            {
                "id": str(r.id),
                "path": r.path,
                "task": str(r.task_id),
                "expires_at": r.expires_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "max_reads": r.max_reads,
                "max_bytes": r.max_bytes,
            }
            for r in live
            if r.task_id is not None
        ][:MAX_LIVE_PER_NODE]

    async def bind_for_call(
        self, user_id: uuid.UUID, node_id: uuid.UUID, task_id: uuid.UUID, path: Any
    ) -> Bound | None:
        """The release a read of ``task_id`` at ``path`` goes under, or None (an ordinary read). A
        release already bound to this task is taken; else the first unbound one of the task's
        conversation that covers the path is bound to it now, and the node is sent it."""
        if not isinstance(path, str) or not path:
            return None
        async with self.sessionmaker() as db:
            task = await db.get(AgentTask, task_id)
            if task is None or task.user_id != user_id:
                return None
            conds = [FolderRelease.task_id == task_id]
            conversation = await conversation_of(db, task)
            if conversation is not None:
                conds.append(
                    (FolderRelease.task_id.is_(None))
                    & (FolderRelease.conversation_id == conversation)
                )
            rows = await db.scalars(
                select(FolderRelease)
                .where(
                    FolderRelease.user_id == user_id,
                    FolderRelease.node_id == node_id,
                    FolderRelease.ended_at.is_(None),
                    FolderRelease.expires_at > utcnow(),
                    or_(*conds),
                )
                .order_by(FolderRelease.task_id.is_(None), FolderRelease.created_at)
            )
            for r in rows:
                if not covers(r.path, path):
                    continue
                if r.task_id == task_id:
                    return Bound(r.id, task_id)
                claimed = await db.scalar(
                    update(FolderRelease)
                    .where(FolderRelease.id == r.id, FolderRelease.task_id.is_(None))
                    .values(task_id=task_id)
                    .returning(FolderRelease.id)
                )
                await db.commit()
                if claimed is None:
                    continue  # another task took it a moment ago
                await self._push(node_id)
                return Bound(r.id, task_id)
        return None

    async def waiting(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> list[dict[str, Any]]:
        """The live releases of a conversation that no task has read under yet: the person
        clicked the card and the next question may read (live D137: the turn after the click
        answered from the history, or proposed the card again, because nothing told it)."""
        async with self.sessionmaker() as db:
            rows = await db.scalars(
                select(FolderRelease)
                .where(
                    FolderRelease.user_id == user_id,
                    FolderRelease.conversation_id == conversation_id,
                    FolderRelease.task_id.is_(None),
                    FolderRelease.ended_at.is_(None),
                    FolderRelease.expires_at > utcnow(),
                )
                .order_by(FolderRelease.created_at)
                .limit(MAX_LIVE_PER_NODE)
            )
            return [view(r) for r in rows]

    async def used(self, user_id: uuid.UUID, release_id: uuid.UUID) -> None:
        async with self.sessionmaker() as db:
            await db.execute(
                update(FolderRelease)
                .where(FolderRelease.id == release_id, FolderRelease.user_id == user_id)
                .values(uses=FolderRelease.uses + 1)
            )
            await db.commit()

    async def list(self, user_id: uuid.UUID, live_only: bool = True) -> list[dict[str, Any]]:
        async with self.sessionmaker() as db:
            q = select(FolderRelease).where(FolderRelease.user_id == user_id)
            if live_only:
                q = q.where(FolderRelease.ended_at.is_(None), FolderRelease.expires_at > utcnow())
            rows = await db.scalars(q.order_by(FolderRelease.created_at.desc()).limit(100))
            return [view(r) for r in rows]

    async def revoke(self, user_id: uuid.UUID, release_id: uuid.UUID) -> dict[str, Any]:
        async with self.sessionmaker() as db:
            r = await db.get(FolderRelease, release_id)
            if r is None or r.user_id != user_id:
                raise ReleaseError(404, "not_found", "no such folder release")
            if r.ended_at is None:
                r.ended_at, r.end_reason = utcnow(), "revoked"
                await db.commit()
                await db.refresh(r)
            node_id, out = r.node_id, view(r)
        await self._push(node_id)
        self._announce(r)
        return out

    async def sweep(self) -> int:
        """Ends what expired and what its task finished; sends the nodes concerned their config."""
        now = utcnow()
        ended: list[FolderRelease] = []
        async with self.sessionmaker() as db:
            rows = await db.scalars(select(FolderRelease).where(FolderRelease.ended_at.is_(None)))
            for r in rows:
                why = ""
                if r.expires_at <= now:
                    why = "expired"
                elif r.task_id is not None:
                    task = await db.get(AgentTask, r.task_id)
                    if task is None or task.finished_at is not None or task.status in ENDED_TASK:
                        why = "task_ended"
                if why:
                    r.ended_at, r.end_reason = now, why
                    ended.append(r)
            await db.commit()
        for node_id in {r.node_id for r in ended}:
            await self._push(node_id)
        for r in ended:
            self._announce(r)
        return len(ended)

    async def scheduler(self) -> None:
        while True:
            try:
                await self.sweep()
            except Exception:
                log.exception("folder releases: the sweep failed")
            await asyncio.sleep(SWEEP_SECONDS)


def config_refused(config: Any) -> str:
    """An admin's config must not carry releases: only a click makes one (D137)."""
    tools = config.get("tools") if isinstance(config, dict) else None
    if isinstance(tools, dict) and "temp_read_roots" in tools:
        return "tools.temp_read_roots is set by the hub from the person's clicks, never by hand"
    return ""
