"""The repair of a red draft in rounds (2026-12-11): a fresh context per round, not a new plan.

Live 2026-12-11 (issues 2.44-2.48, about fifteen drafts, none green): a red draft started the whole
``issue_steps`` again, a new plan from the live code, new steps and a new test, with the failed
draft only as text beside it. The faults were small and in the draft itself (a dataclass built
with the wrong fields five times, an unused unpacked name, a blank line with spaces), and every
new plan brought new ones. The maintainer: a fresh context should get the code that was written,
with its error, and repair it; an iterative process.

So a red draft is repaired in rounds. Each round is one fresh run of ``fix_repair`` that sees

- the task, short;
- the draft as it stands: each file it writes whole, and each file it edits as the edits leave it
  (whole when short, else the parts around the edits and the lines the error names);
- the failure: the lines of the test output that say what broke;
- the definitions of the names the failure names (``Plan.__init__() missing ...``, ``'X' object has
  no attribute ...``, ``cannot import name ...``), read from the draft and the live code: the hub
  looks them up, the model does not have to guess them.

Its answer is edit blocks on the draft's files. The hub applies them to the draft, checks the
result without running anything (draft_checks) and asks once more with the reason when it does not
fit. The repaired draft then goes through the workshop like any other; red again, the next round
starts with the new error. The rounds stop when the same failure comes twice with the same values
or three times with others, when the last two drafts are the same or were refused for the same
reason (failure_print), or after
:data:`issue_fixes.REPAIR_ROUNDS` red drafts in a row; then the person decides. A round no model
answered is no draft: it is not counted, and only a second one right after it ends the repair.

Nothing here writes code anywhere: the result is a draft, applying it stays the person's click
(issue_fixes.py, D103)."""

from __future__ import annotations

import difflib
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from topcoat_hub import code_symbols, draft_checks, fix_examples, interfaces
from topcoat_hub.failure_print import NO_ANSWER
from topcoat_hub.fix_steps import (
    SAME_BLOCK,
    SAME_SYMBOL,
    Ask,
    Outcome,
    data_shapes,
    edit_diff,
    parse_blocks,
    render_test,
    symbol_edits,
    task_text,
    within_limit,
)
from topcoat_hub.issue_fixes import check_edits

Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]

PROGRAM = "fix_repair"
TASK_CHARS = 6000
FAILURE_CHARS = 4000
WHOLE_LINES = 300  # a file the draft writes or edits is shown whole up to this many lines
AROUND = 25  # else: lines on each side of an edit or a line the error names
DRAFT_CHARS = 40_000
FOCUS_SYMBOL_LINES = 150  # a changed function up to this long is shown whole
PICTURE_HEAD = 3  # "seen| " lines kept of every picture after the first: they say the numbers
DEFINITION_LINES = 40  # of one definition shown
DEFINITIONS_CHARS = 8000
MAX_NAMES = 8
ATTEMPTS_SHOWN = 4  # earlier rounds a repair is told of, the newest
ATTEMPT_CHARS = 700  # of one of them

# --- the failure ---------------------------------------------------------------------------------

# lines of a test log that say what broke (pytest, ruff, mypy, tsc, eslint, vitest, gofmt, go)
_TELLING = re.compile(
    r"^(?:FAILED|ERROR)\s|^E\s|Error\b|Exception\b|^\S+\.(?:py|tsx?):\d+(?::\d+)?:|"
    r"\berror\b|^\s*(?:×|FAIL)\s|^>\s|assert|"  # noqa: RUF001 (vitest)
    r"^gofmt(?:: |\|)|seen\| |^\s*--- FAIL: |^panic: |^\s*(?:vet: )?[\w./-]+\.go:\d+(?::\d+)?: ",
)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# records the code under test logged, not what broke
_LOG_RECORD = re.compile(r"^(?:ERROR|WARNING|INFO)\s+(?:\[|topcoat_hub\.)")


