"""A large task cut into sub-tasks, checked by the hub (D109, issue #31).

The block program ``decompose`` (blocks/builtin.py) asks the code model of the house once, with
the task, a map of the repository and the Development contract; the server holds the answer to
the form ``proto/agents/outputs/decompose.schema.json``. The form cannot say whether a file exists
or the dependencies have a cycle, so the hub checks the content here, never a model:

* 1 to ``MAX_SUBTASKS`` sub-tasks with unique ids;
* each has one layer; store and api change files under ``hub/``, gui under ``web/src/``, proto
  under ``proto/``, docs under ``docs/``; admin (a setting) and research (reading) change none;
* at most ``MAX_SUBTASK_FILES`` existing files per sub-task, every one of them readable in the
  live code; every symbol stands in one of them (else the nearest names, as in D119);
* new files lie under the paths of their layer and do not exist yet;
* every acceptance criterion is a test, an endpoint, a screenshot or ``person:``; a sub-task that
  changes code has one a machine can check; a test's file exists or is a new file of the sub-task
  or of one it depends on, so it is there when the sub-task runs;
* running tests that exist is no sub-task;
* ``depends_on`` names sub-tasks of the same answer, and they form no cycle.

A refused answer gets back *all* its problems at once (:func:`check`), and the model may answer
once more (:func:`decompose`). Nothing here writes anywhere: filing the sub-tasks as child nodes
of the large task is the coordinator's (issue #32).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from topcoat_hub import code_symbols
from topcoat_hub.blocks.builtin import LAYERS, MAX_SUBTASK_FILES, MAX_SUBTASKS

log = logging.getLogger(__name__)

PROGRAM = "decompose"
TRIES = 2  # the first answer and one more with all its problems
# where the files of a layer lie; a layer that is not here changes no file
# (the hub's code lives in its package; live 2026-12-17, 2.63: "hub/api/kb_read.py" passed as an
# api file and would have been written beside the package, where nothing imports it)
HUB_ROOTS = ("hub/src/topcoat_hub/", "hub/tests/", "hub/migrations/versions/")
LAYER_PATHS: dict[str, tuple[str, ...]] = {
    "store": HUB_ROOTS,
    "api": HUB_ROOTS,
    "gui": ("web/src/",),
    "proto": ("proto/",),
    "docs": ("docs/",),
}
CODE_LAYERS = tuple(LAYER_PATHS)
# the code layers a machine can accept (a page of docs/ is read by a person)
MACHINE_LAYERS = tuple(x for x in CODE_LAYERS if x != "docs")
ACCEPT_KINDS = ("test", "endpoint", "screenshot", "person")
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,19}$")
_TEST = re.compile(r"^(?:hub/tests/[\w./-]+\.py|web/src/[\w./-]+\.test\.tsx?)(?:::[\w.\[\]-]+)?$")
_ENDPOINT = re.compile(r"^(?:GET|POST|PUT|PATCH|DELETE)\s+/api/\S+$")
TASK_CHARS = 8000
MAP_CHARS = 12000

# (program, inputs) -> (answer, model), as issue_investigation.Ask
Ask = Callable[[str, dict[str, Any]], Awaitable[tuple[str, str]]]
# paths -> their live texts (None: no such file); a path left out could not be read
Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]


@dataclass
class Subtask:
    id: str
    title: str
    goal: str
    layer: str
    files: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    new_files: list[str] = field(default_factory=list)
    accept: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)


@dataclass
class Decomposition:
    summary: str
    subtasks: list[Subtask]

    def order(self) -> list[str]:
        """The ids in an order that runs every sub-task after its dependencies (stable: among the
        ready ones, the order of the answer)."""
        return topological([(s.id, s.depends_on) for s in self.subtasks]) or []

    def as_json(self) -> dict[str, Any]:
        return {"summary": self.summary, "subtasks": [asdict(s) for s in self.subtasks]}


@dataclass
class Outcome:
    decomposition: Decomposition | None = None
    problems: list[str] = field(default_factory=list)  # of the last answer, when refused
    answers: list[str] = field(default_factory=list)  # every answer as written
    model: str = ""


def topological(nodes: list[tuple[str, list[str]]]) -> list[str] | None:
    """The ids of ``nodes`` (id, dependencies) in a runnable order, or ``None`` when they have a
    cycle. Dependencies on unknown ids are ignored here (:func:`check` reports them)."""
    known = {n for n, _ in nodes}
    deps = {n: {d for d in ds if d in known and d != n} for n, ds in nodes}
    done: list[str] = []
    while len(done) < len(nodes):
        ready = [n for n, _ in nodes if n not in done and deps[n] <= set(done)]
        if not ready:
            return None
        done.append(ready[0])
    return done


def _in_cycle(nodes: list[tuple[str, list[str]]]) -> list[str]:
    """The ids that cannot run because of a cycle (on one or depending on one)."""
    known = {n for n, _ in nodes}
    deps = {n: {d for d in ds if d in known and d != n} for n, ds in nodes}
    done: set[str] = set()
    changed = True
    while changed:
        changed = False
        for n, _ in nodes:
            if n not in done and deps[n] <= done:
                done.add(n)
                changed = True
    return [n for n, _ in nodes if n not in done]


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [" ".join(str(v).split()) for v in value if isinstance(v, str | int) and str(v).strip()]


def _path_ok(path: str) -> bool:
    return (
        bool(path)
        and not path.startswith("/")
        and ".." not in path.split("/")
        and "\\" not in path
        and "//" not in path
    )


def _criterion(text: str) -> tuple[str, str]:
    """``(kind, what)`` of a criterion: "Test : x" is a test like "test:x"."""
    kind, _, rest = text.partition(":")
    return kind.strip().lower(), rest.strip()


def _accept_problem(text: str) -> str:
    kind, rest = _criterion(text)
    if kind not in ACCEPT_KINDS or not rest:
        return f"{text!r} is not one of {', '.join(k + ':…' for k in ACCEPT_KINDS)}"
    if kind == "test" and not _TEST.match(rest):
        return f"{text!r}: a test is hub/tests/<file>.py or web/src/<file>.test.tsx (::name)"
    if kind == "endpoint" and not _ENDPOINT.match(rest):
        return f"{text!r}: an endpoint is a method and a path under /api/, e.g. GET /api/x"
    if kind == "screenshot" and not rest.startswith("/"):
        return f"{text!r}: a screenshot names a route of the GUI, e.g. /projects"
    return ""


def parse(text: str) -> tuple[dict[str, Any] | None, list[Subtask], list[str]]:
    """``(document, sub-tasks, problems of form)`` of an answer; the checks that need the code
    are :func:`check`'s."""
    from topcoat_hub.issue_fixes import _json_object  # the tolerant reader, as for fix plans

    doc = _json_object(text or "")
    if doc is None:
        return None, [], ["the answer holds no JSON object"]
    raw = doc.get("subtasks")
    if not isinstance(raw, list) or not raw:
        return doc, [], ["the answer has no sub-tasks"]
    problems: list[str] = []
    if len(raw) > MAX_SUBTASKS:
        problems.append(f"{len(raw)} sub-tasks: at most {MAX_SUBTASKS} per large task")
    subs: list[Subtask] = []
    seen: set[str] = set()
    for n, s in enumerate(raw, 1):
        if not isinstance(s, dict):
            problems.append(f"sub-task {n} is not an object")
            continue
        sid = str(s.get("id") or "").strip()
        name = f"sub-task {sid or n}"
        if not _ID.match(sid):
            problems.append(f"{name}: the id is a short name such as s1")
        elif sid in seen:
            problems.append(f"{name}: the id stands twice")
        seen.add(sid)
        sub = Subtask(
            id=sid or str(n),
            title=" ".join(str(s.get("title") or "").split())[:200],
            goal=" ".join(str(s.get("goal") or "").split())[:500],
            layer=str(s.get("layer") or "").strip().lower(),
            files=list(dict.fromkeys(_strings(s.get("files")))),
            symbols=list(dict.fromkeys(_strings(s.get("symbols")))),
            new_files=list(dict.fromkeys(_strings(s.get("new_files")))),
            accept=_strings(s.get("accept")),
            depends_on=list(dict.fromkeys(_strings(s.get("depends_on")))),
        )
        if not sub.title:
            problems.append(f"{name}: it has no title")
        if not sub.goal:
            problems.append(f"{name}: it has no goal")
        if sub.layer not in LAYERS:
            problems.append(f"{name}: the layer is one of {', '.join(LAYERS)}, not {sub.layer!r}")
        subs.append(sub)
    return doc, subs, problems


