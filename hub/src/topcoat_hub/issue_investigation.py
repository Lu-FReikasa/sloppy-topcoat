"""An issue's investigation in rounds, ending in a report and a plan (2026-11-19).

The maintainer: "Fix entwerfen" is first a gathering of what is known - what exactly the problem
is, where in the code the cause could lie, a proposed fix - and the project's agent may work with
Development and Verwaltung for as many rounds as it needs. Once the issue has a settled plan (the
person's click "Plan umsetzen"), it is carried out step by step (fix_steps.py).

A round: the lead (``investigate_round``, one model call that reads no code itself) sees the
problem and everything found so far and either asks up to three questions - each answered by a
fresh agent run in Development (``probe_dev``, reads the live code) or Verwaltung
(``probe_admin``, the running system) or Research (``probe_research``, how a technique is done; it
gets the question alone and its answer goes with the plan to the steps) - or writes the report with
its plan. The hub holds the plan against the live code (fix_steps.plan_problems); a plan that does
not fit goes back to the lead as the next round, not to the person. The rounds end at
:data:`MAX_ROUNDS`; the last one is told to write the report. The lead's context stays free of the
reading: it gets answers, not the runs' tool calls."""

import asyncio
import difflib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from topcoat_hub import code_search, code_symbols, named_tests
from topcoat_hub.blocks.builtin import MAX_PROBES
from topcoat_hub.fix_steps import (
    anchor_lines,
    parse_plan,
    plan_problems,
    settle_test,
    settled_into,
    task_text,
    tests_out_of_steps,
    web_text,
)
from topcoat_hub.issue_fixes import _json_object

log = logging.getLogger(__name__)

MAX_ROUNDS = 6
# Rounds after MAX_ROUNDS that only exist while the hub refuses a written plan: the lead corrects
# it with the lines the hub names (live 2026-11-21: issue 2.10 found the right places, but its one
# plan came in round 6 with a paraphrased anchor, and nothing was left to repair it).
MAX_REPAIRS = 3
REPAIR_HINT = (
    "\nREPAIR ROUND {n} OF {total}: your plan was refused (see above). Write the report again with "
    'the plan corrected: name every place by a symbol the hub lists ("the nearest names: …"), '
    "never by a line number. A step changes a file that exists; a test file that does not exist "
    "yet "
    'is never a step, it is the plan\'s "test" (a new file). Ask a question only if a line you '
    "need is not shown."
)
FORCE_HINT = (
    "\nWRITE THE REPORT NOW. No more questions: they are not answered any more. The places are in "
    "the findings. What the issue asks for does not exist in the code yet - that is the cause; "
    "plan the NEW code at the places found (each named by its symbol: function, Class.method, "
    'component; new code with "where": "new" and "near": an existing symbol). If an earlier '
    "plan is in the findings, correct it instead of starting over."
)
# From this round on the lead is told to report when it can: live 2027-01-01 (issue 2.88) it wrote
# "cause is clear" in round 5, asked on, and reported only when told it was the last round.
REPORT_FROM = 3
REPORT_HINT = (
    "\nIF YOU KNOW THE CAUSE AND THE PLACES, WRITE THE REPORT NOW. A question only reads: it "
    'cannot calculate or decide for you; what a step has to work out, say in its "do".'
)
WIKI_CHARS = 6000  # of the wiki paragraphs that name what the issue names, at the start
MAX_REVIEWS = 2  # second looks at a plan; after that a plan that fits the code is taken
# An objection of the second look the hub cannot confirm in the code (live 2026-12-17, issue 2.64:
# "the usable condition is missing" - the pattern it copies has none either; "project agents would
# get the tool" - offer() filters by application) goes back to the lead once; a lead that sends the
# same plan again keeps it, and the person reads both views before "Plan umsetzen".
DISPUTE_HINT = (
    "THE SECOND LOOK OBJECTS TO YOUR PLAN, BUT THE HUB COULD NOT CONFIRM IT IN THE CODE: {problems}"
    "\nIf the code shows the objection is right, correct the plan. If it is wrong, send the SAME "
    "plan again (the same steps at the same places): the hub takes it and shows the person both "
    "views."
)
DISPUTED_HEAD = "## Einwände des Zweitchecks (vom Hub nicht bestätigt)"
AROUND = 25  # lines before and after a step's place that the second look reads
# A long symbol is shown whole while it fits: live 2026-12-25 the second look saw the head of a
# 400-line function, not the place the step meant, and refused a right plan. A node with a small
# context gets it cut by the prompt budget (#604).
REVIEW_CODE_CHARS = 40_000
CUT_SHORT = "\n[... only a part of this place; the rest is not shown here]"
SAME_QUESTION = 0.8  # a question this close to one asked before is not sent again
ANSWER_CHARS = 4000  # of one probe's answer, in the findings
ANSWER_SHOWN = 1500  # of one probe's answer, in the report
FINDINGS_CHARS = 40_000  # the findings the lead reads in one round (the newest are kept)
PROBES = {"dev": "probe_dev", "admin": "probe_admin", "research": "probe_research"}
RESEARCH_CHARS = 3000  # of the looked-up examples, carried with the plan to its steps
# what an ask answers when it found no free place for the program (A2-03): not an answer, the
# question waits for the next round instead of standing in the findings as "(keine Antwort)"
NO_PLACE = "\x00no_place"
RUN_FAILED = "(the run of "  # how the answer of a program run that failed begins
WHO = {"dev": "Dev", "admin": "Verwaltung", "research": "Recherche", "try": "Versuch"}
TRY_HINT = (
    '\nTRIES ARE ALLOWED (the person\'s probe mandate): a question with "to": "try" names a '
    "guess; a small test of the real code is written for it and run in the workshop, and its "
    "output comes back. Try a guess before you call it the cause; one try per guess."
)
CODE_SHOWN = 3000  # of a try's test, in the findings
# a try that did not run: its test could not be collected (an import, a name, the syntax)
_BROKEN = re.compile(
    r"ERROR collecting|ImportError|ModuleNotFoundError|SyntaxError|IndentationError|"
    r"NameError: name '\w+' is not defined|fixture '\w+' not found|"
    # a call with the wrong arguments tried the test's guess of the signature, not the code
    r"TypeError: \w+\(\) (?:takes \d+|missing \d+ required|got an unexpected keyword)"
)
CHECK = (
    "Check the suspected cause with the real code: {cause}\nThe test passes only when the cause "
    "holds; show the values the code gives with the problem's exact input."
)
REPRODUCE = (
    "Reproduce the problem exactly as the problem text describes it, with the same input (copy "
    "it character for character, quotes included). Call the code the input passes through, one "
    "step after the other (e.g. reading or parsing the input, the values it makes of it, the "
    "condition or result it builds), and show what each step gives."
)

# (program, inputs) -> (answer, model)
Ask = Callable[[str, dict[str, Any]], Awaitable[tuple[str, str]]]
# (number of the try, content of its test file) -> the output of its run, or why it did not run
Try = Callable[[int, str], Awaitable[str]]
Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]
# (a path or folder) -> the files of the workshop's ``repo.outline`` there (plan step 1.11), each
# ``{path, lines, symbols: [{name, kind, start, end}], symbols_left?}``; [] when the node has none
Outline = Callable[[str], Awaitable[list[dict[str, Any]]]]


@dataclass
class Investigation:
    text: str = ""  # the report as the person reads it (Markdown, German)
    plan: dict[str, Any] | None = None  # the plan in the form of issue_steps, checked
    log: list[str] = field(default_factory=list)
    # every question with the start of its answer, for the person (live 2026-11-19: the report
    # listed only the questions, nobody saw why one was asked four times)
    answers: list[str] = field(default_factory=list)
    failed: str = ""
    # the issue as the lead understood it: a short title and what is true once it is fixed
    # (apply_brief in project_issues.py writes them into the issue)
    title: str = ""
    checks: list[str] = field(default_factory=list)
    # the last plan the hub refused, as written: the issue's next investigation starts from it
    draft: dict[str, Any] | None = None
    # the code already does what the issue asks (2026-11-29): the lead's summary with the places
    # that show it, each looked up in the live code; no plan then
    solved: bool = False
    # how it ended, one of OUTCOMES: the status line of the issue says it (#262)
    outcome: str = ""


