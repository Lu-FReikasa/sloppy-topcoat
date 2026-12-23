"""The missing sentences of the handbook, written by the hub's own agent (D107, amended).

A page of the handbook lists the controls nobody has described (``handbook.undescribed``: new ones,
and those whose name is another one than the sentence was written for). A run of ``issue_handbook``
(started by an admin's click on that page) takes the list of one window:

1. The hub reads the code behind each control from the workshop's live copy: the component around
   its catalogue key, the handler it calls, the request of that handler and the hub's route.
2. ``handbook_describe`` writes a sentence per control in English and German, or says that the code
   does not show what the control does. The hub checks the form (:func:`fault`).
3. ``handbook_check`` holds every sentence against the same code. What it refuses is written once
   more with the reason, and stays open when that is refused too.

The result is a fix draft (issue_fixes.py) that changes one file, ``proto/ui/handbook/<view>.json``,
and only sentences in it: the hub builds the file, no model does. It goes the way of every draft: a
person reads the diff, applies and tests it, and rolls it out with a second click."""

import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select

from topcoat_hub import code_symbols, handbook
from topcoat_hub.gui_map import _HELP_CHARS
from topcoat_hub.models import IssueFix, Project, ProjectNode
from topcoat_hub.project_programs import HANDBOOK_PROGRAM
from topcoat_hub.task_run import run_of

WRITE = "handbook_describe"
CHECK = "handbook_check"
FOLDER = "proto/ui/handbook/"
WEB, CLIENT, ROUTES = "web/src", "web/src/api/client.ts", "hub/src/topcoat_hub/api"

MAX_CONTROLS = 24  # of one run; the rest stays on the list for the next one
BATCH = 6  # controls of one question to the model
ROUNDS = 2  # a refused sentence is written once more
# not in the program's own text, which would take it for one of its variables
ASSISTANT = "Where a sentence speaks of the assistant, write {{assistantName}} for its name."
_GERMAN_CHARS = 300
# of one control: the places it stands at in the web's code, and each request and route it leads to
_PLACE_CHARS = 2400
_CALL_CHARS = 900
_AROUND = 9  # lines before and after the control's key
_PART_LINES = 30  # of a handler or a route
_HANDLERS = 3

Ask = Callable[[str, dict[str, Any]], Awaitable[tuple[str, str]]]
Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]
Search = Callable[[str, str], Awaitable[list[str]]]


@dataclass(frozen=True)
class Sentence:
    en: str
    de: str
    group: int  # the place of its group on the page, from 0


@dataclass
class Outcome:
    text: str | None = None  # the whole new file; None: nothing was written
    steps: list[str] = field(default_factory=list)  # the file after each sentence, one by one
    written: list[str] = field(default_factory=list)  # keys
    left: list[tuple[str, str]] = field(default_factory=list)  # (key, why it stays open)
    waiting: int = 0  # controls past MAX_CONTROLS
    silent: str = ""  # what came instead of an answer (no model, no node); "": all answered


def path_of(view: str) -> str:
    return f"{FOLDER}{view}.json"


def view_of(paths: list[str]) -> str | None:
    """The window whose file a task names."""
    return next((PurePosixPath(p).stem for p in paths if p.startswith(FOLDER)), None)


def run_for(view: str) -> dict[str, Any]:
    """How the issue of a window is run (task_run.py)."""
    return {
        "application": "dev",
        "program": HANDBOOK_PROGRAM,
        "files": [path_of(view)],
        "result": ["Texts"],
    }


# --- the code behind a control -------------------------------------------------------------------

_HANDLER = re.compile(r"\bon[A-Z]\w*=\{([^\n]*)")
_NAME = re.compile(r"\b[A-Za-z_]\w{2,}\b")
_CALL = re.compile(r"\bapi\s*\??\.\s*(\w+)\s*\(")
_ADDRESS = re.compile(r"[`\"'](/api/[^`\"'?\n]*)")
_INSERTED = re.compile(r"\$\{(?:[^{}]|\{[^{}]*\})*\}")
_TEST = re.compile(r"\.test\.tsx?$")


