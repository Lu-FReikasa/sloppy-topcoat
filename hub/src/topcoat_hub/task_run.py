"""How a task is run, as one checked object instead of German lines in its body (X2 step 1).

A task used to steer its run with lines in its body (``Zielanwendung: dev``, ``Ergebnisform: a | b``
...). Since X2 step 1 that lives in the node's ``run`` column, with English keys and checked values
(``check``); the migration ``tr01_task_run`` read the lines of every task into it once. After one
release the hub no longer reads such lines (#348): a line in a body is text like any other.
"""

import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from topcoat_hub import applications, work_repo

APPLICATIONS = applications.task_targets()
MODES = ("read", "write")
FREE = "free"  # program "free": a free agent run whatever the task looks like
KEYS = (
    "application",
    "mode",
    "result",
    "program",
    "models",
    "area",
    "files",
    "page",
    "repo",
    "auto",
)

AUTO_STAGES = ("investigate", "plan", "drafting")

_PROGRAM = re.compile(r"^[a-z][a-z0-9_]{0,60}$")
_ROLE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_MODEL = re.compile(r"^[A-Za-z0-9._\-]+(?:@[A-Za-z0-9._\-]+)?$")
_AREA = re.compile(r"^[A-Za-z0-9_./\-]{1,200}$")
MAX_COLUMNS = 20
MAX_FILES = 50
MAX_TEXT = 200


# the JSON schema of ``run`` for tools that write a task (project_tools, project_changesets);
# ``check`` holds the same rules and names the key it refuses. ``repo`` is left out: only the
# measuring scripts set it, no model does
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
    auto: str | None = None  # what a new issue starts next by itself (auto_issues.py)
    repo: str | None = None  # a measuring repository instead of the live code (work_repo.py)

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
        elif key == "auto":
            if value not in AUTO_STAGES:
                raise RunError(f"run.auto must be one of {', '.join(AUTO_STAGES)}")
            out[key] = value
        elif key == "repo":
            if not work_repo.is_eval(value):
                raise RunError(
                    f"run.repo must be a measuring repository ({work_repo.EVAL_PREFIX}…)"
                )
            out[key] = value
    return out or None


def run_of(node: Any) -> TaskRun:
    """How ``node`` (a ProjectNode or anything with ``run``) is run: its ``run`` column."""
    run = getattr(node, "run", None) or {}
    return TaskRun(**{k: v for k, v in run.items() if k in KEYS})