# how an investigation ends; the hub's status sentence for each is project_runs.OUTCOME_TEXT
OUTCOMES = (
    "solved_confirmed",  # "already solved", places in the live code, the second look agreed
    "solved_unreviewed",  # "already solved", places in the live code, no second look ran
    "plan_checked",  # the plan fits the code and the second look confirmed it
    "plan_unreviewed",  # the plan fits the code; the second look gave no clear yes or ran out
    "plan_disputed",  # the plan fits the code; the lead kept it against an unconfirmed objection
    "plan_refused",  # the last plan was refused (by the hub's check or the second look)
    "outside",  # the plan lies outside what the pipeline changes (desktop/)
    "no_report",  # no report after all rounds
)


_EVIDENCE = re.compile(r"^`?((?:hub|proto|docs|web|node|desktop)/[\w./-]+?):(\d{1,5})\b`?")
MAX_SOLVED_EVIDENCE = 8
MIN_EVIDENCE_LINE = 12  # characters of the line a place names
SOLVED_AROUND = 8  # lines shown on each side of a place to the second look
SOLVED_TEXT = (
    "**Schon gelöst:** {summary}\n\n"
    "Der heutige Code tut bereits, was das Issue verlangt. Belege (vom Hub im Live-Code "
    "nachgesehen):\n{evidence}\n\n"
    "_Kein Plan. Stimmt das, kann das Issue geschlossen werden; sonst eine Rückmeldung, was "
    "noch fehlt._"
)


async def checked_evidence(read: Read, evidence: list[Any]) -> tuple[list[str], list[str]]:
    """``(good, bad)``: the evidence of a "solved" answer whose ``path:line`` stands in the live
    code, each with the line as it stands there, and the rest with why not. A lead may say
    "solved" only with places the hub can see (2026-11-29, 1.19b: issues fixed days before were
    planned again)."""
    items = [str(e).strip() for e in evidence if str(e).strip()][:MAX_SOLVED_EVIDENCE]
    places = [(e, _EVIDENCE.match(e)) for e in items]
    files = await read(sorted({m.group(1) for _, m in places if m}))
    good: list[str] = []
    bad: list[str] = []
    for e, m in places:
        if m is None:
            bad.append(f"{e[:120]!r}: not path:line")
            continue
        text = files.get(m.group(1))
        line = int(m.group(2))
        lines = text.splitlines() if text is not None else []
        if text is None:
            bad.append(f"{m.group(1)} does not exist in the live code")
        elif not 1 <= line <= len(lines):
            bad.append(f"{m.group(1)} has {len(lines)} lines, not {line}")
        elif len(lines[line - 1].strip()) < MIN_EVIDENCE_LINE:
            # live 1.19c (3.2.1.2): two of three places were empty lines
            bad.append(f"{m.group(1)}:{line} is an empty or trivial line, it shows nothing")
        else:
            shown = lines[line - 1].strip()[:160]
            good.append(f"- `{m.group(1)}:{line}`: `{shown}` ({e[:200]})")
    return good, bad


async def around_evidence(read: Read, evidence: list[Any]) -> str:
    """The numbered lines around each ``path:line`` of a "solved" answer, for the second look."""
    places = [m for m in (_EVIDENCE.match(str(e).strip()) for e in evidence) if m]
    files = await read(sorted({m.group(1) for m in places}))
    parts: list[str] = []
    for m in places[:MAX_SOLVED_EVIDENCE]:
        lines = (files.get(m.group(1)) or "").splitlines()
        at = int(m.group(2)) - 1
        lo, hi = max(at - SOLVED_AROUND, 0), min(at + SOLVED_AROUND + 1, len(lines))
        body = "\n".join(f"{n + 1}: {lines[n]}" for n in range(lo, hi))
        parts.append(f"### {m.group(1)}, lines {lo + 1}-{hi}\n{body}")
    return "\n\n".join(parts)[:REVIEW_CODE_CHARS]


def _findings_text(findings: list[str]) -> str:
    text = "\n\n".join(findings)
    if len(text) <= FINDINGS_CHARS:
        return text
    # the start (what was read first) and the newest rounds
    head = findings[0][: FINDINGS_CHARS // 4]
    tail = text[-(FINDINGS_CHARS - len(head) - 20) :]
    return f"{head}\n\n[…]\n\n{tail}"


def report_text(report: dict[str, Any], plan: dict[str, Any] | None, problems: list[str]) -> str:
    """The report in the sections the person reads; the plan as a numbered list."""

    def s(key: str) -> str:
        return str(report.get(key) or "").strip() or "(keine Angabe)"

    parts = [
        f"## Problem\n{s('problem')}",
        *(
            ["## Prüfpunkte\n" + "\n".join(f"- {c}" for c in report["checks"])]
            if isinstance(report.get("checks"), list) and report["checks"]
            else []
        ),
        f"## Ursache\n{s('cause')}",
        "## Belege\n" + ("\n".join(f"- `{e}`" for e in report.get("evidence") or []) or "-"),
        f"## Vorgeschlagener Fix\n{s('fix')}",
    ]
    steps = report.get("steps") or []
    rows = [
        f"{i}. `{st.get('path')}` {_place(st)}: {st.get('do')}"
        for i, st in enumerate(steps, 1)
        if isinstance(st, dict)
    ]
    test: dict[str, Any] = report["test"] if isinstance(report.get("test"), dict) else {}
    kind = "vorhandene Datei" if test.get("covered") is True else "neue Datei"
    rows.append(f"{len(rows) + 1}. Test, {kind} `{test.get('path')}`: {test.get('do')}")
    head = "## Lösungsplan" + ("" if plan else " (passt nicht zum Code)")
    parts.append(head + "\n" + "\n".join(rows))
    notes = (plan or {}).get("review_notes") or []
    if notes:
        parts.append(
            DISPUTED_HEAD
            + "\n"
            + "\n".join(f"- {n}" for n in notes)
            + "\n\nDie Leitung hat den Plan danach unverändert beibehalten. Lies beide Sichten, "
            "bevor du „Plan umsetzen“ klickst."
        )
    if problems:
        parts.append(REFUSED_PLAN + "; ".join(problems))
    return "\n\n".join(parts)


REFUSED_PLAN = "Der Hub hat den Plan abgelehnt: "  # the line the task's summary quotes
_FILE = re.compile(r"\b([\w-]+)\.(?:tsx?|py|go|css)\b")
_CODE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]{3,})")  # whole: a cut name matches no word
# words that name nothing: keywords, and everyday names that pulled unrelated wiki pages into the
# prompt (live 2026-12-28: `sheet().put`, `name()` and "test.tsx" of a task about an animation)
_GENERIC = frozenset(
    {"const", "return", "import", "export", "function", "useState", "useEffect", "name", "sheet",
     "test", "test.ts", "test.tsx", "text", "data", "type", "path", "value", "start", "index",
     "types"}
)  # fmt: skip


# The window an issue was filed from ("Fenster: project" in the hub's context of the issue) and the
# wiki page that describes that window's GUI (live 2026-11-21: "die Baum-Ansicht" with no file
# named; the planner took the tag tree of the memory and invented
# web/src/components/NodeDetail.tsx).
WINDOW_PAGES = {
    "project": "Projekte-Oberfläche",
    "chat": "Chat-Oberfläche",
    "wiki": "Wiki und Recherche",
    "research": "Wiki und Recherche",
    "inbox": "Posteingang",
    "desktop": "Desktop und Themes",
    "settings": "Einstellungen",
}
_WINDOW = re.compile(r"^\s*-?\s*Fenster:\s*([a-z0-9-]+)", re.M)


