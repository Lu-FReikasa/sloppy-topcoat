"""The workshop repository a run works on (#979).

An issue is investigated, fixed and tested on the live code, the repository :data:`LIVE_REPO`. The
measuring cases (scripts/dev/live_dev_cases.py) need an old state of the code instead, and several
of them at once. Such a case has a repository of its own in the workshop, with an origin and a
worktree of its own, and its issue names it (``run.repo``).

Only names that begin with :data:`EVAL_PREFIX` are taken, so an issue can never point the pipeline
at a repository somebody works in. What such an issue leads to stays in the measurement: its run
reads no other repository (the live code holds the fix the case asks for), it gets no scope for
tries or tests without a click, and its fix is never rolled out to the hub.

The repository goes with the work, like :func:`gateway.asked_by_person`: every task started inside
:func:`working_on` keeps it. What outlives the process says it in its row: an agent task in its
scope (:data:`SCOPE_KEY`), a fix in its ``tests`` (issue_fixes.py)."""

import contextlib
import contextvars
import json
import re
from collections.abc import Iterator, Mapping
from typing import Any

LIVE_REPO = "sloppy-topcoat-local"  # its branch topcoat/live is what the hub runs
EVAL_PREFIX = "topcoat-eval-"
SCOPE_KEY = "repo"  # in an agent task's scope: it goes on after a restart in this repository
_EVAL_NAME = re.compile(rf"{EVAL_PREFIX}[a-z0-9](?:[a-z0-9-]{{0,38}}[a-z0-9])?")

_CURRENT: contextvars.ContextVar[str] = contextvars.ContextVar(
    "topcoat_work_repo", default=LIVE_REPO
)


def is_eval(name: Any) -> bool:
    """Whether ``name`` is the name of a measuring repository."""
    return isinstance(name, str) and _EVAL_NAME.fullmatch(name) is not None


def current() -> str:
    """The repository the work running now is about."""
    return _CURRENT.get()


def measuring() -> bool:
    """Whether the work running now is a measuring case."""
    return current() != LIVE_REPO


def repo_of(node: Any) -> str:
    """The repository the issue ``node`` (a ProjectNode) is about."""
    return named((getattr(node, "run", None) or {}).get("repo"))


def named(name: Any) -> str:
    """The measuring repository ``name``, or the live one when it names none."""
    return str(name) if is_eval(name) else LIVE_REPO


def tested(tests: Mapping[str, Any] | None) -> bool:
    """Whether the ``tests`` of a fix (``IssueFix.tests``) say anything of a test: a measuring
    case's draft names its repository there from the start, and a click that waited for the
    workshop its time and whether it was taken back; that alone is none."""
    return bool(set(tests or {}) - {"repo", "queued_at", "withdrawn"})


def kept(before: Any, given: Any, run: dict[str, Any] | None) -> dict[str, Any] | None:
    """The checked ``run`` of a task whose settings are written anew. They are written whole, and
    neither the form nor a model knows ``repo``: a measuring issue keeps it, or its next run would
    work on the live code. Only a ``given`` that names ``repo`` itself (``null``) takes it away."""
    name = (before or {}).get("repo")
    if not is_eval(name) or (isinstance(given, Mapping) and "repo" in given):
        return run
    return {**(run or {}), "repo": name}


@contextlib.contextmanager
def working_on(repo: str) -> Iterator[None]:
    """The work inside the block, and every task it starts, is about ``repo``."""
    token = _CURRENT.set(repo)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def in_program(program: dict[str, Any]) -> dict[str, Any]:
    """The block program with the current repository in the place of the live one: in the calls it
    makes and in what its models are told."""
    if not measuring():
        return program
    out: dict[str, Any] = json.loads(json.dumps(program).replace(LIVE_REPO, current()))
    return out


def refusal(capability: str, tool_input: Mapping[str, Any]) -> str | None:
    """Why a measuring case may not make this call: it is about another repository (one on GitHub
    may be the live code's own)."""
    if not measuring() or not capability.startswith(("repo.", "github.")):
        return None
    if tool_input.get("repo") == current():
        return None
    return f"this run works on the repository {current()} only"
