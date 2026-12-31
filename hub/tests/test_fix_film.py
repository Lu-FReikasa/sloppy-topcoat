"""Films of a fix's animations (fix_film.py, D158): which scenes are filmed, and what the hub does
with what the workshop browser gives."""

import json
import re
import uuid
from typing import Any

from topcoat_hub import fix_film
from topcoat_hub.config import REPO_ROOT
from topcoat_hub.fix_film import FilmService, address, changed_scenes, numbers

SOURCE = """const SIZE = 3;

function cube(): Film {
  return () => [];
}

function tesseract(): Film {
  return () => [String(SIZE)];
}

export const SCENES = [
  { name: "cube", ms: 110, start: cube },
  { name: "tesseract", ms: 120, start: tesseract },
];
"""


def diff(at: int, *lines: str) -> str:
    head = "diff --git a/web/src/talk/idleScenes.ts b/web/src/talk/idleScenes.ts\n"
    return head + f"@@ -{at},3 +{at},3 @@\n" + "\n".join(lines)


def test_the_scenes_a_diff_touches_are_filmed() -> None:
    assert changed_scenes(SOURCE, diff(8, "+  return () => [String(SIZE)];")) == ["tesseract"]
    assert changed_scenes(SOURCE, diff(1, "+const SIZE = 3;")) == ["tesseract"]
    assert changed_scenes(SOURCE, diff(12, '+  { name: "cube", ms: 90, start: cube },')) == ["cube"]
    other = "diff --git a/web/src/a.ts b/web/src/a.ts\n@@ -8 +8 @@\n+x"
    assert changed_scenes(SOURCE, other) == []
    assert address(["cube", "tesseract"]) == "/?film=cube&film=tesseract"


class Browser:
    """film.mjs in small: two pictures of one scene."""

    def __init__(self, old: bool = False) -> None:
        self.calls: list[str] = []
        self.old = old

    async def usable_tools(self, caller: Any) -> list[dict[str, Any]]:
        caps = ("browser.open", "browser.shot", "browser.close")
        return [{"node_id": NODE, "capability": c} for c in caps]

    async def invoke(
        self, caller: Any, node: Any, cap: str, data: dict[str, Any], quiet: bool = False
    ) -> dict[str, Any]:
        self.calls.append(cap)
        if cap == "browser.shot":
            return {"ok": True, "output": {"base64": f"png{data['region']['x']}"}}
        if cap != "browser.console":
            return {"ok": True, "output": {}}
        scene = {"scene": "cube", "step_ms": 220, "first": 0, "frames": 2, "w": 10, "h": 10}
        said = [
            ("film", "started"),
            ("film", json.dumps(scene)),
            ("film-measure", json.dumps({"scene": "cube", "width": [4, 6]})),
            ("film", "done"),
        ]
        if self.old:
            said = [("log", "the ordinary GUI")]
        messages = [{"n": n, "kind": k, "text": t} for n, (k, t) in enumerate(said, 1)]
        return {"ok": True, "output": {"messages": messages}}


NODE = uuid.uuid4()


class Kept(FilmService):
    def __init__(self, tools: Any) -> None:
        super().__init__(None, tools)  # type: ignore[arg-type]
        self.kept: list[tuple[str, str, list[dict[str, Any]]]] = []

    async def _store(self, fix: Any, state: str, note: str, scenes: list[dict[str, Any]]) -> None:
        self.kept.append((state, note, scenes))


class Fix:
    id = uuid.uuid4()


async def _film(browser: Browser) -> Kept:
    films = Kept(browser)
    await films.start(None, NODE, Fix(), "topcoat", ["cube"])  # type: ignore[arg-type]
    for task in list(films._tasks.values()):
        await task
    return films


async def test_the_pictures_are_fetched_and_the_browser_is_closed() -> None:
    browser = Browser()
    state, note, scenes = (await _film(browser)).kept[-1]
    assert (state, note) == ("done", "")
    assert scenes[0]["frames"] == ["png0", f"png{fix_film.CELL_W}"]
    assert numbers(scenes) == "- cube: width [4, 6]"
    assert browser.calls[-1] == "browser.close"


async def test_an_old_image_leaves_a_note() -> None:
    browser = Browser(old=True)
    state, note, scenes = (await _film(browser)).kept[-1]
    assert state == "failed" and "too old" in note and scenes == []
    assert browser.calls[-1] == "browser.close"


def test_the_sheet_is_the_one_of_film_mjs() -> None:
    text = (REPO_ROOT / "deploy/workshop/browser/film.mjs").read_text(encoding="utf-8")
    cell = re.search(r"CELL = \{ w: (\d+), h: (\d+) \}", text)
    assert cell and (int(cell[1]), int(cell[2])) == (fix_film.CELL_W, fix_film.CELL_H)
    assert f"MAX_PICTURES = {fix_film.MAX_PICTURES};" in text
    assert f"COLUMNS = {fix_film.COLUMNS};" in text
    rows = fix_film.MAX_PICTURES // fix_film.COLUMNS
    assert (rows - 1) * fix_film.CELL_H <= 8000  # where browser.shot takes a region at most