def window_page(text: str) -> str | None:
    """The title fragment of the wiki page of the window the issue was filed from, or None."""
    found = _WINDOW.search(text or "")
    return WINDOW_PAGES.get(found.group(1)) if found else None


def wiki_terms(text: str) -> set[str]:
    """The names a problem text and its findings point at: file names (with and without their
    ending) and identifiers in backticks."""
    terms = {m.group(0) for m in _FILE.finditer(text)} | {m.group(1) for m in _FILE.finditer(text)}
    terms |= {m.group(1) for m in _CODE.finditer(text)}
    return {t for t in terms if t not in _GENERIC and len(t) >= 4}


ARCHITECTURE = "docs/ARCHITECTURE.md"
DECISION_CHARS = 1800  # of one decision, from its start (status, decision, the first reasons)
MAX_DECISIONS = 3
_DECISION_ROW = re.compile(r"^\| \[(D\d+)\]\((decisions/D\d+\.md)\) \| ([^|]+) \| ([^|]*) \|", re.M)
_DECISION_NAMED = re.compile(r"\bD(\d{1,3})\b")
_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]{4,}")
# words that say nothing about which decision is meant (German issues, English titles)
_STOP = frozenset(
    {"with", "from", "that", "this", "their", "what", "when", "nicht", "eine", "einer", "oder",
     "wird", "soll", "sein", "beim", "auch", "topcoat", "issue", "issues"}
)  # fmt: skip


def _stems(text: str) -> set[str]:
    return {w.lower()[:5] for w in _WORD.findall(text) if w.lower() not in _STOP}


def pick_decisions(index: str, text: str) -> list[tuple[str, str]]:
    """``[(D-number, path)]``: the decisions of ARCHITECTURE.md's index that ``text`` names
    (``D127``) and, after them, the ones whose title shares the most words with it (at least
    two; words compared by their first five letters, since issues are German and titles English),
    current ones only. 2026-11-29: a feature issue's plan knew nothing of what was decided; the
    wiki describes the code, not the intent."""
    rows = [(m[1], m[2], m[3], m[4].lower()) for m in _DECISION_ROW.finditer(index)]
    live = [r for r in rows if "replaced" not in r[3] and "removed" not in r[3]]
    named = {f"D{int(n)}" for n in _DECISION_NAMED.findall(text)}
    out = [(d, f"docs/{path}") for d, path, _t, _s in live if d in named]
    words = _stems(text)
    scored = sorted(
        ((len(_stems(title) & words), d, path) for d, path, title, _s in live if d not in named),
        key=lambda x: -x[0],
    )
    out += [(d, f"docs/{path}") for n, d, path in scored if n >= 2]
    return out[:MAX_DECISIONS]


async def decision_excerpt(read: Read, text: str) -> str:
    """The start of the decisions :func:`pick_decisions` takes for ``text``, read from the live
    code; "" when there are none."""
    index = (await read([ARCHITECTURE])).get(ARCHITECTURE) or ""
    picked = pick_decisions(index, text)
    if not picked:
        return ""
    files = await read([p for _d, p in picked])
    parts = [
        f"### {d} (`{p}`)\n" + (files.get(p) or "").strip()[:DECISION_CHARS]
        for d, p in picked
        if files.get(p)
    ]
    return "\n\n".join(parts)


def wiki_excerpt(pages: list[tuple[str, str]], text: str, limit: int = WIKI_CHARS) -> str:
    """The paragraphs of the wiki pages (path, body) that name what ``text`` names, the best page
    first, each paragraph under its page (live 2026-11-21, issue 2.10: the page of the Projekte GUI
    said what the planner got wrong nine times - ``found`` is the filter search, ``visibleNodes``
    builds the rows of ``ListView`` - and no run of the investigation read it)."""
    terms = wiki_terms(text)
    window = window_page(text)
    if not terms and not window:
        return ""
    words = [re.compile(rf"(?<![A-Za-z0-9_]){re.escape(t)}(?![A-Za-z0-9_])") for t in terms]
    scored: list[tuple[int, int, str, str]] = []
    for order, (path, body) in enumerate(pages):
        # every paragraph of the window's own page counts, the more it names the more
        own = 1 if window and window in path else 0
        for para in re.split(r"\n\s*\n", body or ""):
            hits = sum(1 for w in words if w.search(para)) + own
            if hits:
                scored.append((hits, -order, path, para.strip()))
    if not scored:
        return ""
    by_page: dict[str, int] = {}
    for hits, _o, path, _p in scored:
        by_page[path] = by_page.get(path, 0) + hits
    scored.sort(key=lambda s: (by_page[s[2]], s[0]), reverse=True)
    out: list[str] = []
    size = 0
    seen_page = ""
    for _hits, _o, path, para in scored:
        piece = (f"### {path}\n" if path != seen_page else "") + para
        if size + len(piece) > limit:
            break
        out.append(piece)
        size += len(piece) + 2
        seen_page = path
    return "\n\n".join(out)


def plan_text(raw: dict[str, Any]) -> str:
    """The plan as the second look reads it: numbered steps with place and change, then the
    test."""
    rows = [
        f"{i}. {st.get('path')} {_place(st)}: {st.get('do')}"
        for i, st in enumerate(raw.get("steps") or [], 1)
        if isinstance(st, dict)
    ]
    test: dict[str, Any] = raw["test"] if isinstance(raw.get("test"), dict) else {}
    kind = "existing file, covers it" if test.get("covered") is True else "new file"
    rows.append(f"Test ({kind} {test.get('path')}): {test.get('do')}")
    return "\n".join(rows)


_NAME_USED = re.compile(r"`([A-Za-z_][\w.]{2,80})`|\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\b")
_FILE_SUFFIX = re.compile(r"\.(?:py|tsx?|json|md|go|css|sql|ya?ml)$")
_ADDS = r"\b(?:add|adds|new|define|defines|create|creates|write|writes)\b[^.\n]{{0,60}}\b{name}\b"


def plan_signature(raw: dict[str, Any]) -> tuple[Any, ...]:
    """The places of a plan: the same steps at the same places is the same plan, however the
    lead words the change."""
    steps = tuple(
        (
            str(st.get("path") or ""),
            str(st.get("symbol") or "").strip(),
            str(st.get("where") or ""),
        )
        for st in raw.get("steps") or []
        if isinstance(st, dict)
    )
    test = raw.get("test")
    return (*steps, str(test.get("path") or "") if isinstance(test, dict) else "")


def confirmed_objections(
    found: list[str], raw: dict[str, Any], files: dict[str, str | None]
) -> list[str]:
    """The objections of the second look the hub confirms in the code: a name the plan uses that
    stands nowhere in the files read and that no step adds (the class of live 2026-11-21: a plan
    used n.childCount, the type has no such field). Everything else is the reviewer's view, not a
    fact the hub can check."""
    text = plan_text(raw)
    code = "\n".join(t for t in files.values() if t)
    added = {
        str(st.get("symbol") or "").split(".")[-1]
        for st in raw.get("steps") or []
        if isinstance(st, dict) and st.get("where") in ("new", "file")
    }
    sure: list[str] = []
    for problem in found:
        for m in _NAME_USED.finditer(problem):
            name = m.group(1) or m.group(2)
            if _FILE_SUFFIX.search(name) or "/" in name:
                continue
            last = name.split(".")[-1]
            if len(last) < 3 or last in added or last not in text:
                continue
            if re.search(_ADDS.format(name=re.escape(last)), text, re.I):
                continue
            if not re.search(rf"\b{re.escape(last)}\b", code):
                sure.append(problem)
                break
    return sure