def _layer_problems(sub: Subtask) -> list[str]:
    name = f"sub-task {sub.id}"
    problems: list[str] = []
    if sub.layer not in LAYERS:
        return problems  # parse reported it
    if sub.layer not in CODE_LAYERS:
        if sub.files or sub.new_files:
            problems.append(f"{name}: a {sub.layer} sub-task changes no file; make it a code layer")
        return problems
    if not sub.files and not sub.new_files:
        problems.append(f"{name}: a {sub.layer} sub-task names the files it changes")
    if len(sub.files) > MAX_SUBTASK_FILES:
        problems.append(
            f"{name}: {len(sub.files)} files, at most {MAX_SUBTASK_FILES}: cut it in two"
        )
    places = LAYER_PATHS[sub.layer]
    for path in [*sub.files, *sub.new_files]:
        if not _path_ok(path):
            problems.append(f"{name}: {path!r} is not a path in the repository")
        elif not path.startswith(places):
            hint = ""
            if places == HUB_ROOTS and path.startswith("hub/") and not path.startswith("hub/src/"):
                hint = f"; did you mean hub/src/topcoat_hub/{path.removeprefix('hub/')}?"
            problems.append(
                f"{name}: {path} is not under {' or '.join(places)} (layer {sub.layer}); a "
                f"sub-task stays in one layer{hint}"
            )
    return problems