def failure_text(why: str, output: str) -> str:
    """What the repair is told about the failure: the reason and the lines of the output that
    say what broke (in their order, without repeats), else the end of the output."""
    lines = [_ANSI.sub("", ln).rstrip() for ln in (output or "").splitlines()]
    telling: list[str] = []
    for ln in lines:
        if not ln.strip() or not _TELLING.search(ln) or _LOG_RECORD.match(ln):
            continue
        # the diff of gofmt (run-tests.sh) needs its equal lines: two "}" are two lines of it
        # "seen|": what a test saw, a drawing or numbers; its equal lines belong to it
        if ln not in telling or ln.startswith("gofmt|") or "seen| " in ln:
            telling.append(ln)
    body = "\n".join(_one_picture(telling)) if telling else "\n".join(lines[-60:])
    text = f"{why}\n\n{body}".strip()
    if len(text) > FAILURE_CHARS:
        text = text[: FAILURE_CHARS // 4] + "\n[...]\n" + text[-(FAILURE_CHARS * 3) // 4 :]
    return text


def _one_picture(lines: list[str]) -> list[str]:
    """``lines`` with the first "seen| " block whole and of every later one only its head: the
    pictures filled the failure and pushed the other red tests out (live 2026-12-31: 82 to 94 % of
    the failure text)."""
    out: list[str] = []
    blocks = run = 0
    for ln in lines:
        if "seen| " not in ln:
            run = 0
            out.append(ln)
            continue
        run += 1
        blocks += run == 1
        if blocks == 1 or run <= PICTURE_HEAD:
            out.append(ln)
    return out


def _written(draft: Any) -> dict[str, list[str]]:
    """The lines a draft writes, by path."""
    out: dict[str, list[str]] = {}
    for f in draft.files or []:
        out.setdefault(f["path"], []).extend(f["content"].splitlines())
    for e in draft.edits or []:
        out.setdefault(e["path"], []).extend((e.get("new") or "").splitlines())
    return out


def _changed(before: Any, after: Any) -> str:
    """The lines a round took out and put in, against the draft before it."""
    old, new = _written(before), _written(after)
    out: list[str] = []
    for path in dict.fromkeys([*old, *new]):
        diff = difflib.unified_diff(old.get(path, []), new.get(path, []), lineterm="", n=0)
        lines = [ln for ln in list(diff)[2:] if not ln.startswith("@@")]
        if lines:
            out += [f"{path}:", *lines]
    return "\n".join(out)


def attempts(row: Sequence[Any]) -> str:
    """What the rounds before changed and what came of it (``row``: the red drafts in a row,
    oldest first), so a repair does not try the same again (live 2026-12-31: one value went
    16, 20, 10, 14, 10)."""
    told: list[str] = []
    for n in range(1, len(row)):
        changed = _changed(row[n - 1], row[n]) or "nothing: the answer did not fit the code"
        output = str((row[n].tests or {}).get("output") or "")
        saw = [ln.strip() for ln in output.splitlines() if ln.strip().startswith(("Assert", "E "))]
        result = "\n".join([str(row[n].error or "")[:200], *list(dict.fromkeys(saw))[:3]])
        keep = ATTEMPT_CHARS * 2 // 3
        told.append(
            f"Round {n} changed:\n{changed[:keep]}\nand got: {result[: ATTEMPT_CHARS - keep]}"
        )
    if not told:
        return ""
    head = "ALREADY TRIED, oldest first (the tests stayed red; do not repeat or undo blindly):"
    return "\n\n".join([head, *told[-ATTEMPTS_SHOWN:]])


# the names a failure is about, each a symbol the hub can look up
_NAME_PATTERNS = (
    re.compile(r"\b([A-Za-z_]\w*)\.__init__\(\)"),  # Plan.__init__() missing ...
    re.compile(r"\b([A-Za-z_]\w*)\(\) (?:got|missing|takes)\b"),  # f() got an unexpected ...
    re.compile(r"'([A-Za-z_]\w*)' object has no attribute"),  # 'ProjectNode' object has no ...
    re.compile(r"cannot import name '([A-Za-z_]\w*)'"),
    re.compile(r"module '[\w.]+' has no attribute '([A-Za-z_]\w*)'"),
    re.compile(r"\b([A-Z]\w*)\(\.\.\.\) (?:has no field|misses|takes at most)"),  # draft_checks
    re.compile(r"\b([A-Za-z_]\w*)\(\) takes no keyword argument"),  # draft_checks
    re.compile(r"\b([A-Z]\w*) has no attribute\b"),  # draft_checks
    # mypy: "FixService" has no attribute "_sleep" (live 2026-12-12, 2.53: the repair never saw the
    # class and wrote the same invented attributes twice)
    re.compile(r'"([A-Za-z_]\w*)" has no attribute\b'),
    # mypy: Missing positional arguments "code", "message" in call to "ToolError" (live
    # 2026-12-12, 2.54)
    re.compile(r'(?:in call|[Aa]rgument \S+) to "([A-Za-z_]\w*)"'),
    re.compile(r'(?:[Aa]rgument|arguments?) "\w+" (?:in call to|for) "([A-Za-z_]\w*)"'),
)
_NOT_NAMES = {"object", "str", "int", "dict", "list", "tuple", "NoneType", "type", "module"}


def named_symbols(text: str) -> list[str]:
    """The names of classes and functions a failure is about, in the order it names them."""
    found: list[str] = []
    for line in (text or "").splitlines():
        for pattern in _NAME_PATTERNS:
            for m in pattern.finditer(line):
                name = m.group(1)
                if name not in _NOT_NAMES and not name.startswith("__") and name not in found:
                    found.append(name)
    return found[:MAX_NAMES]


# --- the definitions -----------------------------------------------------------------------------

_HUB_IMPORT = re.compile(r"^\s*from\s+(topcoat_hub(?:\.\w+)*)\s+import\s+\(?([^)#\n]*)", re.M)
_HUB_MODULE_IMPORT = re.compile(r"^\s*import\s+(topcoat_hub(?:\.\w+)+)", re.M)


def module_path(module: str) -> str:
    return "hub/src/" + module.replace(".", "/") + ".py"


def imported_modules(texts: dict[str, str]) -> dict[str, str]:
    """``name -> module path`` of the hub names the draft's Python files import (``from
    topcoat_hub.x import A`` gives A; ``from topcoat_hub import x`` gives the module x)."""
    out: dict[str, str] = {}
    for path, text in texts.items():
        if not path.endswith(".py"):
            continue
        for m in _HUB_IMPORT.finditer(text):
            for part in m.group(2).split(","):
                name = part.strip().split(" as ")[0].strip()
                if not name:
                    continue
                if m.group(1) == "topcoat_hub":
                    out.setdefault(name, module_path(f"topcoat_hub.{name}"))
                else:
                    out.setdefault(name, module_path(m.group(1)))
        for m in _HUB_MODULE_IMPORT.finditer(text):
            out.setdefault(m.group(1).rsplit(".", 1)[-1], module_path(m.group(1)))
    return out


def definition_of(path: str, text: str, name: str) -> str | None:
    """The head of the definition of ``name`` in ``text`` (a class with its fields, a function
    with its signature and docstring), or ``None`` when the file does not define it."""
    found, _ = code_symbols.find(path, text, name)
    found = [s for s in found if s.kind in ("class", "function", "method")]
    if len(found) != 1:
        return None
    sym = found[0]
    lines = text.splitlines()[sym.start : sym.end]
    if sym.kind == "class" and len(lines) > DEFINITION_LINES and "." not in sym.name:
        # a long class by its outline: all its attributes and method signatures, not only its
        # first lines (live 2026-12-12, 2.53: three repairs of "FixService has no attribute
        # _node_service" saw 40 lines of a class of 1000 and guessed the same names again)
        got = interfaces.class_outline(text, sym.name)
        if got is not None:
            return f"### {name} ({path}, line {sym.start + 1}, outline)\n{got}"
    if sym.kind != "class":
        # the signature up to its colon, and the docstring
        head: list[str] = []
        for ln in lines:
            head.append(ln)
            if ln.rstrip().endswith(":") and not ln.lstrip().startswith("@"):
                break
        rest = lines[len(head) : len(head) + 15]
        if rest and rest[0].strip().startswith(('"""', "'''")):
            quote = rest[0].strip()[:3]
            for k, ln in enumerate(rest):
                head.append(ln)
                s = ln.strip()
                if (k == 0 and len(s) >= 6 and s.endswith(quote)) or (k > 0 and s.endswith(quote)):
                    break
        lines = head
    if len(lines) > DEFINITION_LINES:
        lines = [*lines[:DEFINITION_LINES], "    ..."]
    return f"### {name} ({path}, line {sym.start + 1})\n" + "\n".join(lines)


async def definitions(names: list[str], state: dict[str, str | None], read: Read) -> str:
    """The definitions of ``names``: from the files as the draft leaves them, else from the hub
    modules the draft imports them from (live code)."""
    if not names:
        return ""
    texts = {p: t for p, t in state.items() if t is not None}
    shown: list[str] = []
    missing: list[str] = []
    for name in names:
        hit = next(
            (d for p, t in texts.items() if (d := definition_of(p, t, name)) is not None), None
        )
        if hit is None:
            missing.append(name)
        else:
            shown.append(hit)
    if missing:
        where = imported_modules(texts)
        paths = sorted({where[n] for n in missing if n in where} - set(texts))
        live = await read(paths) if paths else {}
        for name in missing:
            path = where.get(name)
            text = (texts.get(path) or live.get(path)) if path else None
            hit = definition_of(path, text, name) if path and text else None
            if hit is not None:
                shown.append(hit)
    out = "\n\n".join(shown)
    return out[:DEFINITIONS_CHARS]


_NO_NAME = re.compile(r"\b(topcoat_hub(?:\.\w+)+) has no (\w+)")
MAX_MODULES = 3


async def module_offers(failure: str, state: dict[str, str | None], read: Read) -> str:
    """For each "<module> has no <name>" of the failure (draft_checks.import_problems): what the
    module offers instead (interfaces.module_outline). Live 2026-12-15 (2.56): three repairs of
    "topcoat_hub.sheets.chords has no transpose" guessed ``transpose_chord`` each time; the module
    has ``Chord.transpose``."""
    wanted: dict[str, str] = {}
    for m in _NO_NAME.finditer(failure or ""):
        wanted.setdefault(module_path(m.group(1)), m.group(2))
    paths = list(wanted)[:MAX_MODULES]
    if not paths:
        return ""
    need = [p for p in paths if state.get(p) is None]
    live = await read(need) if need else {}
    parts = []
    for path in paths:
        text = state.get(path) or live.get(path)
        got = interfaces.module_outline(text) if text else None
        if got:
            parts.append(f"### {path} has no {wanted[path]}; it offers (use one of these)\n{got}")
    return "\n\n".join(parts)


# --- the draft as it stands ----------------------------------------------------------------------


def _lines_named(path: str, failure: str) -> list[int]:
    """The line numbers (1-based) the failure names in ``path``."""
    name = re.escape(path.rsplit("/", 1)[-1])
    return [int(m.group(1)) for m in re.finditer(rf"{name}:(\d+)", failure)]


def _excerpt(text: str, centres: list[int]) -> str:
    lines = text.splitlines()
    keep: set[int] = set()
    for c in centres or [0]:
        keep.update(range(max(c - AROUND, 0), min(c + AROUND + 1, len(lines))))
    out: list[str] = []
    last = -2
    for i in sorted(keep):
        if i != last + 1:
            out.append(f"[... from line {i + 1}]")
        out.append(lines[i])
        last = i
    return "\n".join(out)


CUT = "\n[... the middle of this file is left out ...]\n"


def _within(parts: list[str], budget: int) -> list[str]:
    """``parts`` in ``budget`` characters: short ones whole, the long ones share what is left, each
    with its start and its end. A cut at the end of the whole draft took away its last file."""
    share: dict[int, int] = {}
    left = budget
    for n, i in enumerate(sorted(range(len(parts)), key=lambda i: len(parts[i]))):
        share[i] = min(len(parts[i]), left // (len(parts) - n))
        left -= share[i]
    out: list[str] = []
    for i, part in enumerate(parts):
        keep = max(share[i] - len(CUT), 0)
        short = len(part) <= share[i]
        out.append(part if short else part[: keep // 2] + CUT + part[len(part) - keep // 2 :])
    return out


def _changed_lines(text: str, edits: list[dict[str, str]]) -> list[int]:
    """The 0-based lines of ``text`` the ``edits`` wrote."""
    found: list[int] = []
    for e in edits:
        new = (e.get("new") or "").strip("\n")
        at = text.find(new) if new else -1
        if at >= 0:
            start = text.count("\n", 0, at)
            found += range(start, start + new.count("\n") + 1)
    return found


def _focus(path: str, text: str, changed: list[int], named: list[int]) -> str:
    """What the repair must see of a file that does not fit: its start, the whole functions it
    changed or the failure names, else the lines around them."""
    lines = text.splitlines()
    symbols = [s for s in code_symbols.symbols(path, text) if s.kind != code_symbols.IMPORTS]
    keep: set[int] = set(range(min(len(lines), AROUND // 2)))
    for at in [*changed, *named]:
        around = [s for s in symbols if s.start <= at < s.end and s.lines <= FOCUS_SYMBOL_LINES]
        if around:
            best = min(around, key=lambda s: s.lines)
            keep.update(range(best.start, min(best.end, len(lines))))
        else:
            keep.update(range(max(at - AROUND // 4, 0), min(at + AROUND // 4 + 1, len(lines))))
    out: list[str] = []
    last = -1
    for i in sorted(keep):
        if i != last + 1:
            out.append(f"[... from line {i + 1}]")
        out.append(lines[i])
        last = i
    return "\n".join(out)


def draft_view(
    edits: list[dict[str, str]],
    files: list[dict[str, str]],
    state: dict[str, str | None],
    failure: str,
) -> str:
    """The draft as the repair sees it: the files it writes, whole; the files it edits as the edits
    leave them, whole when short, else around the edits and the lines the failure names. When that
    does not fit, the edited files give way to their changed and named functions, the longest
    first (live 2026-12-31: in 10 of 16 repairs the function to repair was cut out)."""
    parts: list[str] = []
    for f in files:
        text = f["content"]
        if len(text.splitlines()) > WHOLE_LINES:
            text = _excerpt(text, [n - 1 for n in _lines_named(f["path"], failure)])
        parts.append(f"### {f['path']} (a NEW file of the draft)\n{text}")
    narrow: dict[int, str] = {}
    for path in dict.fromkeys(e["path"] for e in edits):
        now = state.get(path)
        if now is None:
            continue
        mine = [e for e in edits if e["path"] == path]
        named = [n - 1 for n in _lines_named(path, failure)]
        changed = _changed_lines(now, mine)
        text = now
        if len(now.splitlines()) > WHOLE_LINES:
            text = _excerpt(now, [*named, *changed])
        head = f"### {path} (an existing file, as the draft's edits leave it)\n"
        changes = "\n".join(edit_diff(e) for e in mine if "old" in e)
        tail = f"\n\n(the draft's changes to it:)\n{changes}"
        narrow[len(parts)] = head + _focus(path, now, changed, named) + tail
        parts.append(head + text + tail)
    budget = DRAFT_CHARS - 2 * len(parts)
    for i in sorted(narrow, key=lambda i: -len(parts[i])):
        if sum(map(len, parts)) <= budget:
            break
        if len(narrow[i]) < len(parts[i]):
            parts[i] = narrow[i]
    return "\n\n".join(_within(parts, budget))


# --- files the failure names beyond the draft -----------------------------------------------------

_NAMED_TEST = re.compile(r"\b(?:hub/)?(tests/test_\w+\.py)\b")
MAX_NAMED_TESTS = 3
_ASSERTION = re.compile(r"^\s*(?:assert\b|with pytest\.raises)|\.assert_\w+\(", re.M)


def named_tests(failure: str, own: set[str]) -> list[str]:
    """The existing test files the failure names that are not the draft's: a red test there often
    means a fake of it must learn what the change asks of it (live 2026-12-12, 2.53: ``FakeTools``
    had no ``sessions``, and the repair could neither see nor extend it)."""
    found = dict.fromkeys(f"hub/{m.group(1)}" for m in _NAMED_TEST.finditer(failure))
    return [p for p in found if p not in own][:MAX_NAMED_TESTS]


def weakened(before: str, after: str) -> bool:
    """Whether an edit takes assertions out of an existing test."""
    return len(_ASSERTION.findall(after)) < len(_ASSERTION.findall(before))


# --- the answer ----------------------------------------------------------------------------------

_HEADER = re.compile(r"^\s*#{2,4}\s*`?([\w][\w./-]*\.\w+)`?(?:\s.*)?$")


def parse_repair(
    answer: str, paths: list[str], texts: dict[str, str]
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[str]]:
    """``(edits, files, problems)`` of a repair's answer: edit blocks under ``### <path>`` lines.
    A block without a path (or with one the draft does not have) goes to the one file whose text
    holds its old text exactly once."""
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in (answer or "").splitlines():
        m = _HEADER.match(line)
        if m:
            sections.append((m.group(1), []))
        else:
            sections[-1][1].append(line)
    edits: list[dict[str, str]] = []
    files: list[dict[str, str]] = []
    problems: list[str] = []
    for path, body in sections:
        chunk = "\n".join(body)
        if not chunk.strip():
            continue
        found, contents, bad = parse_blocks(chunk, path or "?")
        # a block that changes nothing is left out, like an unchanged symbol (live 2026-12-12,
        # 2.54: four of them threw the whole repair away)
        problems += [b for b in bad if not b.endswith(SAME_BLOCK)]
        for e in found:
            target = e["path"]
            if target not in paths:
                old = e.get("old") or ""
                fits = [p for p in paths if old and texts.get(p, "").count(old) == 1]
                if len(paths) == 1 and "symbol" in e:
                    fits = paths
                if len(fits) != 1:
                    problems.append(
                        "an edit block names no file of the draft; put '### <path>' above it "
                        f"(the draft's files: {', '.join(paths)})"
                    )
                    continue
                target = fits[0]
            edits.append({**e, "path": target})
        for content in contents:
            if path in paths:
                files.append({"path": path, "content": content})
            else:
                problems.append(
                    f"a FILE block for {path or 'no path'}: a repair rewrites only the draft's own "
                    f"files ({', '.join(paths)})"
                )
    if not edits and not files and not problems:
        problems.append(
            "the answer has no edit block (### <path>, then <<<<<<< OLD ... ======= ... "
            ">>>>>>> NEW)"
        )
    return edits, files, problems


# --- one round -----------------------------------------------------------------------------------


async def _apply(
    answer: str,
    base_edits: list[dict[str, str]],
    base_files: list[dict[str, str]],
    live: dict[str, str | None],
    state: dict[str, str | None],
    read: Read,
    tests: list[str],
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[str], list[str]]:
    """The draft with the answer applied: ``(edits, files, problems, notes)``. ``tests``: existing
    test files the failure names, open to edits that keep their assertions."""
    own = {f["path"]: f["content"] for f in base_files}
    edited = list(dict.fromkeys(e["path"] for e in base_edits))
    paths = [*own, *[p for p in edited if p not in own]]
    paths += [p for p in tests if p not in paths]
    texts = {p: (own.get(p) if p in own else state.get(p)) or "" for p in paths}
    edits, rewritten, problems = parse_repair(answer, paths, texts)
    if problems:
        return base_edits, base_files, problems, []
    new_own = dict(own)
    for f in rewritten:
        new_own[f["path"]] = f["content"]
    more: list[dict[str, str]] = []
    for path in dict.fromkeys(e["path"] for e in edits):
        mine = [e for e in edits if e["path"] == path]
        mine, bad = symbol_edits(mine, new_own.get(path, texts.get(path, "")), path)
        # a symbol written back as it is says nothing about the other blocks (live 2026-12-12,
        # 2.53: the fixed test was thrown away twice with it); an answer of only such blocks
        # still "changes nothing"
        problems += [b for b in bad if not b.endswith(SAME_SYMBOL)]
        if path in new_own:  # a file of the draft: its text changes
            _, misfit, after = check_edits(mine, {path: new_own[path]})
            problems += misfit
            if not misfit:
                new_own[path] = after[path] or ""
        else:
            more += mine
    all_edits = [*base_edits, *more]
    _, misfit, after = check_edits(all_edits, live)
    problems += misfit
    if problems:
        return base_edits, base_files, problems, []
    files = [{"path": p, "content": t} for p, t in new_own.items()]
    if all_edits == base_edits and files == base_files:
        return base_edits, base_files, ["the answer changes nothing"], []
    # the draft as it will stand, read without running anything
    notes: list[str] = []
    standing: dict[str, str] = {}
    for f in files:
        text, dropped = draft_checks.without_unused_imports(f["path"], f["content"])
        text, tidied = draft_checks.tidy(f["path"], text)
        text, emptied = draft_checks.without_test_secrets(
            f["path"], text, live.get(f["path"]) or ""
        )
        notes += tidied + ([f"{f['path']}: unused imports removed"] if dropped else [])
        notes += [emptied] if emptied else []
        f["content"] = text
        standing[f["path"]] = text
    edited = list(dict.fromkeys(e["path"] for e in all_edits))
    problems += [
        f"{p}: an existing test keeps its assertions; extend its fake or fix the code instead"
        for p in tests
        if weakened(live.get(p) or "", after.get(p) or "")
    ]
    for path in edited:
        if after.get(path) is not None:
            standing[path] = after[path] or ""
    all_edits, added, imported = draft_checks.add_missing_imports(all_edits, files, after)
    notes += imported
    for f in files:
        f["content"] = added.get(f["path"], f["content"])
    standing.update(added)

    async def read_now(want: list[str]) -> dict[str, str | None]:
        fresh = [p for p in want if p not in standing]
        got = await read(fresh) if fresh else {}
        return {
            p: standing[p] if p in standing else got[p] for p in want if p in standing or p in got
        }

    for path, text in standing.items():
        problems += draft_checks.file_problems(
            path, text, new=path in new_own, before=live.get(path) if path not in new_own else None
        )
    problems += await draft_checks.import_problems(standing, read_now)
    problems += await draft_checks.attribute_problems(
        standing, read_now, {p: live.get(p) for p in standing if p not in new_own}
    )
    return all_edits, files, problems, notes


def _no_answer(answer: str, model: str) -> bool:
    """Whether no model wrote ``answer``: it is empty or says why the run failed
    (project_runs._asker), and names no model."""
    return not model and (not answer.strip() or answer.startswith(f"(the run of {PROGRAM} failed"))


async def component_setup(
    edits: list[dict[str, str]],
    files: list[dict[str, str]],
    state: dict[str, str | None],
    failure: str,
    about: str,
    read: Read,
    search: fix_examples.Search | None,
) -> str:
    """For a red component test the draft wrote itself: the fields of the edited component's
    types and an existing test that renders it (live 2027-01-02, issue 2.57: five rounds saw
    neither and made up props and how to render it)."""
    red = [f["path"] for f in files if f["path"].endswith((".test.tsx", ".test.ts"))]
    if not any(p.rsplit("/", 1)[-1] in failure for p in red):
        return ""
    changed = [p for p in dict.fromkeys(e["path"] for e in edits) if p.endswith(".tsx")]
    parts = [
        f"### Types in {p}: build each object with exactly these fields\n" + "\n\n".join(shapes)
        for p in changed
        if (shapes := data_shapes(p, state.get(p) or ""))
    ]
    parts += await render_test(changed, about, read, search)
    return "\n\n".join(parts)


async def run_repair(
    ask: Ask,
    read: Read,
    task: str,
    summary: str,
    edits: list[dict[str, str]],
    files: list[dict[str, str]],
    why: str,
    output: str,
    tried: str = "",
    search: fix_examples.Search | None = None,
) -> Outcome:
    """One round: the red draft (``edits``, ``files``) with its failure (``why``, the test
    ``output``) to a fresh run of ``fix_repair``, its answer applied and checked; once more with the
    reason when it does not fit. ``Outcome.failed`` says why no repaired draft came of it (the draft
    is then the old one, unchanged)."""
    out = Outcome(summary=summary, edits=list(edits), files=list(files))
    paths = sorted({e["path"] for e in edits} | {f["path"] for f in files})
    live = await read(paths)
    _, misfit, after = check_edits(edits, live)
    if misfit:
        out.failed = "der Entwurf passt nicht mehr zum Code: " + "; ".join(misfit)[:1500]
        return out
    state: dict[str, str | None] = {**after, **{f["path"]: f["content"] for f in files}}
    failure = failure_text(why, output)
    tests = [p for p, t in (await read(named_tests(failure, set(paths)))).items() if t is not None]
    if tests:
        live |= await read(tests)
        state |= {p: live[p] for p in tests}
    defs = await definitions(named_symbols(failure), state, read)
    offers = await module_offers(failure, state, read)
    if offers:
        defs = f"{defs}\n\n{offers}".strip()[: DEFINITIONS_CHARS + len(offers)]
    setup = await component_setup(edits, files, state, failure, f"{task} {summary}", read, search)
    out.log.append(
        "Reparatur: "
        + (f"Definitionen von {', '.join(named_symbols(failure))}" if defs else "ohne Definitionen")
    )
    inputs: dict[str, Any] = {
        "task": task_text(task, TASK_CHARS),
        "draft": draft_view(edits, files, state, failure)
        + (
            "\n\nRed tests of the live code you may extend (their fakes; keep every assertion): "
            + ", ".join(tests)
            if tests
            else ""
        ),
        "failure": f"{failure}\n\n{tried}".strip(),
        "definitions": "\n\n".join(p for p in (defs, setup) if p) or "(none named)",
        "hint": "",
    }
    problems: list[str] = []
    silent: list[str] = []
    for attempt in (1, 2):
        answer, model = await ask(PROGRAM, inputs)
        if _no_answer(answer, model):
            silent.append(answer.strip() or "no free place for the run")
            out.log.append(f"Reparatur: keine Antwort: {silent[-1][:300]}")
            continue
        new_edits, new_files, problems, notes = await _apply(
            answer, edits, files, live, state, read, tests
        )
        if not problems:
            out.edits, out.files = new_edits, new_files
            out.log += notes
            out.log.append(
                f"Reparatur ({model or '?'}): ok" + (" im 2. Versuch" if attempt > 1 else "")
            )
            await within_limit(out, read)
            return out
        out.log.append(f"Reparatur ({model or '?'}): abgelehnt: {'; '.join(problems)[:300]}")
        inputs["hint"] = (
            "\nYOUR LAST ANSWER WAS REFUSED: "
            + "; ".join(problems)[:3000]
            + "\nWrite it again: copy OLD texts verbatim from the draft above, one '### <path>' "
            "line above the blocks of each file.\n"
        )
    if len(silent) == 2:
        out.failed = NO_ANSWER + silent[-1][:1500]
        return out
    # one answer that did not fit is a judged round, also when the other one never came
    out.failed = "die Reparatur passte zweimal nicht: " + "; ".join(problems)[:1500]
    return out