def _place(st: dict[str, Any]) -> str:
    """Where a step of the plan's JSON works."""
    where = str(st.get("where") or "in")
    symbol = str(st.get("symbol") or "").strip()
    if not symbol:
        return where
    near = str(st.get("near") or "").strip()
    beside = f", after `{near}`" if near and where == "new" else ""
    return f"{where} `{symbol}`{beside}"


def around_places(plan: Any, files: dict[str, str | None]) -> str:
    """The code at each step (numbered lines), for the second look: a symbol's body whole, or,
    when the room does not reach, as much of it as fits from its head (always with the step's
    place). Steps in one symbol show it once; short places take their room first, so the long
    ones share what is left."""
    places: dict[tuple[str, int, int], tuple[list[str], list[str], int]] = {}
    for s in plan.steps:
        text = files.get(s.path) or ""
        lines = text.splitlines()
        found = anchor_lines(text, s.anchor)
        span = None
        if s.symbol:
            found_symbols, _ = code_symbols.find(s.path, text, s.symbol)
            if len(found_symbols) == 1:
                sym = found_symbols[0]
                span = (max(sym.start - 5, 0), min(sym.end + 5, len(lines)))
                # the same line may stand in another symbol above
                found = [n for n in found if sym.start <= n < sym.end] or [sym.start]
        if span is None and found:
            span = (max(found[0] - AROUND, 0), min(found[0] + AROUND + 1, len(lines)))
        if span:
            _, steps, _ = places.setdefault((s.path, *span), (lines, [], found[0]))
            steps.append(str(s.n))

    def block(key: tuple[str, int, int], lo: int, hi: int) -> str:
        lines, steps, _ = places[key]
        body = "\n".join(f"{n + 1}: {lines[n]}" for n in range(lo, hi))
        return f"### step {', '.join(steps)}: {key[0]}, lines {lo + 1}-{hi}\n{body}"

    def cut(key: tuple[str, int, int], share: int) -> str:
        """The lines of a place that fit ``share``, under a heading that names just those."""
        _, start, end = key
        at = places[key][2]
        for lo in (start, max(at - AROUND, start), max(at - 5, start), at):
            whole = block(key, lo, end)
            hi = lo + whole[: share - len(CUT_SHORT) + 1].count("\n") - 1
            if hi >= min(at + AROUND + 1, end) or (lo == at and hi > at):
                return block(key, lo, hi) + CUT_SHORT
        return block(key, at, at + 1)[: share - len(CUT_SHORT)] + CUT_SHORT  # one huge line

    wholes = {key: block(key, key[1], key[2]) for key in places}
    parts: dict[tuple[str, int, int], str] = {}
    room, left = REVIEW_CODE_CHARS, len(places)
    for key in sorted(places, key=lambda k: len(wholes[k])):
        share = room // left
        parts[key] = wholes[key] if len(wholes[key]) <= share else cut(key, share)
        room -= len(parts[key]) + 2
        left -= 1
    return "\n\n".join(parts[k] for k in places)


# --- round 0: the area (plan step 1.15) -------------------------------------------------------

# what a fix may change (issue_fixes.ALLOWED) and the parts that only Claude Code changes
INSIDE = ("hub/", "proto/", "docs/", "web/src/", "node/")
OUTSIDE = ("desktop/",)
AREA_FINDINGS_CHARS = 12_000
OUTSIDE_TEXT = (
    "**Untersuchung beendet: der Bereich liegt außerhalb der Fix-Pipeline.**\n\n"
    "Das Issue betrifft {part} ({files}). Entwürfe des Hubs dürfen nur hub/, proto/, docs/, "
    "web/src/ und node/ ändern; {part} baut und testet die Werkstatt nicht. Das ist ein Fall für "
    "Claude Code. Liegt die Ursache doch im Hub, in der GUI oder im Node, sag es in der "
    "Rückmeldung (mit einer Datei oder einem Namen), dann untersucht die nächste Iteration dort."
)


_REPO_PATH = re.compile(r"(?<![\w/.-])((?:hub|web/src|proto|docs|node)/[\w./-]+\.\w+)")


def inside_paths(text: str) -> list[str]:
    """The files where a fix may change that a text names (search hits, wiki excerpts), in order."""
    return list(dict.fromkeys(m.group(1) for m in _REPO_PATH.finditer(text)))


def outside_part(files: list[str], existing: dict[str, str | None]) -> str:
    """The part outside the pipeline (``desktop/``) an area points to, or "": only
    when a named file stands there in the code and no named file lies where a fix may change
    (a guess of the model alone stops nothing)."""
    if any(f.startswith(INSIDE) for f in files):
        return ""
    real = [f for f in files if f.startswith(OUTSIDE) and existing.get(f) is not None]
    return real[0].split("/", 1)[0] + "/" if real else ""


# the map of the files the start found (repo.outline, plan step 1.11): their names and lines, so
# round 0 and the rounds after it name symbols that exist instead of guessing them
OUTLINE_FILES = 4
OUTLINE_CHARS = 6000
_ANY_PATH = re.compile(r"(?<![\w/.-])((?:hub|web/src|proto|docs|desktop|node)/[\w./-]+\.\w+)")


def named_files(text: str, limit: int = OUTLINE_FILES) -> list[str]:
    """The repository files a text names, the most named first (ties in order of appearance)."""
    found = [m.group(1) for m in _ANY_PATH.finditer(text)]
    order = list(dict.fromkeys(found))
    return sorted(order, key=lambda f: -found.count(f))[:limit]


def outline_text(files: list[dict[str, Any]], limit: int = OUTLINE_CHARS) -> str:
    """The outline of files as the models read it: one line a file, its names with their lines."""
    rows: list[str] = []
    size = 0
    for f in files:
        names = [
            f"{s.get('name')} [{s.get('start')}-{s.get('end')}]"
            for s in f.get("symbols") or []
            if isinstance(s, dict) and s.get("name")
        ]
        if left := f.get("symbols_left"):
            names.append(f"… {left} weitere")
        row = f"- `{f.get('path')}` ({f.get('lines') or 0} Zeilen): " + (", ".join(names) or "-")
        if size + len(row) > limit:
            rows.append("- …")
            break
        rows.append(row)
        size += len(row) + 1
    return "\n".join(rows)


async def _outline_findings(outline: Outline, findings: list[str]) -> str:
    """The outline of the files the findings name, or "" (no files, an old node, an error)."""
    files: list[dict[str, Any]] = []
    for path in named_files(_findings_text(findings)):
        try:
            files += [f for f in await outline(path) if isinstance(f, dict)]
        except Exception:  # the map is a help, never a reason for the investigation to fail
            return ""
    return outline_text(files)


async def _area_round(
    ask: Ask,
    read: Read,
    question: str,
    findings: list[str],
    out: Investigation,
    outline: Outline | None = None,
) -> tuple[str, list[str]] | None:
    """Round 0: the area, files and names before any question; they go into the findings. Returns
    ``(part, files)`` when the issue lies outside the pipeline, else ``None``. With ``outline``,
    the names and lines of the files the start found go into the findings first."""
    if outline is not None and (mapped := await _outline_findings(outline, findings)):
        findings.append(
            "## Übersicht der gefundenen Dateien (repo.outline: Namen und Zeilen)\n" + mapped
        )
        out.log.append("Runde 0: Übersicht der gefundenen Dateien gelesen")
    answer, who = await ask(
        "issue_area",
        {"question": question, "findings": _findings_text(findings)[-AREA_FINDINGS_CHARS:]},
    )
    doc = _json_object(answer or "") or {}
    area = str(doc.get("area") or "unknown")
    files = [str(f).strip().lstrip("./") for f in doc.get("files") or [] if str(f).strip()][:3]
    names = [str(s).strip() for s in doc.get("symbols") or [] if str(s).strip()][:3]
    if not doc:
        out.log.append(f"Runde 0 ({who or '?'}): kein Bereich bestimmt")
        return None
    head = f"Runde 0 ({who or '?'}): Bereich {area}" + (f": {', '.join(files)}" if files else "")
    found_inside = inside_paths(_findings_text(findings))
    if area in ("desktop", "node") and found_inside:
        # live 2026-11-25 (3.2.3.2, "Sheets im Chat"): gpt-oss named desktop/…/overlay.rs and the
        # investigation stopped, while the issue was the hub's. What was read at the start decides:
        # with hits where a fix may change, the guess is dropped and the rounds start there
        out.log.append(f"{head}; verworfen, die Funde zeigen {', '.join(found_inside[:3])}")
        return None
    lines = [f"- Bereich: {area}"]
    lines += [f"- Datei: `{f}`" for f in files] + [f"- Name: `{n}`" for n in names]
    if doc.get("why"):
        lines.append(f"- Warum: {' '.join(str(doc['why']).split())[:400]}")
    findings.append("## Runde 0: Bereich (lies hier zuerst)\n" + "\n".join(lines))
    out.log.append(head)
    if area not in ("desktop", "node"):
        return None
    part = outside_part(files, await read(files) if files else {})
    return (part, files) if part else None


