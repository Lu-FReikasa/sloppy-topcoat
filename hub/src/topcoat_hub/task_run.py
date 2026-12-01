"""How a task is run, as one checked object instead of German lines in its body (X2 step 1).

A task used to steer its run with lines in its body: ``Zielanwendung: dev``,
``Ergebnisform: a | b``, ``Modus: schreiben``, ``Programm: …``, ``Modelle: role=model@node``,
``Bereich: path``, ``Dateien: a.py, b/`` and ``Seite: …``. They now live in the node's ``run``
column, with English keys and checked values (``check``). ``run_of`` reads the column and, for a
key the column does not hold, the old line of the body: tasks written before the column keep
working until they are written again. A body that is written with such lines (a model, a person,
an old version restored) has them lifted into the column (``lift``), so after a write the body
holds the text and the column the settings.
"""

import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

APPLICATIONS = ("research", "dev", "project", "admin")
MODES = ("read", "write")
FREE = "free"  # program "free": a free agent run whatever the task looks like
KEYS = ("application", "mode", "result", "program", "models", "area", "files", "page")

# the old lines of a body, by the key they fill (German, as models and people wrote them)
LINE_NAMES = {
    "application": "Zielanwendung",
    "mode": "Modus",
    "result": "Ergebnisform",
    "program": "Programm",
    "models": "Modelle",
    "area": "Bereich",
    "files": "Dateien",
    "page": "Seite",
}
_LINE = re.compile(
    r"^[ \t]*(" + "|".join(LINE_NAMES.values()) + r"):[ \t]*(.*?)[ \t]*$\n?",
    re.MULTILINE | re.IGNORECASE,
)
_KEY_OF = {name.lower(): key for key, name in LINE_NAMES.items()}
_OLD_MODES = {"lesen": "read", "schreiben": "write", "read": "read", "write": "write"}
_OLD_FREE = ("frei", FREE)
_PROGRAM = re.compile(r"^[a-z][a-z0-9_]{0,60}$")
_ROLE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_MODEL = re.compile(r"^[A-Za-z0-9._\-]+(?:@[A-Za-z0-9._\-]+)?$")
_ROLE_MODEL = re.compile(r"([a-z][a-z0-9_]{0,30})\s*=\s*([A-Za-z0-9._\-]+(?:@[A-Za-z0-9._\-]+)?)")
_AREA = re.compile(r"^[A-Za-z0-9_./\-]{1,200}$")
MAX_COLUMNS = 20
MAX_FILES = 50
MAX_TEXT = 200


# the JSON schema of ``run`` for tools that write a task (project_tools, project_changesets);
# ``check`` holds the same rules and names the key it refuses
SCHEMA: dict[str, Any] = {
    "type": ["object", "null"],
    "description": "How the task is run: application (where it is done), mode (write: it may "
    "propose changes, dev and admin only), result (the columns of its result table), program "
    "(a block program, or free), models (role -> model or model@node), and for a repository task "
    "area (a path), files and page (a wiki page). Give the whole object; it replaces the one "
    "before.",
    "properties": {
        "application": {"enum": list(APPLICATIONS)},
        "mode": {"enum": list(MODES)},
        "result": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
            "maxItems": MAX_COLUMNS,
        },
        "program": {"type": "string", "maxLength": 61},
        "models": {"type": "object", "additionalProperties": {"type": "string", "maxLength": 120}},
        "area": {"type": "string", "maxLength": 200},
        "files": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
            "maxItems": MAX_FILES,
        },
        "page": {"type": "string", "maxLength": MAX_TEXT},
    },
    "additionalProperties": False,
}


class RunError(ValueError):
    """A ``run`` value the hub does not take; the message names the key."""


@dataclass(frozen=True)
class TaskRun:
    """What the hub reads of a task's run; a key the task does not set has its default."""

    application: str | None = None
    mode: str = "read"
    result: list[str] = field(default_factory=list)
    program: str | None = None
    models: dict[str, str] = field(default_factory=dict)
    area: str | None = None
    files: list[str] = field(default_factory=list)
    page: str | None = None

    @property
    def writes(self) -> bool:
        return self.mode == "write"

    def paths(self) -> list[str]:
        """The files the task names, as paths of the repository (relative to its ``area``; a
        folder ends with /). A path that would leave the repository is dropped."""
        out = []
        for name in self.files:
            path = posixpath.normpath(posixpath.join(self.area or "", name))
            if path.startswith("..") or path.startswith("/"):
                continue
            out.append(path + ("/" if name.endswith("/") else ""))
        return out


