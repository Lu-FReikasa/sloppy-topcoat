"""The hub takes the pictures of the handbook pages itself (D107), while the dev node is idle.

A picture is wanted when a page names it and the hub has none, or one of a window that has other
controls now (``handbook_pictures.fingerprint``). The workshop browser then builds the GUI of the
code the hub runs (the branch ``topcoat/live`` of the workshop), photographs the windows over the
faked hub with invented data, and the hub fetches each picture in parts, because one answer of the
node holds little, and joins them. No node action is new: ``browser.open`` on the page
``/?handbook=…``, ``browser.console`` for what is there, ``browser.shot`` for a part of it
(``deploy/workshop/browser/handbook.mjs`` is the other side).

It is read-only, in a container without network, so it runs without a click; a text of the
handbook always needs one (D107). A picture is stored only when it shows the window the hub's own
GUI map describes. The work stops as soon as somebody needs the machine and comes back later, each
time after a longer pause; what did not come is asked for again half a day later.

UNVERIFIED on real hardware: it ran against the image on a cloud machine, not through a node."""

import asyncio
import base64
import io
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import gui_map, handbook, handbook_pictures, work_repo
from topcoat_hub.config import Settings
from topcoat_hub.handbook_pictures import PictureError, PictureStore
from topcoat_hub.models import DevRepo, HandbookPicture, User
from topcoat_hub.theme_preview import CLOSE, OPEN, SHOT, _error, _output, browser_node
from topcoat_hub.tools import Caller, ToolError

if TYPE_CHECKING:
    from PIL.Image import Image

log = logging.getLogger(__name__)

CONSOLE = "browser.console"
VIA = "handbook"
LANGUAGES = ("en", "de")
SAID, PROBLEM = "handbook", "handbook-problem"  # the kinds of handbook.mjs
MAX_PICTURES = 28  # what lies on one sheet there
MAX_PATH = 200  # what browser.open takes
POLL = 3.0  # seconds between two looks
WAIT = timedelta(minutes=20)  # the build and the pictures of one session
AGAIN = timedelta(hours=12)  # what did not come is not asked for before
PAUSE = timedelta(minutes=15)  # after it gave way; twice as long each further time, up to AGAIN
PART = (420, 350)
SMALLEST = 24  # a part this small that does not fit is a fault, not a rich picture

Wanted = tuple[str, str, str]  # view, name, language
Part = tuple[int, int, "Image"]  # its place in the picture, and its pixels


class Said(BaseModel):
    """One line of the browser's console."""

    n: int = 0
    kind: str = ""
    text: str = ""


class Shown(BaseModel):
    """One picture the browser has, and where it lies on its sheet."""

    view: str
    name: str
    language: str
    fingerprint: str
    x: int = Field(ge=0, le=8000)
    y: int = Field(ge=0, le=8000)
    w: int = Field(ge=1, le=handbook_pictures.MAX_SIDE)
    h: int = Field(ge=1, le=handbook_pictures.MAX_SIDE)


class _StoppedError(Exception):
    """Somebody needs the machine: the rest is taken another time."""