def _outside(out: Investigation, stop: tuple[str, list[str]], findings: list[str]) -> Investigation:
    """A result, not a failure (#984): the cause is found, a draft of the hub may not change it."""
    part, files = stop
    out.outcome = "outside"
    out.log.append(f"Der Bereich liegt in {part}: außerhalb der Fix-Pipeline (Claude Code)")
    out.text = OUTSIDE_TEXT.format(part=part, files=", ".join(f"`{f}`" for f in files))
    return out


@dataclass
class Look:
    """What the second look at a plan gave (see :func:`second_look`)."""

    ok: bool = False  # it said yes
    problems: list[str] = field(default_factory=list)  # the plan is not taken for these
    who: str = ""
    refusal: str = ""  # the hint for the lead, "" for the hub's own
    note: str = ""  # the log line when the plan is taken
    disputed: tuple[tuple[Any, ...], list[str]] | None = None  # see DISPUTE_HINT


async def second_look(
    ask: Ask,
    question: str,
    report: dict[str, Any],
    raw: dict[str, Any],
    plan: Any,
    files: dict[str, str | None],
) -> Look:
    """The symbols stand in the code; whether the places serve the checks is the second look's
    question (another model, the code at each place). An objection blocks when the hub
    confirms it in the code; any other goes back to the lead once (DISPUTE_HINT)."""
    checks = "\n".join(f"- {c}" for c in report.get("checks") or [])
    verdict, reviewer = await ask(
        "review_plan",
        {
            "question": task_text(question) + "\n\nChecks:\n" + checks,
            "plan": plan_text(raw),
            "code": around_places(plan, files),
        },
    )
    said = _json_object(verdict or "") or {}
    found = [str(p) for p in said.get("problems") or [] if str(p).strip()]
    name = f"Zweitcheck ({reviewer or '?'})"
    if said.get("ok") is not False or not found:
        ok = said.get("ok") is True
        return Look(ok=ok, note=f"{name}: " + ("Plan passt" if ok else "keine klare Antwort"))
    if sure := confirmed_objections(found, raw, files):
        return Look(problems=sure[:6], who=f"{name} lehnt den Plan ab")
    # the reviewer's view, not a fact in the code: once back to the lead
    problems = found[:6]
    return Look(
        problems=problems,
        who=f"{name} hat Einwände, vom Hub nicht bestätigt",
        refusal=DISPUTE_HINT.format(problems="; ".join(problems)[:3000]),
        disputed=(plan_signature(raw), problems),
    )


async def _named_first(
    named: named_tests.RunNamed, question: str, findings: list[str], out: Investigation
) -> bool:
    """The test the issue calls red, before any model is asked. True: it is green, the issue is
    solved and ``out`` says so. A red run is the first finding, and so are green runs of a test
    that fails only now and then; an unclear run is a log line."""
    try:
        got = await named(question)
    except Exception:  # a help, never a reason for the investigation to fail
        log.warning("the test an issue names was not run", exc_info=True)
        return False
    if got is None:
        return False
    tests = ", ".join(got.tests)
    if got.state == "green" and got.flaky:
        findings.append(
            f"## Der im Issue genannte Test auf dem heutigen Code: {got.runs}-mal grün\n{tests}\n"
            "Laut Issue ist er nur manchmal rot. Grüne Läufe sind ein Hinweis, kein Beweis: "
            "„schon gelöst“ gilt nur mit der Stelle im Code, die den Fehler verhindert."
        )
        out.log.append(
            f"Vor der Untersuchung: {tests} lief {got.runs}-mal grün; der Test ist nur manchmal "
            "rot, das beweist nichts"
        )
        return False
    if got.state == "green":
        out.solved = True
        out.outcome = "solved_unreviewed"
        out.text = named_tests.green_text(got)
        out.log.append(f"Vor der Untersuchung: {tests} lief grün, schon gelöst")
        return True
    if got.state == "red":
        findings.append(
            f"## Der im Issue genannte Test auf dem heutigen Code: rot\n{tests}\n"
            f"{got.output[-ANSWER_CHARS:]}"
        )
        out.log.append(f"Vor der Untersuchung: {tests} ist auf dem heutigen Code rot")
        return False
    why = " ".join(got.output.split())[-200:]
    out.log.append(f"Vor der Untersuchung: {tests} lief ohne klares Ergebnis ({why or '-'})")
    return False


# a check point that says what the fix must leave as it is ("a running task still gets 409")
_STAYS = re.compile(
    r"\b(?:still|stays?|remains?|keeps?|continues?|unchanged|(?-i:weiter)|weiterhin|bleib\w*|"
    r"nach wie vor|immer noch|unverändert\w*|wie bisher)\b",
    re.I,
)
MAX_STAYS = 3
STAYS_HEAD = "Also assert what must stay true with the fix: "


def keep_true(report: dict[str, Any], raw: dict[str, Any]) -> None:
    """The report's check points that say what must stay true, into the order of the plan's test
    (#980): a draft that breaks one then fails on behaviour in the workshop. Live (DF8): the
    report said "a running task still gets 409", its draft took exactly that away, and only a lint
    error stopped it. A test that exists already is not written, so it gets no order."""
    test = raw.get("test")
    if (
        not isinstance(test, dict)
        or test.get("covered") is True
        or not str(test.get("do") or "").strip()
    ):
        return
    do = str(test["do"])
    checks = [c for c in report.get("checks") or [] if isinstance(c, str) and _STAYS.search(c)]
    stays = list(dict.fromkeys(" ".join(c.split())[:300] for c in checks))[:MAX_STAYS]
    new = [c for c in stays if c not in do]
    if new:
        head = "; " if STAYS_HEAD in do else f"\n{STAYS_HEAD}"
        test["do"] = do.rstrip() + head + "; ".join(new)


def research_text(answers: list[str]) -> str:
    """What Research answered, for the steps: every answer gets the same share of the room, so a
    long first one does not push out the others; what a short one leaves goes to the longer."""
    room, share = RESEARCH_CHARS, 0
    for i, length in enumerate(sorted(map(len, answers))):
        share = room // (len(answers) - i)
        if length > share:
            break
        room -= length
    cut = "\n[...]"
    return "\n\n".join(a if len(a) <= share else a[: share - len(cut)] + cut for a in answers)


