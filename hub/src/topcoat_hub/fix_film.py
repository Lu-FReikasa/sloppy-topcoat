"""Films of the animations a fix changes (D158): the person sees a scene move before the roll-out,
and a repair gets the numbers about it.

While the fix's branch is in the workshop, the hub opens the workshop browser on "/?film=<scene>".
The browser copies the worktree, so the workshop goes on at once; the rest happens in the
background (``deploy/workshop/browser/film.mjs`` is the other side). A film is evidence for the
person, never a gate: a node without the browser, a busy browser or a failed recording leaves a
note on the fix and changes nothing about the test."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.models import IssueFix, IssueFixFilm
from topcoat_hub.theme_preview import CLOSE, OPEN, SHOT, _error, _output, browser_node
from topcoat_hub.tools import Caller, ToolError

log = logging.getLogger(__name__)

SCENES_FILE = "web/src/talk/idleScenes.ts"
CONSOLE = "browser.console"
SAID, MEASURE, PROBLEM = "film", "film-measure", "film-problem"  # the kinds of film.mjs
MAX_SCENES = 3
MAX_PICTURES = 128  # what lies on one sheet there
COLUMNS, CELL_W, CELL_H = 8, 1000, 500  # cell() of film.mjs
POLL = 3.0
WAIT = timedelta(minutes=10)

_ENTRY = re.compile(r'\{\s*name:\s*"([a-z][a-z0-9_-]{0,30})"[^}\n]*?\bstart:\s*(\w+)')
_FUNCTION = re.compile(r"^(?:export )?function (\w+)")
_CONSTANT = re.compile(r"^(?:export )?const (\w+)")
_HUNK = re.compile(r"^@@ -\S+ \+(\d+)")


# --- pure ----------------------------------------------------------------------------------------


def changed_lines(diff: str, path: str = SCENES_FILE) -> set[int]:
    """The line numbers of the new ``path`` that the diff writes, or that stand where it took
    lines out."""
    changed: set[int] = set()
    inside = False
    line = 0
    for text in diff.splitlines():
        if text.startswith("diff --git"):
            inside, line = text.endswith(f" b/{path}"), 0
        elif inside and (hunk := _HUNK.match(text)):
            line = int(hunk[1])
        elif inside and line:
            if text.startswith("+"):
                changed.add(line)
                line += 1
            elif text.startswith("-"):
                changed.add(line)
            elif not text.startswith("\\"):
                line += 1
    return changed


def changed_scenes(source: str, diff: str) -> list[str]:
    """The scenes whose entry, function or constant the diff touches (``source``: the file after
    the fix), at most :data:`MAX_SCENES`, in the file's order."""
    changed = changed_lines(diff)
    lines = source.splitlines()
    bodies: dict[str, range] = {}
    open_at: tuple[str, int] | None = None
    for n, text in enumerate(lines, 1):
        if found := _FUNCTION.match(text):
            open_at = (found[1], n)
        elif text == "}" and open_at:
            bodies[open_at[0]] = range(open_at[1], n + 1)
            open_at = None
    constants = {
        found[1]
        for n, text in enumerate(lines, 1)
        if n in changed and (found := _CONSTANT.match(text)) and found[1] != "SCENES"
    }
    scenes: list[str] = []
    for n, text in enumerate(lines, 1):
        for name, start in _ENTRY.findall(text):
            body = bodies.get(start, range(0))
            used = any(re.search(rf"\b{c}\b", lines[i - 1]) for c in constants for i in body)
            if n in changed or used or changed.intersection(body):
                scenes.append(name)
    return scenes[:MAX_SCENES]


def address(scenes: list[str]) -> str:
    return "/?" + "&".join(f"film={name}" for name in scenes)


def numbers(scenes: list[dict[str, Any]]) -> str:
    """The measurements as lines for a repair."""
    lines = []
    for scene in scenes:
        m = scene.get("measure") or {}
        if m:
            said = ", ".join(f"{k} {v}" for k, v in m.items() if k != "scene" and v is not None)
            lines.append(f"- {scene.get('scene')}: {said}")
    return "\n".join(lines)


# --- the work ------------------------------------------------------------------------------------