def _is_code(path: str) -> bool:
    return path.endswith((".tsx", ".ts")) and not _TEST.search(path)


def _literal(text: str) -> str:
    """``text`` for a regular expression of the workshop's search too, which has no ``\\-``."""
    return re.escape(text).replace("\\-", "-")


def key_patterns(key: str) -> list[str]:
    """How a key stands in the source: written out, or its last part put in by the code."""
    head, _, last = key.rpartition(".")
    out = [f"[\"'`]{_literal(key)}[\"'`]"]
    if head and last:
        out.append(f"`{_literal(head)}\\.\\$\\{{")
    return out


def _cut(lines: list[str], start: int, end: int) -> str:
    return "\n".join(lines[max(0, start) : min(end, len(lines))])


def _definition(path: str, text: str, name: str, limit: int = _PART_LINES) -> str:
    """The named place of a file, at most ``limit`` lines of it; "" when it has none."""
    found = [s for s in code_symbols.symbols(path, text) if s.name.rpartition(".")[2] == name]
    if not found or found[0].kind == code_symbols.IMPORTS:
        return ""
    return _cut(text.splitlines(), found[0].start, min(found[0].end, found[0].start + limit))


def around(path: str, text: str, key: str) -> str:
    """The lines around the control in its component, and the functions of the file it calls."""
    lines = text.splitlines()
    patterns = [re.compile(p) for p in key_patterns(key)]
    at = next((i for p in patterns for i, ln in enumerate(lines) if p.search(ln)), None)
    if at is None:
        return ""
    parts = [_cut(lines, at - _AROUND, at + _AROUND + 1)]
    names = [
        n
        for ln in lines[max(0, at - _AROUND) : at + _AROUND + 1]
        for m in _HANDLER.finditer(ln)
        for n in _NAME.findall(m.group(1))
    ]
    for name in dict.fromkeys(names):
        said = _definition(path, text, name)
        if said and said not in parts:
            parts.append(said)
        if len(parts) > _HANDLERS:
            break
    return "\n…\n".join(parts)


def route_pattern(address: str) -> tuple[str, str]:
    """``(regular expression, first part)`` of a request's address (``/api/sheets/${id}/copy``) for
    the decorator of the hub's route, whose router may hold the first parts of it."""
    parts = [p for p in _INSERTED.sub("{}", address).strip("/").split("/") if p][1:]
    if not parts:
        return "", ""
    said = ["\\{[^}]+\\}" if "{}" in p else _literal(p) for p in parts]
    inner = "".join(f"(/{p})?" for p in said[:-1])
    return f'"(/api)?{inner}/{said[-1]}"', parts[0].replace("-", "_")


async def _route(address: str, read: Read, search: Search) -> str:
    pattern, area = route_pattern(address)
    if not pattern:
        return ""
    files = await search(pattern, ROUTES)
    # other addresses end like it ("/{id}/copy"): the file of its own area, or the only one
    path = next((f for f in files if area in PurePosixPath(f).stem), None)
    path = path or (files[0] if len(files) == 1 else None)
    text = (await read([path])).get(path) if path else None
    if not path or not text:
        return ""
    lines = text.splitlines()
    at = next((i for i, ln in enumerate(lines) if re.search(pattern, ln)), 0)
    return f"--- {path}\n{_cut(lines, at - 1, at + _PART_LINES)}"