async def _search_round(
    search: code_search.Search | None,
    finds: list[tuple[str, str]],
    rnd: int,
    seen: set[str],
    findings: list[str],
    out: "Investigation",
    repeated: list[str],
) -> int:
    """The searches of a round, into the findings; how many were new (one asked before goes to
    ``repeated``)."""
    new = 0
    for pattern, path in finds:
        key = f"find\n{path}\n{pattern}"
        name = code_search.shown(pattern, path)
        if key in seen:
            repeated.append(name)
            continue
        seen.add(key)
        new += 1
        got = code_search.hits_text(await search(pattern, path) if search else None)
        findings.append(f"## Runde {rnd}, Suche: {name}\n{got}")
        out.log.append(f"Runde {rnd}, Suche: {name[:200]}")
        out.answers.append(f"**Runde {rnd}, Suche:** {name}\n\n```\n{got[:ANSWER_SHOWN]}\n```")
    return new


async def _solved_look(
    ask: Ask, read: Read, question: str, summary: str, evidence: list[Any]
) -> tuple[bool, SimpleNamespace]:
    """The second look at a "solved" claim: ``(confirmed, who looked and what is missing)``.

    Live 1.19c (2.21, 3.2.1.2): the lead said "solved" with a summary of what is missing; another
    model checks the claim against the code around each place."""
    verdict, reviewer = await ask(
        "review_plan",
        {
            "question": task_text(question),
            "plan": "CLAIM: the code ALREADY does everything the problem asks, so no "
            "change is needed. The lead's summary: " + summary + "\nOk only if the "
            "code shown does every point of the problem; else name what is missing.",
            "code": await around_evidence(read, evidence),
        },
    )
    said = _json_object(verdict or "") or {}
    found = [str(x) for x in said.get("problems") or [] if str(x).strip()]
    missing = found[:6] or ["the second look did not confirm it"]
    return said.get("ok") is True, SimpleNamespace(who=reviewer, problems=missing)