class FilmService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], tools: Any) -> None:
        self.sessionmaker = sessionmaker
        self.tools = tools
        self.sleep = asyncio.sleep
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    async def start(
        self, caller: Caller, node: uuid.UUID, fix: IssueFix, repo: str, scenes: list[str]
    ) -> None:
        """Open the browser on the worktree as it is now and record in the background. Returns when
        the browser has its copy; never raises for what the browser or the node did."""
        if not scenes:
            return
        try:
            why = await self._open(caller, node, repo, scenes)
            await self._store(fix, "failed" if why else "filming", why or "", [])
            if why:
                return
        except Exception:
            log.exception("film of fix %s: not started", fix.id)
            return
        task = asyncio.create_task(self._record(caller, node, fix))
        self._tasks[fix.id] = task
        task.add_done_callback(lambda _: self._tasks.pop(fix.id, None))

    async def view(self, user_id: uuid.UUID, fix_id: uuid.UUID) -> dict[str, Any]:
        async with self.sessionmaker() as db:
            row = await db.get(IssueFixFilm, fix_id)
            if row is None or row.user_id != user_id:
                return {"state": None, "note": "", "scenes": []}
            state, note = row.state, row.note
            if state == "filming" and fix_id not in self._tasks:
                state, note = "failed", "the hub restarted during the recording"
            return {"state": state, "note": note, "scenes": row.scenes}

    async def said(self, user_id: uuid.UUID, fix_id: uuid.UUID, wait: float = 120.0) -> str:
        """The measurements of the fix's film for a repair, after the recording ended; ""
        without one."""
        if task := self._tasks.get(fix_id):
            await asyncio.wait({task}, timeout=wait)
        return numbers((await self.view(user_id, fix_id))["scenes"])

    async def _call(
        self, caller: Caller, node: uuid.UUID, capability: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            return await self.tools.invoke(caller, node, capability, data, quiet=True)  # type: ignore[no-any-return]
        except ToolError as exc:
            return {"ok": False, "error": {"code": exc.code, "message": exc.message}}

    async def _open(
        self, caller: Caller, node: uuid.UUID, repo: str, scenes: list[str]
    ) -> str | None:
        usable = await self.tools.usable_tools(caller)
        if browser_node([t for t in usable if str(t["node_id"]) == str(node)]) is None:
            return "the dev node has no workshop browser"
        opened = await self._call(caller, node, OPEN, {"repo": repo, "path": address(scenes)})
        if opened.get("ok", True):
            return None
        if opened["error"].get("code") == "timeout":  # it may still open, and work for nobody
            await self._call(caller, node, CLOSE, {})
        return f"the browser did not open: {_error(opened)}"

    async def _record(self, caller: Caller, node: uuid.UUID, fix: IssueFix) -> None:
        scenes: list[dict[str, Any]] = []
        problems: list[str] = []
        try:
            await self._collect(caller, node, scenes, problems)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("film of fix %s: %s", fix.id, exc)
            problems.append(str(exc))
        finally:
            await self._call(caller, node, CLOSE, {})
        filmed = [s for s in scenes if s.get("frames")]
        note = "; ".join(problems)[:500]
        await self._store(fix, "done" if filmed else "failed", note, filmed)

    async def _collect(
        self,
        caller: Caller,
        node: uuid.UUID,
        scenes: list[dict[str, Any]],
        problems: list[str],
    ) -> None:
        since, until = 0, datetime.now(UTC) + WAIT
        shown: list[dict[str, Any]] = []
        measures: dict[str, dict[str, Any]] = {}
        done = False
        while not done:
            if datetime.now(UTC) >= until:
                raise ValueError("the browser did not finish in time")
            res = await self._call(caller, node, CONSOLE, {"since": since})
            if not res.get("ok", True):
                raise ValueError(f"the browser stopped answering: {_error(res)}")
            messages = _output(res).get("messages") or []
            if since == 0 and (not messages or messages[0].get("text") != "started"):
                raise ValueError("the image of the workshop browser is too old: build it again")
            for said in messages:
                since = said.get("n") or since
                kind, text = said.get("kind"), str(said.get("text"))
                if kind == PROBLEM:
                    problems.append(text)
                elif kind == SAID and text == "done":
                    done = True
                elif kind == SAID and text != "started":
                    shown.append(json.loads(text))
                elif kind == MEASURE:
                    found = json.loads(text)
                    measures[str(found.get("scene"))] = found
            if not done:
                await self.sleep(POLL)
        await self._fetch(caller, node, shown, measures, scenes)

    async def _fetch(
        self,
        caller: Caller,
        node: uuid.UUID,
        shown: list[dict[str, Any]],
        measures: dict[str, dict[str, Any]],
        scenes: list[dict[str, Any]],
    ) -> None:
        """The pictures of every scene the browser named, one call each."""
        taken = 0
        for film in shown:
            first, count = int(film["first"]), int(film["frames"])
            if not (first >= 0 and count > 0 and first + count <= MAX_PICTURES):
                raise ValueError("the browser names pictures that cannot be")
            taken += count
            if taken > MAX_PICTURES:
                raise ValueError("the browser names too many pictures")
            frames = []
            for i in range(first, first + count):
                region = {
                    "x": i % COLUMNS * CELL_W,
                    "y": i // COLUMNS * CELL_H,
                    "w": int(film["w"]),
                    "h": int(film["h"]),
                }
                res = await self._call(caller, node, SHOT, {"region": region, "scale": 1})
                if not res.get("ok", True):
                    raise ValueError(f"a picture did not come: {_error(res)}")
                frames.append(str(_output(res).get("base64") or ""))
            name = str(film["scene"])
            scenes.append(
                {
                    "scene": name,
                    "step_ms": int(film["step_ms"]),
                    "measure": measures.get(name, {}),
                    "frames": frames,
                }
            )

    async def _store(
        self, fix: IssueFix, state: str, note: str, scenes: list[dict[str, Any]]
    ) -> None:
        async with self.sessionmaker() as db:
            row = await db.get(IssueFixFilm, fix.id)
            if row is None:
                row = IssueFixFilm(fix_id=fix.id, user_id=fix.user_id)
                db.add(row)
            row.state, row.note, row.scenes = state, note, scenes
            row.updated_at = datetime.now(UTC)
            await db.commit()
