"""A brief for Claude (B1, local-first workflow, docs/WORKFLOW-LOCAL.md).

From the 13th the maintainer works local-first: the local agents find the places and settle the
questions, and only work that is too large for them goes to a Claude Code session, carried there by
the person as one Markdown text. That text has fixed sections, so the session does not have to look
for what the local agents already found:

- the goal, today vs wanted (what the person saw, with its conversation or message), the places
  (``path:line``, each held against the live code), the acceptance (observable behaviour, the new
  strings in en and de), the tests to add, a mockup (a link or embedded HTML, or "none"), the
  decisions taken, the open questions and the security notes (which baseline rules it touches).

A local model drafts it (program ``issue_brief``), the person edits it, and it is **ready** only
when every section is filled, the open questions are empty and every place resolves. Ready, one
click copies it and files it as an iteration of the issue. Nothing here sends it anywhere: there is
no outbound path, the person carries it to Claude.

Everything here is a pure function; the reads of the live code come from the caller."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

TITLE = "# Brief for Claude"
MAX_CHARS = 20000
MAX_PLACES = 40

# key, heading (as the brief writes it), may it say "none"
SECTIONS: tuple[tuple[str, str, bool], ...] = (
    ("goal", "Goal", False),
    ("today", "Today vs wanted", False),
    ("places", "Places", False),
    ("acceptance", "Acceptance", False),
    ("tests", "Tests to add", False),
    ("mockup", "Mockup", True),
    ("decisions", "Decisions taken", True),
    ("questions", "Open questions", True),
    ("security", "Security notes", False),
)
HEADINGS = {heading.casefold(): key for key, heading, _ in SECTIONS}
# what an empty section says ("none", "keine", "-", "n/a"), also as a list item
_NONE = re.compile(r"^[\s*_`>-]*(none|keine|nichts|n/?a|-|\u2014|\u2013)?[\s.*_`]*$", re.I)
# a place: a relative path with an extension, a colon and a line (or lines 10-20)
_PLACE = re.compile(r"(?<![\w./-])((?:[\w.-]+/)*[\w.-]+\.[A-Za-z0-9]+):(\d{1,6})(?:-(\d{1,6}))?\b")
_WORD = re.compile(r"[A-Za-z]+")
TEMPLATE = (
    TITLE
    + ": {title}\n\n"
    + "\n\n".join(f"## {heading}\n\n" for _, heading, _ in SECTIONS).rstrip()
    + "\n"
)


@dataclass
class Place:
    path: str
    line: int
    end: int
    problem: str = ""

    def view(self) -> dict[str, Any]:
        return {"path": self.path, "line": self.line, "end": self.end, "ok": not self.problem}


@dataclass
class Check:
    sections: dict[str, str] = field(default_factory=dict)
    places: list[Place] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.problems

    def view(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "problems": list(self.problems),
            "places": [p.view() for p in self.places],
        }


def template(title: str) -> str:
    """The empty brief of an issue: the fixed sections in their order."""
    return TEMPLATE.format(title=" ".join(title.split())[:200])


def sections(text: str) -> tuple[dict[str, str], list[str]]:
    """The brief's sections by key (their text without the heading), and the headings that stand
    twice. A heading that is no section of the brief stays inside the section before it."""
    out: dict[str, list[str]] = {}
    twice: list[str] = []
    key: str | None = None
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"^##\s+(.+?)\s*#*\s*$", line)
        if m and m.group(1).casefold() in HEADINGS:
            key = HEADINGS[m.group(1).casefold()]
            if key in out:
                twice.append(m.group(1))
            out[key] = []
            continue
        if key is not None:
            out[key].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}, twice


def is_none(text: str) -> bool:
    """An empty section, or one that only says there is nothing ("none", "- keine")."""
    return all(_NONE.match(line) for line in text.split("\n"))


def places(text: str) -> list[Place]:
    """The ``path:line`` places of the Places section, in order, each once."""
    seen: set[tuple[str, int]] = set()
    out: list[Place] = []
    for m in _PLACE.finditer(text):
        path, line = m.group(1), int(m.group(2))
        end = int(m.group(3)) if m.group(3) else line
        if (path, line) in seen:
            continue
        seen.add((path, line))
        out.append(Place(path, line, end))
    return out


def _safe(path: str) -> bool:
    return not (path.startswith(("/", "\\")) or ".." in path.split("/") or ":" in path)


def check(text: str, files: dict[str, str | None]) -> Check:
    """The brief held against its rules and the live code (``files``: the live text of each place's
    path, ``None`` for a file that does not exist; a path missing from it could not be read)."""
    out = Check()
    if len(text) > MAX_CHARS:
        out.problems.append(f"the brief is longer than {MAX_CHARS} characters")
    found, twice = sections(text)
    out.sections = found
    for heading in twice:
        out.problems.append(f'the section "{heading}" stands twice')
    for key, heading, may_be_none in SECTIONS:
        body = found.get(key)
        if body is None:
            out.problems.append(f'the section "{heading}" is missing')
        elif key == "questions":
            if not is_none(body):
                out.problems.append(
                    "open questions are left: settle them (and move the answers to "
                    '"Decisions taken") before the brief is ready'
                )
        elif not may_be_none and is_none(body):
            out.problems.append(f'the section "{heading}" is empty')
    out.places = places(found.get("places", ""))[:MAX_PLACES]
    if "places" in found and not out.places:
        out.problems.append('"Places" names no place as path:line')
    for place in out.places:
        if not _safe(place.path):
            place.problem = "not a path in the repository"
        elif place.path not in files:
            place.problem = "could not be read (no workshop?)"
        elif files[place.path] is None:
            place.problem = "no such file on the live code"
        else:
            lines = len(str(files[place.path]).splitlines())
            if place.end < place.line:
                place.problem = "the lines run backwards"
            elif place.end > lines:
                place.problem = f"the file has {lines} lines"
        if place.problem:
            out.problems.append(f"place {place.path}:{place.line}: {place.problem}")
    gui = any(p.path.startswith("web/src/") for p in out.places)
    acceptance = {w.casefold() for w in _WORD.findall(found.get("acceptance", ""))}
    if gui and not {"en", "de"} <= acceptance and not {"english", "german"} <= acceptance:
        out.problems.append(
            'the change touches the GUI: "Acceptance" names its new strings in en and de'
        )
    return out


def paths(text: str) -> list[str]:
    """The paths the check has to read (those of the Places section that are safe)."""
    found, _ = sections(text)
    return sorted({p.path for p in places(found.get("places", "")) if _safe(p.path)})


def normalized(text: str, title: str) -> str:
    """A drafted brief as the person gets it: LF line ends, the title line on top (a model may
    answer without it or inside a code fence), the sections it left out added empty."""
    text = text.replace("\r\n", "\n").strip()
    fence = re.match(r"^```(?:markdown|md)?\n(.*)\n```$", text, re.S)
    if fence:
        text = fence.group(1).strip()
    if not text.startswith(TITLE):
        text = template(title).split("\n", 1)[0] + "\n\n" + text
    found, _ = sections(text)
    missing = [heading for key, heading, _ in SECTIONS if key not in found]
    if missing:
        text += "\n\n" + "\n\n".join(f"## {h}\n" for h in missing).rstrip()
    return text + "\n"


def newest(bodies: list[str]) -> str | None:
    """The newest brief among result texts (newest first): from its title line on, without the
    run reference a filed result ends with."""
    for body in bodies:
        at = body.find(TITLE)
        if at < 0:
            continue
        text = re.sub(r"\n+_Lauf: [0-9a-f-]+_\s*$", "", body[at:])
        return text.rstrip() + "\n"
    return None