def _stem(path: str) -> tuple[str, str]:
    folder, _, base = path.rpartition("/")
    return folder, base.rsplit(".", 1)[0]


def twin_problems(subs: list[Subtask], existing: set[str] | frozenset[str]) -> list[str]:
    """A new file beside an existing one whose name it extends (``api/kb_read.py`` next to
    ``api/kb.py``) is most likely that file's feature built a second time (live 2026-12-17, 2.63:
    the read API planned new although ``/api/kb`` existed). The sub-task extends the existing file
    instead. ``existing`` is what the hub knows exists (the map of the task)."""
    problems: list[str] = []
    for sub in subs:
        for path in sub.new_files:
            folder, stem = _stem(path)
            for have in sorted(existing):
                h_folder, h_stem = _stem(have)
                if h_folder == folder and stem != h_stem and stem.startswith(h_stem + "_"):
                    problems.append(
                        f"sub-task {sub.id}: {path} looks like a second {have}; extend {have} "
                        "(name it in files) unless the task really needs a new module"
                    )
                    break
    return problems


def _is_test(path: str) -> bool:
    return path.startswith("hub/tests/") or re.search(r"\.test\.tsx?$", path) is not None


def _test_files(sub: Subtask) -> list[str]:
    """The files its ``test:`` criteria name (only the well-formed ones)."""
    tests = [rest for kind, rest in map(_criterion, sub.accept) if kind == "test"]
    return list(dict.fromkeys(t.partition("::")[0] for t in tests if _TEST.match(t)))


def _accept_problems(sub: Subtask) -> list[str]:
    """What is wrong with a sub-task's criteria, and whether it is a sub-task at all (#985)."""
    name = f"sub-task {sub.id}"
    problems = [f"{name}: {why}" for a in sub.accept if (why := _accept_problem(a))]
    if not sub.accept:
        problems.append(f"{name}: it has no acceptance criterion")
    elif sub.layer in MACHINE_LAYERS and all(_criterion(a)[0] == "person" for a in sub.accept):
        problems.append(
            f"{name}: only a person can accept it; a sub-task of layer {sub.layer} needs a "
            "criterion a machine can check (test:, endpoint: or screenshot:)"
        )
    if (
        sub.layer in CODE_LAYERS
        and sub.files
        and all(_is_test(p) for p in sub.files)
        and not sub.new_files
        and not sub.symbols
    ):
        problems.append(
            f"{name}: it changes nothing; running tests is the acceptance of the sub-tasks it "
            "checks, not a sub-task"
        )
    return problems