def _text(key: str, value: Any, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise RunError(f"run.{key} must be a text of 1 to {limit} characters")
    return value.strip()


def _texts(key: str, value: Any, most: int) -> list[str]:
    if not isinstance(value, list) or len(value) > most:
        raise RunError(f"run.{key} must be a list of at most {most} texts")
    return [_text(key, v) for v in value]


def check(run: Any) -> dict[str, Any] | None:
    """The checked ``run`` of a task (only the keys that were given), or None for no settings.
    Raises RunError naming the key whose value the hub does not take."""
    if run is None:
        return None
    if not isinstance(run, Mapping):
        raise RunError("run must be an object")
    out: dict[str, Any] = {}
    for key, value in run.items():
        if key not in KEYS:
            raise RunError(f"run has no key {key!r} (keys: {', '.join(KEYS)})")
        if value is None:
            continue
        if key == "application":
            if value not in APPLICATIONS:
                raise RunError(f"run.application must be one of {', '.join(APPLICATIONS)}")
            out[key] = value
        elif key == "mode":
            if value not in MODES:
                raise RunError("run.mode must be read or write")
            out[key] = value
        elif key == "result":
            out[key] = _texts(key, value, MAX_COLUMNS)
        elif key == "program":
            if not isinstance(value, str) or not _PROGRAM.match(value):
                raise RunError("run.program must be a program name (a-z, 0-9, _) or free")
            out[key] = value
        elif key == "models":
            if not isinstance(value, Mapping) or not all(
                isinstance(r, str) and _ROLE.match(r) and isinstance(m, str) and _MODEL.match(m)
                for r, m in value.items()
            ):
                raise RunError("run.models must map a role (a-z, 0-9, _) to model or model@node")
            out[key] = dict(value)
        elif key == "area":
            if not isinstance(value, str) or not _AREA.match(value) or ".." in value:
                raise RunError("run.area must be a path of the repository without ..")
            out[key] = value.strip("/")
        elif key == "files":
            out[key] = [f.strip("`") for f in _texts(key, value, MAX_FILES)]
        elif key == "page":
            out[key] = _text(key, value)
    return out or None


def _from_line(key: str, raw: str) -> Any:
    """The value of one old line, or None when the line holds nothing the hub reads."""
    if key == "application":
        name = raw.strip().lower()
        return name if name in APPLICATIONS and re.fullmatch(r"[A-Za-z]+", raw.strip()) else None
    if key == "mode":
        return _OLD_MODES.get(raw.strip().lower())
    if key == "result":
        return [c.strip() for c in raw.split("|") if c.strip()][:MAX_COLUMNS] or None
    if key == "program":
        name = raw.strip()
        if name in _OLD_FREE:
            return FREE
        return name if _PROGRAM.match(name) else None
    if key == "models":
        return dict(_ROLE_MODEL.findall(raw)) or None
    if key == "area":
        name = raw.strip()
        return name.strip("/") if _AREA.match(name) and ".." not in name else None
    if key == "files":
        names = [n.strip().strip("`") for n in re.split(r"[,;]", raw)]
        return [n for n in names if n][:MAX_FILES] or None
    return raw.strip() or None  # page


def from_lines(body: str | None) -> dict[str, Any]:
    """The settings the old lines of a body hold (the first line of each kind counts, as the old
    parsers read it); a line whose value the hub cannot read is left out."""
    out: dict[str, Any] = {}
    for m in _LINE.finditer(body or ""):
        key = _KEY_OF[m.group(1).lower()]
        if key in out:
            continue
        value = _from_line(key, m.group(2))
        if value is not None:
            out[key] = value
    return out


def run_of(node: Any) -> TaskRun:
    """How ``node`` (a ProjectNode or anything with ``body`` and ``run``) is run: its ``run``
    column, and for a key the column does not hold, the old line of its body."""
    merged = {**from_lines(getattr(node, "body", None)), **(getattr(node, "run", None) or {})}
    return TaskRun(**{k: v for k, v in merged.items() if k in KEYS})


def _takes(key: str, value: Any) -> bool:
    try:
        check({key: value})
    except RunError:
        return False
    return True


def lift(body: str, run: Mapping[str, Any] | None) -> tuple[str, dict[str, Any] | None]:
    """A body that is written with old lines: the lines the hub can read go into ``run`` (they
    are the newer word, so they win over what ``run`` held) and out of the body. A line the hub
    cannot read stays in the body, where the person sees it."""
    found = {k: v for k, v in from_lines(body).items() if _takes(k, v)}
    if not found:
        return body, dict(run) if run else None
    readable = set(found)
    seen: set[str] = set()

    def keep(m: re.Match[str]) -> str:
        key = _KEY_OF[m.group(1).lower()]
        if key in readable and key not in seen:
            seen.add(key)
            return ""
        return m.group(0)

    text = _LINE.sub(keep, body).strip("\n")
    return text, {**(run or {}), **found}