async def investigate(
    ask: Ask,
    read: Read,
    question: str,
    start: str,
    try_run: Try | None = None,
    review: bool = False,
    outline: Outline | None = None,
    budget_seconds: float = 0.0,
    places: Callable[[], int] | None = None,
    named: named_tests.RunNamed | None = None,
    search: code_search.Search | None = None,
) -> Investigation:
    """The rounds of an issue's investigation; ``start`` is what ``issue_investigate`` read.
    ``review``: a plan that fits the code gets the second look (``review_plan``) before it is
    taken; a refusal of it is a refused plan like any other.
    ``try_run``: the workshop tries of the person's probe mandate (issue_probes.py), or ``None``
    when there is none (then a question to "try" goes to Development).
    ``outline``: the workshop's map of a file (``repo.outline``) for round 0, or ``None``.
    ``named``: runs the test the issue calls red before anything else (named_tests.py, #980)."""
    out = Investigation()
    findings = [f"## Zu Beginn gelesen (Code, live)\n{start.strip() or '(nichts)'}"]
    if named is not None and await _named_first(named, question, findings, out):
        return out
    stop = await _area_round(ask, read, question, findings, out, outline)
    if stop:
        return _outside(out, stop, findings)
    hint = ""
    seen: set[str] = set()
    tries = 0
    researched: list[str] = []  # what Research answered, for the plan
    checked = False
    report: dict[str, Any] | None = None
    problems: list[str] = []
    if try_run is not None:
        # the first try is the hub's, not the lead's (live 2026-11-19: with tries allowed, the
        # lead asked Dev and Verwaltung for six rounds and never tried once): the problem as it
        # was described, with what the code gives at each step it passes
        reply, who = await _try(ask, try_run, question, findings, REPRODUCE, 1, read)
        tries = 1
        findings.append(f"## Zu Beginn, Versuch: das Problem nachgestellt\n{reply[:ANSWER_CHARS]}")
        out.log.append(f"Zu Beginn, Versuch ({who or '?'}): das Problem nachgestellt")
        out.answers.append(f"**Zu Beginn, Versuch:** {REPRODUCE}\n\n{reply[: ANSWER_SHOWN * 2]}")
    rnd = 0
    repairs = 0
    reviews = 0
    solved_refused = False  # the second look said no to "solved": never taken without a look
    # the time budget of the program run (R3, programs_time_budget_seconds; 0 = none): checked
    # before every round, the run ends with what it found and the round it reached
    deadline = time.monotonic() + budget_seconds if budget_seconds else None
    must_report = False  # questions are over: only a report is taken
    # questions a round could not send for lack of a free place (A2-03): the next round asks them
    # first, before the lead's new ones (``places``: the person's free program places now)
    waiting: list[tuple[str, str, int]] = []
    # the places of the plan the second look objected to without a fact the hub could confirm,
    # with the objections (see DISPUTE_HINT)
    disputed: tuple[tuple[Any, ...], list[str]] | None = None
    while True:
        rnd += 1
        if deadline is not None and time.monotonic() > deadline:
            out.failed = (
                f"time_budget: die Untersuchung hat ihre {int(budget_seconds)} s vor Runde "
                f"{rnd} aufgebraucht"
            )
            out.log.append(f"Runde {rnd}: Zeitbudget aufgebraucht")
            out.text = (
                "**Untersuchung nach dem Zeitbudget beendet.**\n\n"
                + _findings_text(findings)[-8000:]
            )
            return out
        if rnd > MAX_ROUNDS:
            # only a refused plan, or no report at all, earns more rounds, and only a few
            if not (problems or report is None) or repairs >= MAX_REPAIRS:
                break
            repairs += 1
            if report is None:
                must_report = True
            else:
                hint += REPAIR_HINT.format(n=repairs, total=MAX_REPAIRS)
        if try_run is not None and not must_report:
            hint += TRY_HINT
        if must_report:
            hint += FORCE_HINT
        elif rnd == MAX_ROUNDS:
            hint += "\nTHIS IS THE LAST ROUND: write the report now, with what is known."
        elif rnd >= REPORT_FROM:
            hint += REPORT_HINT
        answer, model = await ask(
            "investigate_round",
            {"question": question, "findings": _findings_text(findings), "hint": hint},
        )
        hint = ""
        doc = _json_object(answer or "") or {}
        asked = [q for q in doc.get("questions") or [] if isinstance(q, dict)][:MAX_PROBES]
        finds = code_search.wanted(doc)
        solved_now = isinstance(doc.get("solved"), dict) and not isinstance(doc.get("report"), dict)
        if solved_now and (asked or waiting or finds) and not must_report and rnd < MAX_ROUNDS:
            # live 2026-12-31: the lead sent questions and "solved" in every round; no question
            # was ever asked. What it still asks is not settled, so the questions go first
            out.log.append(f"Runde {rnd} ({model or '?'}): „schon gelöst“ mit Fragen, erst fragen")
            solved_now = False
        if solved_now:
            said = doc["solved"]
            evidence = said.get("evidence") if isinstance(said.get("evidence"), list) else []
            good, bad = await checked_evidence(read, evidence)
            summary = " ".join(str(said.get("summary") or "").split())[:600]
            confirmed = False
            if good and not bad and summary and review and reviews < MAX_REVIEWS:
                reviews += 1
                confirmed, found = await _solved_look(ask, read, question, summary, evidence)
                if not confirmed:
                    solved_refused, bad = True, found.problems
                    out.log.append(
                        f"Runde {rnd}, Zweitcheck ({found.who or '?'}): "
                        "„schon gelöst“ nicht bestätigt"
                    )
            elif solved_refused:
                # no look left: a claim that was refused once is not taken unchecked
                bad = ["the second look already refused 'solved' and cannot check it again"]
            if good and not bad and summary:
                out.solved = True
                out.outcome = "solved_confirmed" if confirmed else "solved_unreviewed"
                out.text = SOLVED_TEXT.format(summary=summary, evidence="\n".join(good))
                out.log.append(f"Runde {rnd} ({model or '?'}): schon gelöst")
                return out
            out.log.append(f"Runde {rnd} ({model or '?'}): „schon gelöst“ ohne prüfbare Belege")
            hint = (
                "YOUR 'solved' WAS NOT TAKEN: every evidence must be path:line of a line that "
                "stands in the live code and shows it; "
                + "; ".join(bad or ["no summary"])[:1500]
                + ". Ask Dev for the exact lines, or write the report."
            )
            continue
        if isinstance(doc.get("report"), dict):
            report = doc["report"]
            must_report = False
            cause = " ".join(str(report.get("cause") or "").split())
            if try_run is not None and not checked and cause and rnd < MAX_ROUNDS:
                # the lead does not try on its own (live 2026-11-19): the hub tries its cause once
                # and gives it a round to keep or correct the report
                checked = True
                guess = CHECK.format(cause=cause[:1500])
                reply, who = await _try(ask, try_run, question, findings, guess, tries + 1, read)
                tries += 1
                head = f"## Runde {rnd}, Versuch: die vermutete Ursache geprüft"
                findings.append(f"{head}\n{reply[:ANSWER_CHARS]}")
                out.log.append(
                    f"Runde {rnd}, Versuch ({who or '?'}): die vermutete Ursache geprüft"
                )
                out.answers.append(
                    f"**Runde {rnd}, Versuch:** {guess}\n\n{reply[: ANSWER_SHOWN * 2]}"
                )
                hint = (
                    "YOUR SUSPECTED CAUSE WAS TRIED WITH THE REAL CODE (see the last finding). "
                    "Write the report again if the try supports it; if it does not, ask further "
                    "or write the cause the try shows."
                )
                report = None
                continue
            # a test file among the steps is the plan's test (the hub moves it, no round lost)
            raw = tests_out_of_steps({k: report.get(k) for k in ("summary", "steps", "test")})
            keep_true(report, raw)
            report["steps"], report["test"] = raw.get("steps"), raw.get("test")
            # a plan whose steps all lie in desktop/ ends here: repair rounds cannot move
            # it into the pipeline (live 2026-11-23, 3.2.3.2.1: steps in desktop/src-tauri)
            paths = [
                str(s.get("path") or "") for s in raw.get("steps") or [] if isinstance(s, dict)
            ]
            if paths and all(p.startswith(OUTSIDE) for p in paths):
                part = outside_part(paths, await read(sorted(set(paths))))
                if part:
                    out.log.append(f"Runde {rnd} ({model or '?'}): Plan nur in {part}")
                    return _outside(out, (part, paths[:3]), findings)
            plan, problems = parse_plan(json.dumps(raw))
            if plan is not None:
                # a test file that exists gets a free name, no refused round (1.15)
                if note := await settle_test(plan, raw, read):
                    report["test"] = raw.get("test")
                    out.log.append(f"Runde {rnd}: {note}")
                files = await read(sorted({s.path for s in plan.steps} | {plan.test_path}))
                problems = plan_problems(plan, files)
                out.log += [f"Runde {rnd}: {note}" for note in plan.notes]
                # the places as the hub settled them (a symbol's name as the file has it)
                settled_into(raw.get("steps"), plan)
            who = "Plan abgelehnt"
            looked = False  # the second look said yes
            refusal = ""  # the hint for the lead when the plan is not taken ("" = the hub's)
            kept = disputed is not None and disputed[0] == plan_signature(raw)
            if not problems and plan is not None and disputed and kept:
                # the lead kept its plan against an objection the hub could not confirm
                raw["review_notes"] = disputed[1]
                out.plan, out.outcome = raw, "plan_disputed"
                out.log.append(
                    f"Runde {rnd} ({model or '?'}): Plan beibehalten gegen den Einwand des "
                    "Zweitchecks; die Person entscheidet mit beiden Sichten"
                )
                break
            if not problems and plan is not None and review and reviews < MAX_REVIEWS:
                reviews += 1
                look = await second_look(ask, question, report, raw, plan, files)
                looked, problems, who, refusal = look.ok, look.problems, look.who, look.refusal
                disputed = look.disputed or disputed
                if look.note:
                    out.log.append(f"Runde {rnd}, {look.note}")
            if not problems:
                out.plan = raw
                out.outcome = "plan_checked" if looked else "plan_unreviewed"
                out.log.append(f"Runde {rnd} ({model or '?'}): Bericht und Plan")
                break
            out.draft = raw  # the next investigation of the issue starts from it
            out.log.append(f"Runde {rnd} ({model or '?'}): {who}: " + "; ".join(problems))
            hint = refusal or (
                "YOUR PLAN WAS REFUSED BY THE HUB: " + "; ".join(problems)[:3000] + "\nAsk Dev "
                "for the exact lines, or correct the plan."
            )
            findings.append(f"## Runde {rnd}: Plan abgelehnt\n" + "\n".join(problems))
            continue
        if not (asked or waiting or finds):  # questions that wait for a place are asked now
            out.log.append(f"Runde {rnd} ({model or '?'}): keine Fragen, kein Bericht")
            hint = (
                "YOUR LAST ANSWER WAS NEITHER QUESTIONS NOR A REPORT. Answer with the JSON object "
                f"asked for. It began: {(answer or '').strip()[:300]!r}"
            )
            continue
        if must_report or rnd >= MAX_ROUNDS:
            # questions where only a report counts are not answered (live 2026-11-21: the last
            # round asked again and the investigation ended without any report)
            out.log.append(f"Runde {rnd} ({model or '?'}): Fragen statt Bericht, nicht beantwortet")
            must_report = True
            continue
        repeated: list[str] = []
        searched = await _search_round(search, finds, rnd, seen, findings, out, repeated)
        jobs: list[tuple[str, str, int]] = []  # (to, question, number of the try)
        for q in asked:
            to = str(q.get("to") or "dev").strip().lower()
            to = to if to in PROBES or (to == "try" and try_run is not None) else "dev"
            text = str(q.get("question") or "").strip()
            if not text:
                continue
            key = " ".join(text.casefold().split())
            # live 2026-11-19: one question four times, the same answer each time; live 2026-11-21:
            # the same question in other words four rounds long
            if key in seen or any(
                difflib.SequenceMatcher(None, key, s).ratio() >= SAME_QUESTION for s in seen
            ):
                repeated.append(text)
                continue
            seen.add(key)
            if to == "try":
                tries += 1
            jobs.append((to, text, tries))
        jobs = waiting + jobs
        waiting = []
        if places is not None and jobs:
            room = max(1, places())  # one goes in any case: its ask waits for a place
            jobs, waiting = jobs[:room], jobs[room:]
            if waiting:
                out.log.append(
                    f"Runde {rnd}: {len(waiting)} Frage(n) warten auf einen freien Platz"
                )
        sent = len(jobs)

        async def answer_one(to: str, text: str, n: int) -> tuple[str, str]:
            if to == "try" and try_run is not None:
                return await _try(ask, try_run, question, findings, text, n, read)
            if to == "research":  # the question alone: the problem stays here
                return await ask(PROBES[to], {"question": text})
            return await ask(PROBES[to], {"task": task_text(question), "question": text})

        # the questions of a round do not build on each other: they are answered at the same time,
        # on as many places as serve the model (2026-11-29: three answers one after the other made
        # a round 15 minutes long); the findings keep the order they were asked in
        replies = await asyncio.gather(*(answer_one(*job) for job in jobs))
        for (to, text, n), (reply, who) in zip(jobs, replies, strict=True):
            if reply == NO_PLACE:
                waiting.append((to, text, n))  # not asked: no place; the next round asks it
                out.log.append(f"Runde {rnd}, {WHO[to]}: nicht gefragt, kein freier Platz")
                continue
            if to == "research":  # it stands in the planner's prompt too
                reply = web_text(reply)
            reply = reply.strip() or "(keine Antwort)"
            findings.append(f"## Runde {rnd}, {WHO[to]}: {text}\n{reply[:ANSWER_CHARS]}")
            if to == "research" and reply != "(keine Antwort)" and not reply.startswith(RUN_FAILED):
                researched.append(f"{text}\n{reply}")
            out.log.append(f"Runde {rnd}, {WHO[to]} ({who or '?'}): {text[:200]}")
            out.answers.append(
                f"**Runde {rnd}, {WHO[to]}:** {text}\n\n{reply[:ANSWER_SHOWN]}"
                + ("…" if len(reply) > ANSWER_SHOWN else "")
            )
        if repeated:
            hint = (
                "THESE QUESTIONS WERE ASKED BEFORE (their answers are in the findings): "
                + " | ".join(repeated)[:1000]
                + "\nAsk what those answers left open, or about the step before."
            )
        if repeated and not (sent or searched):
            # nothing new was asked: what can be found is found (live 2026-11-21, issue 2.10: the
            # lead asked for the code the fix is to write, four rounds long)
            out.log.append(f"Runde {rnd} ({model or '?'}): nur Wiederholungen")
            must_report = True
    if report is None:
        out.failed = f"nach {MAX_ROUNDS} Runden kein Bericht"
        out.outcome = "no_report"
        out.text = "**Untersuchung ohne Ergebnis.**\n\n" + _findings_text(findings)[-8000:]
        return out
    if out.plan is None:
        out.outcome = "plan_refused"
    elif researched:  # the steps are written by a model that never saw the findings
        out.plan = {**out.plan, "research": research_text(researched)}
    out.text = report_text(report, out.plan, [] if out.plan else problems)
    out.title = " ".join(str(report.get("title") or "").split())
    out.checks = [str(c) for c in report.get("checks") or [] if isinstance(c, str) and c.strip()]
    return out