def _files_before(sub: Subtask, by_id: Mapping[str, Subtask]) -> set[str]:
    """The new files that are there once ``sub`` is done: its own and those of the sub-tasks it
    depends on, directly or not."""
    seen: set[str] = set()
    todo = [sub]
    files: set[str] = set()
    while todo:
        s = todo.pop()
        if s.id in seen:
            continue
        seen.add(s.id)
        files.update(s.new_files)
        todo += [by_id[d] for d in s.depends_on if d in by_id]
    return files


async def check(
    text: str,
    read: Read,
    *,
    outside: Mapping[str, Subtask] | None = None,
    taken: set[str] | frozenset[str] = frozenset(),
    existing: set[str] | frozenset[str] = frozenset(),
) -> tuple[Decomposition | None, list[str]]:
    """The decomposition an answer of ``decompose`` holds, or every problem that makes it none.
    A replan of one branch may depend on the sub-tasks that stay (``outside``, by id) and must not
    reuse an id the large task has had (``taken``)."""
    doc, subs, problems = parse(text)
    if doc is None:
        return None, problems
    for s in subs:
        if s.id in taken:
            problems.append(f"sub-task {s.id}: the id is used already; give a new one")
    by_id = {**(outside or {}), **{s.id: s for s in subs}}
    ids = set(by_id)
    for sub in subs:
        problems += _layer_problems(sub)
        problems += _accept_problems(sub)
        for d in sub.depends_on:
            if d == sub.id:
                problems.append(f"sub-task {sub.id}: it depends on itself")
            elif d not in ids:
                problems.append(f"sub-task {sub.id}: depends on {d!r}, which is not in the answer")
    problems += twin_problems(subs, existing)
    nodes = [(s.id, s.depends_on) for s in subs]
    if subs and topological(nodes) is None:
        stuck = [n for n in _in_cycle(nodes) if n in ids]
        problems.append(f"the dependencies form a cycle (sub-tasks {', '.join(stuck)})")
    # the code: one read of every path the answer names
    named = {p for s in subs for p in [*s.files, *s.new_files, *_test_files(s)]}
    paths = sorted(p for p in named if _path_ok(p))
    texts = await read(paths) if paths else {}
    for sub in subs:
        name = f"sub-task {sub.id}"
        for path in sub.files:
            if not _path_ok(path):
                continue
            if path not in texts:
                problems.append(f"{name}: {path} could not be read")
            elif texts[path] is None:
                problems.append(f"{name}: {path} does not exist (a new file goes in new_files)")
        for path in sub.new_files:
            if _path_ok(path) and texts.get(path) is not None:
                problems.append(f"{name}: {path} exists already (name it in files)")
        made = _files_before(sub, by_id)
        for path in _test_files(sub):
            if path in made or path in sub.files or isinstance(texts.get(path), str):
                continue
            if path not in texts:
                problems.append(f"{name}: {path} (accept) could not be read")
                continue
            later = next((s.id for s in by_id.values() if path in s.new_files), "")
            problems.append(
                f"{name}: its test {path} does not exist when it runs"
                + (
                    f" ({later} writes it, and {sub.id} does not depend on {later})"
                    if later
                    else ""
                )
                + "; name it in new_files of this sub-task or of one it depends on"
            )
        readable = {p: t for p in sub.files if isinstance(t := texts.get(p), str)}
        if not readable:
            continue  # nothing to look the symbols up in (reported above, or only new files)
        for sym in sub.symbols:
            found, near = False, []
            for path, body in readable.items():
                hits, close = code_symbols.find(path, body, sym)
                if hits:
                    found = True
                    break
                near += close
            if not found:
                hint = f"; nearest: {', '.join(dict.fromkeys(near))}" if near else ""
                problems.append(f"{name}: the symbol {sym!r} is not in {', '.join(readable)}{hint}")
    if problems:
        return None, problems
    summary = " ".join(str(doc.get("summary") or "").split())[:500]
    return Decomposition(summary, subs), []