class HandbookPhotos:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        tools: Any,
        settings: Settings,
        idle: Callable[[uuid.UUID], Awaitable[bool]],
        lent: Callable[[], AbstractAsyncContextManager[bool]],
    ) -> None:
        self.sessionmaker = sessionmaker
        self.tools = tools
        self.settings = settings
        self.idle = idle  # nobody needs this node now
        self.lent = lent  # the live code, for the browser to copy (issue_fixes.py)
        self.sleep = asyncio.sleep
        self._asked: dict[tuple[str, str], datetime] = {}  # view, language
        self._rest_until: datetime | None = None
        self._gave_way = 0  # visits in a row that somebody else's work ended
        self._running = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self.settings.handbook_pictures_tick_seconds > 0:
            self._task = asyncio.create_task(self.scheduler())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def scheduler(self) -> None:
        while True:  # stop() cancels it when the hub stops
            await asyncio.sleep(self.settings.handbook_pictures_tick_seconds)
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("handbook pictures: the tick failed")

    async def tick(self) -> int:
        """Take what is wanted, session by session, while the node is idle; the pictures stored."""
        if self._running.locked():
            return 0
        stored = 0
        async with self._running:
            while (n := await self._session()) is not None:
                stored += n
        return stored

    async def wanted(self) -> list[Wanted]:
        """The pictures the pages name that the hub has not, or has of an earlier window."""
        root = self.settings.proto_root
        views = gui_map.load(root).views
        async with self.sessionmaker() as db:
            p = HandbookPicture
            rows = await db.execute(select(p.view, p.name, p.language, p.fingerprint))
            have = {(r.view, r.name, r.language): r.fingerprint for r in rows}
        return [
            (view, name, language)
            for view, page in handbook.load(root).items()
            if view in views
            for language in LANGUAGES
            for name in page.pictures()
            if have.get((view, name, language))
            != handbook_pictures.fingerprint(views[view], language)
        ]

    def _batch(self, wanted: list[Wanted], now: datetime) -> tuple[list[str], str] | None:
        """The windows of the next session and its language: the browser takes every picture of a
        window, as many windows as fit on a sheet and into the address."""
        pages = handbook.load(self.settings.proto_root)
        due = [
            (view, language)
            for view, language in dict.fromkeys((v, lang) for v, _, lang in wanted)
            if now - self._asked.get((view, language), now - AGAIN) >= AGAIN
        ]
        if not due:
            return None
        language = due[0][1]
        views: list[str] = []
        room = MAX_PICTURES
        for view in (v for v, lang in due if lang == language):
            room -= len(pages[view].pictures())
            if views and (room < 0 or len(address([*views, view], language)) > MAX_PATH):
                break
            views.append(view)
        return views, language

    async def _where(self) -> tuple[Caller, uuid.UUID] | None:
        """The admin whose repository the live code is (the workshop is theirs), and the node with
        that workshop, when it is connected and has the browser."""
        async with self.sessionmaker() as db:
            rows = await db.execute(
                select(DevRepo.user_id, DevRepo.node_id)
                .join(User, User.id == DevRepo.user_id)
                .where(DevRepo.name == work_repo.LIVE_REPO, User.role == "admin")
                .order_by(DevRepo.created_at)
                .limit(1)
            )
            repo = rows.first()
        if repo is None:
            return None
        caller = Caller(repo.user_id, True, VIA)
        usable = await self.tools.usable_tools(caller)
        if repo.node_id is not None:  # a local repository lives on one node (D76)
            usable = [t for t in usable if str(t["node_id"]) == str(repo.node_id)]
        node = browser_node(usable)
        return (caller, uuid.UUID(node)) if node is not None else None

    async def _session(self) -> int | None:
        """One visit of the browser: the pictures stored, or None when nothing is to do now."""
        now = _now()
        if self._rest_until is not None and now < self._rest_until:
            return None
        wanted = await self.wanted()
        batch = self._batch(wanted, now)
        where = await self._where() if batch else None
        if batch is None or where is None or not await self.idle(where[1]):
            return None
        (caller, node), (views, language) = where, batch
        if (why := await self._open(caller, node, address(views, language))) is not None:
            log.info("handbook pictures: %s", why)
            self._rest_until = now + timedelta(hours=1)
            return None
        for view in views:
            self._asked[(view, language)] = now
        stored = 0
        try:
            names = {(v, n) for v, n, lang in wanted if lang == language}
            for shown in await self._pictures(caller, node):
                if (shown.view, shown.name) in names and shown.language == language:
                    names.discard((shown.view, shown.name))
                    stored += await self._take_or_say(caller, node, shown)
        except _StoppedError:
            self._stopped(views, language, now)
            return None
        except ValueError as exc:  # a ValidationError is one
            log.warning("handbook pictures: %s", exc)
            if not await self.idle(node):  # it went away, or somebody else has the browser now
                self._stopped(views, language, now)
                return None
        finally:
            await self._call(caller, node, CLOSE, {})
        self._gave_way = 0
        log.info("handbook pictures: %d stored of %s (%s)", stored, ", ".join(views), language)
        return stored

    def _stopped(self, views: list[str], language: str, now: datetime) -> None:
        """The visit gave way, which is not the windows' fault: they stay wanted. The pause grows,
        so that a machine whose idle times are short (or that the work itself makes busy) does not
        build the GUI every quarter of an hour for nothing."""
        for view in views:
            self._asked.pop((view, language), None)
        pause = min(PAUSE * 2 ** min(self._gave_way, 10), AGAIN)
        self._gave_way += 1
        self._rest_until = max(self._rest_until or now, now + pause)
        log.info("handbook pictures: gave way, the next look is in %s", pause)

    async def _call(
        self, caller: Caller, node: uuid.UUID, capability: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        """One call of the hub's own work: only a refused or failed one is in the audit."""
        try:
            return await self.tools.invoke(caller, node, capability, data, quiet=True)  # type: ignore[no-any-return]
        except ToolError as exc:
            return {"ok": False, "error": {"code": exc.code, "message": exc.message}}

    async def _open(self, caller: Caller, node: uuid.UUID, path: str) -> str | None:
        """Open the browser on the live code; why it did not open. The workshop is lent only until
        the browser has its copy: no draft may be in it then."""
        repo = {"repo": work_repo.LIVE_REPO}
        async with self.lent() as free:
            if not free:
                return "the workshop is in use"
            status = await self._call(caller, node, "repo.status", repo)
            state = _output(status)
            if not status.get("ok", True):
                return _error(status)
            if not state.get("clean") or state.get("branch") != "topcoat/live":
                return "the workshop is not on a clean live code"
            opened = await self._call(caller, node, OPEN, {**repo, "path": path})
        if opened.get("ok", True):
            return None
        if opened["error"].get("code") == "timeout":  # it may still open, and work for nobody
            await self._call(caller, node, CLOSE, {})
        return f"the browser did not open: {_error(opened)}"

    async def _pictures(self, caller: Caller, node: uuid.UUID) -> list[Shown]:
        """Wait until the browser has built the GUI and taken its pictures."""
        out: list[Shown] = []
        since, until = 0, _now() + WAIT
        while _now() < until:
            if not await self.idle(node):
                raise _StoppedError
            res = await self._call(caller, node, CONSOLE, {"since": since})
            if not res.get("ok", True):
                raise ValueError(f"the browser stopped answering: {_error(res)}")
            given = _output(res).get("messages") or [{}]
            messages = [Said.model_validate(m) for m in given]
            if since == 0 and messages[0].text != "started":  # it opened the ordinary GUI
                self._rest_until = _now() + AGAIN
                raise ValueError("the image of the workshop browser is too old: build it again")
            for said in messages if since else messages[1:]:
                if said.kind == PROBLEM:
                    log.warning("handbook pictures: %s", said.text)
                elif said.kind == SAID and said.text == "done":
                    return out
                elif said.kind == SAID:
                    out.append(Shown.model_validate(json.loads(said.text)))
                since = said.n or since
            since = max(since, 1)
            await self.sleep(POLL)
        raise ValueError("the browser did not finish in time")

    async def _take_or_say(self, caller: Caller, node: uuid.UUID, shown: Shown) -> int:
        """:meth:`_take`; a picture that does not come costs only itself. The next visit begins
        with the same one, so ending here would keep those after it away for good."""
        try:
            return await self._take(caller, node, shown)
        except (PictureError, ValueError) as exc:
            log.warning("handbook pictures: %s %s: %s", shown.view, shown.name, exc)
        res = await self._call(caller, node, CONSOLE, {"since": 0})
        if not res.get("ok", True):  # no answer at all: the others would not come either
            raise ValueError(f"the browser stopped answering: {_error(res)}")
        return 0

    async def _take(self, caller: Caller, node: uuid.UUID, shown: Shown) -> int:
        """Fetch one picture and store it: 1, or 0 when it shows another version of the window."""
        root = self.settings.proto_root
        now = handbook_pictures.fingerprint(gui_map.load(root).views[shown.view], shown.language)
        if shown.fingerprint != now:
            log.info("handbook pictures: %s of the workshop is not the hub's", shown.view)
            return 0
        if shown.w * shown.h > handbook_pictures.MAX_PIXELS:
            raise ValueError("it has too many pixels")
        parts = await self._parts(caller, node, shown)
        encoded = await asyncio.to_thread(_joined, shown, parts)
        async with self.sessionmaker() as db:
            await PictureStore(db).put((shown.view, shown.name, shown.language), encoded, now)
            await db.commit()
        return 1

    async def _parts(self, caller: Caller, node: uuid.UUID, shown: Shown) -> list[Part]:
        """The picture in parts, each with its place; one that does not fit into an answer (or that
        the node's filter for secrets changed) comes in four smaller ones."""
        out: list[Part] = []
        todo = [
            (x, y, min(PART[0], shown.w - x), min(PART[1], shown.h - y))
            for y in range(0, shown.h, PART[1])
            for x in range(0, shown.w, PART[0])
        ]
        while todo:
            if not await self.idle(node):
                raise _StoppedError
            x, y, w, h = todo.pop()
            region = {"x": shown.x + x, "y": shown.y + y, "w": w, "h": h}
            res = await self._call(caller, node, SHOT, {"region": region, "scale": 1})
            part = _png(res, (w, h)) if res.get("ok", True) else None
            if part is not None:
                out.append((x, y, part))
                continue
            if min(w, h) < 2 * SMALLEST:
                raise ValueError(f"a part did not come: {_error(res)}")
            a, b = w // 2, h // 2
            todo += [(x, y, a, b), (x + a, y, w - a, b)]
            todo += [(x, y + b, a, h - b), (x + a, y + b, w - a, h - b)]
        return out


def _now() -> datetime:
    return datetime.now(UTC)


def address(views: list[str], language: str) -> str:
    """The page browser.open opens for the pictures of these windows."""
    return "/?" + "&".join([*(f"handbook={v}" for v in views), f"language={language}"])


def _png(res: dict[str, Any], size: tuple[int, int]) -> "Image | None":
    """The part an answer holds, when it is a readable PNG of the size that was asked for."""
    from PIL import Image  # Pillow loads its plug-ins on first use

    try:
        data = base64.b64decode(str(_output(res).get("base64") or ""), validate=True)
        with Image.open(io.BytesIO(data), formats=("PNG",)) as part:
            return part.convert("RGB") if part.size == size else None
    except (*handbook_pictures.DAMAGED, Image.DecompressionBombError):  # and what is no base64
        return None


def _joined(shown: Shown, parts: list[Part]) -> tuple[bytes, int, int]:
    from PIL import Image

    whole = Image.new("RGB", (shown.w, shown.h))
    for x, y, part in parts:
        whole.paste(part, (x, y))
    return handbook_pictures.to_webp(whole)