HUB_SRC = "hub/src/topcoat_hub/"
_MODULE_WORD = re.compile(
    r"\b(?:topcoat_hub[./])?((?:[a-z][a-z0-9_]*/)?[a-z][a-z0-9_]{2,40})(?:\.py)?\b"
)
_DEF = re.compile(r"^(?:async def|def|class) \w+.*$", re.M)
_METHOD = re.compile(r"^    (?:async def|def) (?:__init__|[a-z]\w*)\(")
MAX_MODULES = 4
SIGNATURE_LINES = 8


def signatures(source: str) -> list[str]:
    """Every top-level def and class of a module with its whole signature, joined to one line (live
    2026-11-19: only the first line "def compile_filter(" reached the writer, which guessed three
    positional arguments for a function that takes one)."""
    lines = source.splitlines()
    out: list[str] = []
    in_class = False
    for i, line in enumerate(lines):
        top = _DEF.match(line)
        if top:
            in_class = line.startswith("class ")
        elif not (in_class and _METHOD.match(line)):
            # the public methods of a class too (live 2026-11-19: ProjectStore.search_nodes was
            # missing, the writer imported it as a function of the module)
            if line and not line[0].isspace():
                in_class = False
            continue
        sig = [line.rstrip() if not top else line.strip()]
        k = i
        while (
            not sig[-1].rstrip().endswith(":") and k + 1 < len(lines) and len(sig) < SIGNATURE_LINES
        ):
            k += 1
            sig.append(lines[k].strip())
        out.append(" ".join(sig))
    return out


OUTLINE_LINES = 120


async def module_outline(read: Read, text: str) -> tuple[list[str], str]:
    """The hub's own reading of the modules a text names: ``(module names, outline)``, each module
    with its import path and every def/class line, read from the live code (not from a model)."""
    words = [
        m.group(1) for m in _MODULE_WORD.finditer(text) if "_" in m.group(1) or "/" in m.group(1)
    ]
    candidates = list(dict.fromkeys(words))[:15]
    if not candidates:
        return [], ""
    files = await read([f"{HUB_SRC}{w}.py" for w in candidates])
    names: list[str] = []
    parts: list[str] = []
    for w in candidates:
        source = files.get(f"{HUB_SRC}{w}.py")
        if not source:
            continue
        names.append(w)
        defs = signatures(source)[:OUTLINE_LINES]
        parts.append(f"# topcoat_hub.{w.replace('/', '.')}\n" + "\n".join(defs))
        if len(names) >= MAX_MODULES:
            break
    return names, "\n\n".join(parts)


_FENCE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S)


def bare_test(answer: str) -> str:
    """A test written without the FILE markers: the code block that holds a test function, or the
    whole answer when it is plain code; "" when there is no test in it."""
    for block in _FENCE.findall(answer or ""):
        if "def test" in block:
            return block.strip("\n") + "\n"
    text = (answer or "").strip()
    if text.startswith(("import ", "from ", "def test")) and "def test" in text:
        return text + "\n"
    return ""


def fix_imports(content: str, modules: list[str]) -> str:
    """A hub module imported without its package (live 2026-11-19: ``from project_filter import
    compile_filter``) gets ``topcoat_hub.`` in front; nothing else is touched."""
    for m in modules:
        dotted = m.replace("/", ".")
        content = re.sub(
            rf"(?m)^(\s*)from {re.escape(dotted)} import",
            rf"\1from topcoat_hub.{dotted} import",
            content,
        )
        content = re.sub(
            rf"(?m)^(\s*)import {re.escape(dotted)}\s*$",
            rf"\1from topcoat_hub import {dotted}",
            content,
        )
    return content


async def _try(
    ask: Ask,
    try_run: Try,
    question: str,
    findings: list[str],
    guess: str,
    n: int,
    read: Read | None = None,
) -> tuple[str, str]:
    """One try: Development finds the code to call (``probe_read``), the hub reads those modules
    and hands over their def lines, a small test is written for the guess (``probe_test``) and run
    in the workshop under the person's probe mandate; the test and its output are the answer."""
    from topcoat_hub.fix_steps import read_answer

    hint = ""
    before = ""
    for attempt in (1, 2):
        code, _ = await ask(
            "probe_read", {"task": task_text(question), "question": guess, "hint": hint}
        )
        modules, outline = (
            await module_outline(read, f"{code}\n{guess}") if read is not None else ([], "")
        )
        answer, who = await ask(
            "probe_test",
            {
                "task": task_text(question),
                "code": code[-6000:],
                "outline": outline or "(none found)",
                "findings": _findings_text(findings)[-12_000:],
                "question": guess,
                "hint": hint,
            },
        )
        _, files, problems = read_answer(answer, "hub/tests/_probe.py")
        if (problems or not files) and (bare := bare_test(answer)):
            # live 2026-11-19: the test came as a plain code block, without the FILE markers
            files, problems = [{"path": "hub/tests/_probe.py", "content": bare}], []
        if problems or not files:
            return (
                before
                + "(kein Versuch: der Test kam nicht in der verlangten Form: "
                + "; ".join(problems or ["keine Datei"])
                + ")",
                who,
            )
        content = fix_imports(files[0]["content"], modules)
        output = await try_run(n, content)
        shown = content if len(content) <= CODE_SHOWN else content[:CODE_SHOWN] + "\n# …"
        result = f"Test:\n```python\n{shown.rstrip()}\n```\nErgebnis:\n{output}"
        broken = _BROKEN.search(output)
        if broken is None or attempt == 2:
            return before + result, who
        # a test that did not even run observed nothing (live 2026-11-19: an invented import)
        hint = (
            "YOUR LAST TEST DID NOT RUN: "
            + output[max(broken.start() - 200, 0) : broken.start() + 800]
            + "\nRead the module again and import only what stands there."
        )
        before = f"(erster Test lief nicht: {broken.group(0)}; neu geschrieben)\n"
    return before, ""


def with_log(inv: Investigation) -> str:
    """The report followed by the rounds, so the person sees whom the lead asked what."""
    rounds = "\n".join(f"- {line}" for line in inv.log) or "-"
    text = f"{inv.text}\n\n## Untersuchung\n{rounds}"
    if inv.answers:
        text += "\n\n## Fragen und Antworten\n\n" + "\n\n".join(inv.answers)
    return text