_ROUTE = re.compile(r"/api/([a-z][a-z0-9_-]*)")
_DECISION = re.compile(r"\bD(\d{2,3})\b")


def hinted_files(text: str) -> list[str]:
    """Files a task text points at without naming them (live 2026-12-17, 2.63: "/api/kb" and
    "D145" in the text, no path, and the model planned the existing API anew): a route
    ``/api/<x>`` hints at ``api/<x>.py``, ``<x>_store.py`` and ``<x>.py`` of the hub, a decision
    ``D<n>`` at its page. The caller keeps the ones that exist."""
    out: list[str] = []
    for seg in _ROUTE.findall(text or ""):
        s = seg.replace("-", "_")
        out += [
            f"hub/src/topcoat_hub/api/{s}.py",
            f"hub/src/topcoat_hub/{s}_store.py",
            f"hub/src/topcoat_hub/{s}.py",
        ]
    out += [f"docs/decisions/D{n}.md" for n in _DECISION.findall(text or "")]
    return list(dict.fromkeys(out))


def feedback(problems: list[str], answer: str) -> str:
    """What the next try is told: its answer before and every problem of it."""
    return (
        "Your answer before was refused by the hub's check. Write it again and correct ALL of "
        "these problems (keep what was right):\n"
        + "\n".join(f"- {p}" for p in problems)
        + f"\n\nYour answer before:\n<<<\n{answer[:TASK_CHARS]}\n>>>"
    )


def _loggable(problem: str, answer: str) -> str:
    """A problem without what the model wrote: the hub's log gets the reason, never the content of
    the large task (issue 2.68). The values come from the answer the problem is about, because the
    problem's own punctuation does not say where an id or a path ends: both may be any text."""
    _, subs, _ = parse(answer)
    names = [n for s in subs if problem.startswith(n := f"sub-task {s.id}: ")]
    if names:
        problem = "a sub-task: " + problem.removeprefix(max(names, key=len))
    values: set[str] = set()
    for s in subs:
        paths = [*s.files, *s.new_files, *_test_files(s)]
        values.update(paths)
        values.update(repr(v) for v in [*paths, *s.symbols, *s.accept, *s.depends_on, s.layer])
    for value in sorted(values, key=len, reverse=True):
        problem = problem.replace(value, "…")
    return problem


async def decompose(
    ask: Ask,
    read: Read,
    task: str,
    repo_map: str,
    contract: str,
    *,
    hint: str = "",
    tries: int = TRIES,
    outside: Mapping[str, Subtask] | None = None,
    taken: set[str] | frozenset[str] = frozenset(),
    existing: set[str] | frozenset[str] = frozenset(),
    large_id: uuid.UUID | None = None,
) -> Outcome:
    """Up to ``tries`` runs of ``decompose``: each answer checked, the next one told every problem
    of the one before. ``hint`` goes in front of the feedback (a replan says its branch there);
    ``large_id`` names the large task in the log when every answer was refused."""
    out = Outcome()
    note = hint
    for _ in range(max(1, tries)):
        answer, model = await ask(
            PROGRAM,
            {
                "task": task[:TASK_CHARS],
                "map": repo_map[:MAP_CHARS] or "(no map: the workshop could not be read)",
                "contract": contract,
                "feedback": note,
            },
        )
        out.answers.append(answer)
        out.model = model or out.model
        found, problems = await check(answer, read, outside=outside, taken=taken, existing=existing)
        if found is not None:
            out.decomposition, out.problems = found, []
            return out
        out.problems = problems
        note = "\n\n".join(p for p in (hint, feedback(problems, answer)) if p)
    if out.decomposition is None and out.problems:
        log.warning(
            "decomposition refused: large task %s, %d problem(s), first: %s",
            large_id or "-",
            len(out.problems),
            _loggable(out.problems[0], out.answers[-1]),
        )
    return out


def as_text(dec: Decomposition) -> str:
    """The decomposition as JSON text (what a node keeps, what the view reads)."""
    return json.dumps(dec.as_json(), ensure_ascii=False, indent=2)