async def code_of(key: str, read: Read, search: Search) -> str:
    """The code that shows what a control does; "" when its key stands nowhere."""
    files: list[str] = []
    for pattern in key_patterns(key):
        files = [f for f in await search(pattern, WEB) if _is_code(f)]
        if files:
            break
    parts = []
    texts = await read(files[:2])
    for path in files[:2]:
        shown = around(path, texts.get(path) or "", key)
        if shown:
            parts.append(f"--- {path}\n{shown}"[: _PLACE_CHARS // len(files[:2])])
    calls = list(dict.fromkeys(_CALL.findall("\n".join(parts))))[:2]
    if calls:
        client = (await read([CLIENT])).get(CLIENT) or ""
        for name in calls:
            request = _definition(CLIENT, client, name, 14)
            if not request:
                continue
            parts.append(f"--- {CLIENT}\n{request}"[:_CALL_CHARS])
            address = _ADDRESS.search(request)
            route = await _route(address.group(1), read, search) if address else ""
            if route:
                parts.append(route[:_CALL_CHARS])
    return "\n\n".join(parts)


# --- the sentences -------------------------------------------------------------------------------

_FIRST_GROUP = {"en": "Controls", "de": "Bedienelemente"}  # of a page that has none yet
_PUT_IN = re.compile(r"\{\{(.*?)\}\}")
_MARKUP = re.compile(r"[<>`]|https?://|\*\*|\n")


def fault(control: dict[str, Any], en: str, de: str) -> str | None:
    """Why a sentence cannot stand on the page, or None."""
    if not en or not de:
        return "a language is missing"
    if len(en) > _HELP_CHARS:
        return f"the English text has {len(en)} characters, at most {_HELP_CHARS} fit"
    if len(de) > _GERMAN_CHARS:
        return f"the German text has {len(de)} characters, at most {_GERMAN_CHARS} fit"
    if any(name != "assistantName" for name in _PUT_IN.findall(en + de)):
        return "only {{assistantName}} may stand in double braces"
    if _MARKUP.search(en) or _MARKUP.search(de):
        return "plain text only: no markup, no address, one paragraph"
    if en == de:
        return "the German text is the English one"
    if en.rstrip(".") == control["en"] or de.rstrip(".") == control["de"]:
        return "the text only repeats the name"
    return None


def with_sentences(
    text: str, controls: dict[str, dict[str, Any]], written: dict[str, Sentence]
) -> str:
    """The file of a page with the new sentences: a control that stands on it gets its new name and
    text where it is, a new one goes to the end of its group. Nothing else changes."""
    doc = json.loads(text)
    entries = {e["key"]: e for g in doc["groups"] for e in g["controls"]}
    for key, said in written.items():
        entry = entries.get(key)
        if entry is None:
            entry = {"key": key}
            groups = doc["groups"] = doc["groups"] or [{"title": _FIRST_GROUP, "controls": []}]
            groups[said.group if 0 <= said.group < len(groups) else -1]["controls"].append(entry)
        label = {"en": controls[key]["en"], "de": controls[key]["de"]}
        entry.update({"label": label, "en": said.en, "de": said.de})
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def _answered(text: str) -> dict[str, dict[str, Any]]:
    """The entries of a model's answer by their key."""
    from topcoat_hub.ui.theme_patch import parse_patch  # the same tolerant reader

    rows = (parse_patch(text or "") or {}).get("controls")
    if not isinstance(rows, list):
        return {}
    return {str(r.get("key")): r for r in rows if isinstance(r, dict)}


def _line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _shown(control: dict[str, Any], code: str, *more: str) -> str:
    names = f'{control["kind"]} "{control["en"]}" / "{control["de"]}"'
    return "\n".join([f"### {control['key']}", names, *more, code])


def _sorted(
    asked: dict[str, dict[str, Any]], rows: dict[str, dict[str, Any]]
) -> tuple[dict[str, Sentence], dict[str, str], dict[str, str]]:
    """``(sentences to look at, not shown by the code, refused by form)`` of one answer."""
    fresh: dict[str, Sentence] = {}
    unclear: dict[str, str] = {}
    refused: dict[str, str] = {}
    for key, control in asked.items():
        row = rows.get(key)
        if row is None:
            refused[key] = "the model gave no answer"
            continue
        if row.get("shown") is not True:
            unclear[key] = "the code does not show what it does"
            continue
        en, de = _line(row.get("en")), _line(row.get("de"))
        wrong = fault(control, en, de)
        if wrong:
            refused[key] = wrong
            continue
        group = row.get("group")
        fresh[key] = Sentence(en, de, group - 1 if isinstance(group, int) else -1)
    return fresh, unclear, refused


async def _batch(
    ask: Ask,
    about: str,
    groups: str,
    controls: dict[str, dict[str, Any]],
    code: dict[str, str],
    said: str,
) -> tuple[dict[str, Sentence], dict[str, str], str]:
    """``(sentences, why the others stay open, what came instead of an answer)`` of a few
    controls."""
    done: dict[str, Sentence] = {}
    unclear: dict[str, str] = {}  # the code does not show it: not asked again
    refused: dict[str, str] = {}
    silent = ""

    async def rows_of(program: str, inputs: dict[str, Any]) -> dict[str, dict[str, Any]]:
        nonlocal silent
        answer, _model = await ask(program, inputs)
        rows = _answered(answer)
        silent = "" if rows else _line(answer)[:300] or "no answer"
        return rows

    for _ in range(ROUNDS):
        asked = {k: c for k, c in controls.items() if k not in done and k not in unclear}
        if not asked:
            break
        hint = [ASSISTANT, *([said] if said else [])]
        if refused:
            hint.append("Your last answer for these was refused:")
            hint += [f"- {k}: {why}" for k, why in refused.items()]
        texts = "\n\n".join(_shown(c, code[k]) for k, c in asked.items())
        told = {"window": about, "groups": groups, "controls": texts, "hint": "\n".join(hint)}
        fresh, not_shown, refused = _sorted(asked, await rows_of(WRITE, told))
        unclear |= not_shown
        if not fresh:
            continue
        parts = [
            _shown(asked[k], code[k], f"SENTENCE (en): {s.en}", f"SENTENCE (de): {s.de}")
            for k, s in fresh.items()
        ]
        verdicts = await rows_of(CHECK, {"controls": "\n\n".join(parts)})
        for key, sentence in fresh.items():
            verdict = verdicts.get(key, {})
            if verdict.get("ok") is True:
                done[key] = sentence
            else:  # no verdict is no yes: a sentence nobody checked is not proposed
                refused[key] = _line(verdict.get("why")) or "the second look did not confirm it"
    return done, unclear | refused, silent


async def describe(
    ask: Ask, read: Read, search: Search, view: dict[str, Any], text: str, said: str = ""
) -> Outcome:
    """The sentences the page of ``view`` lacks, put into its file ``text``. ``said``: what a person
    wrote about an earlier draft."""
    source = handbook.Source.model_validate_json(text)
    todo = handbook.undescribed(source, view)
    out = Outcome(waiting=max(0, len(todo) - MAX_CONTROLS))
    controls: dict[str, dict[str, Any]] = {}
    code: dict[str, str] = {}
    for control in todo[:MAX_CONTROLS]:
        key = control["key"]
        code[key] = await code_of(key, read, search)
        if code[key]:
            controls[key] = control
        else:
            out.left.append((key, "its place in the code was not found"))
    groups = "\n".join(f"{n}. {g.title.en}" for n, g in enumerate(source.groups, start=1))
    about = f"{view['en']}: {source.about.en}"
    written: dict[str, Sentence] = {}
    keys = list(controls)
    for start in range(0, len(keys), BATCH):
        part = {k: controls[k] for k in keys[start : start + BATCH]}
        done, left, silent = await _batch(ask, about, groups, part, code, said)
        out.silent = silent or out.silent
        written |= done
        out.left += left.items()
    for key, sentence in written.items():
        out.steps.append(
            with_sentences(out.steps[-1] if out.steps else text, controls, {key: sentence})
        )
    if out.steps:
        out.text = out.steps[-1]
        handbook.Source.model_validate_json(out.text)
        out.written = list(written)
    return out


# --- the issue of a window -----------------------------------------------------------------------

# a draft in one of these states is over; in any other it waits for a click or is on its way
_OVER = ("failed", "discarded", "live", "rolled_back", "refused")


async def open_issue(
    sessionmaker: Any, user_id: uuid.UUID, view: str
) -> tuple[ProjectNode, str] | None:
    """The person's open issue for the texts of a window, and where it stands: ``running``,
    ``draft`` (a draft waits for the person) or ``open`` (it can be started again)."""
    async with sessionmaker() as db:
        nodes = await db.scalars(
            select(ProjectNode)
            .join(Project, Project.id == ProjectNode.project_id)
            .where(
                ProjectNode.user_id == user_id,
                # nothing can be started in a case that is closed or in the trash
                Project.trashed_at.is_(None),
                Project.status != "closed",
                ProjectNode.kind == "task",
                ProjectNode.trashed_at.is_(None),
                ProjectNode.status.not_in(("done", "dropped")),
                ProjectNode.run["program"].astext == HANDBOOK_PROGRAM,
            )
            .order_by(ProjectNode.created_at.desc())
        )
        node = next((n for n in nodes if view_of(run_of(n).paths()) == view), None)
        if node is None:
            return None
        if node.status == "in_progress":
            return node, "running"
        draft = await db.scalar(
            select(IssueFix.id)
            .where(
                IssueFix.user_id == user_id,
                IssueFix.issue_id == node.id,
                IssueFix.state.not_in(_OVER),
            )
            .limit(1)
        )
    return node, "draft" if draft else "open"


_WORDS = {
    "en": {
        "title": 'Handbook: describe the controls of "{window}"',
        "body": "The handbook page of this window has controls without an explanation. The agent "
        "reads the code behind them and drafts the texts. Nothing changes before you have read "
        "the draft and rolled it out.",
        "written": "Described: {names}.",
        "left": "Left open, because nothing sure can be said about them:",
        "waiting": "{count} more are still on the list. Start again after this draft is in.",
        "none": "No text was written, so there is no draft.",
    },
    "de": {
        "title": "Handbuch: Bedienelemente von „{window}“ beschreiben",
        "body": "Auf der Handbuchseite dieses Fensters stehen Bedienelemente ohne Erklärung. Der "
        "Agent liest den Code dahinter und entwirft die Texte. Es ändert sich nichts, bevor du "
        "den Entwurf gelesen und ausgerollt hast.",
        "written": "Beschrieben: {names}.",
        "left": "Offen gelassen, weil sich nichts Sicheres dazu sagen lässt:",
        "waiting": "{count} weitere stehen noch auf der Liste. Starte nach diesem Entwurf noch "
        "einmal.",
        "none": "Es wurde kein Text geschrieben, darum gibt es keinen Entwurf.",
    },
}


def issue_text(window: str, language: str) -> str:
    """The issue the click files: its first line is the title."""
    words = _WORDS["de" if language == "de" else "en"]
    return f"{words['title'].format(window=window)}\n\n{words['body']}"


def report(out: Outcome, view: dict[str, Any], language: str) -> str:
    """What the run did, for the issue."""
    language = "de" if language == "de" else "en"
    words = _WORDS[language]
    names = {c["key"]: c[language] for c in view["controls"]}
    parts = []
    if out.written:
        parts.append(words["written"].format(names=", ".join(names[k] for k in out.written)))
    else:
        parts.append(words["none"])
    if out.left:
        rows = "\n".join(f"- {names.get(k, k)}: {why}" for k, why in out.left)
        parts.append(f"{words['left']}\n{rows}")
    if out.waiting:
        parts.append(words["waiting"].format(count=out.waiting))
    return "\n\n".join(parts)
