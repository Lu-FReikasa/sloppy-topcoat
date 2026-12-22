"""The test an issue calls red, run on the live code before anybody plans a fix (#980).

Live (DF8): an issue described a fault that was fixed already, and named the test that had shown
it. Two investigations read the code for half an hour, explained the fault anew and planned a
change of code that was right. The test itself answers the question in minutes: it runs in the
workshop first, several times when the issue says it fails now and then. Green, the investigation
ends as solved with that run as its evidence; red, the failure is the first finding. A test that
fails only now and then proves nothing by green runs (red once in ten, it passes three times in a
row in 73 of 100 cases): they are a finding too, and the investigation goes on.

Nothing is written and no branch changes: ``repo.test_start`` copies the live code and runs one
existing test file in the copy, which needs no mandate. When the workshop is not on a clean
``topcoat/live``, or the run says nothing clear about the named test, nothing is concluded and the
investigation goes on as before."""

import asyncio
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from topcoat_hub import code_symbols, work_repo
from topcoat_hub.issue_fixes import LIVE_TOPIC, WEB_MARK, FixError
from topcoat_hub.tools import Caller, ToolError

log = logging.getLogger(__name__)

FLAKY_RUNS = 3
MAX_FILES = 3  # test files of one run; an issue that names more is about something larger
WAIT_SECONDS = 900  # of one run; a longer one is stopped and says nothing
OUTPUT_CHARS = 3000

_FILE = re.compile(r"(?<![\w-])(?:hub/)?(tests/(?:\w+/)*test_\w+\.py)\b")
_NAME = re.compile(r"\btest_\w+\b(?!\.py)")
# the sentence calls the test red; a test that is only named (a pattern to copy, a place to add
# to) or that must stay green says nothing about whether the problem still exists
_RED = re.compile(
    r"\b(?:fail(?:s|ed|ing|ure)?|red|broken|flak\w+|rote?[nrs]?|fehlschl\w+|fehlgeschlagen|"
    r"schlägt\b.*\bfehl|schlug\b.*\bfehl|scheitert\w*|bricht|unzuverlässig\w*)\b",
    re.I | re.S,
)
_DEMAND = re.compile(
    r"\b(?:must|should|may|darf|dürfen|soll|sollen|muss|müssen)\s+(?:\S+\s+){0,3}?"
    r"(?:not|never|nicht|nie|stay|remain|keep|still|weiter\w*|bleiben)\b|\bbleib\w*\b",
    re.I,
)
# A red word next to a test's name is often about something else ("test_x is green although the
# save fails"), and running such a test green would end the issue as solved. So the red word must
# stand in the test's own clause, and the clause must not deny it. Too strict is harmless: the
# investigation then goes on as it did without this step. A comma between two test names lists them.
_CLAUSE = re.compile(
    r"[;()]|,(?!\s*(?:and\s+|und\s+)?[\s`'\"]*(?:::)?test_)|"
    r"\b(?:although|though|but|while|whereas|when|because|since|that|"
    r"obwohl|aber|während|wenn|weil|dass|sondern)\b",
    re.I,
)
_DENIED = re.compile(
    r"\b(?:not|never|no longer|cannot|nicht|nie|kein\w*|should|must|would|expected|soll\w*|"
    r"muss|müssen|würde\w*|erwartet\w*|covers?|deckt)\b|n['\u2019]t\b|"
    r"\b(?:without|ohne)\s+(?:\w+\s+)?(?:fix|change|patch|änderung)\b",
    re.I,
)
_GREEN = re.compile(r"\b(?:green|pass(?:es|ed|ing)?|grün\w*)\b", re.I)
_FLAKY = re.compile(
    r"\bflak\w+|\bsometimes\b|\bintermittent\w*|\bsporadi\w+|\bnow and then\b|\brace\b|"
    r"\bmanchmal\b|\bgelegentlich\b|\bab und zu\b|\bhin und wieder\b|\bunzuverlässig\w*|"
    r"\boccasional\w*|\brandom\w*|\brarely\b|\bonce\b|\bunstable\b|\bfrom time to time\b|"
    r"\bmitunter\b|\bselten\w*|\bzufällig\w*|\bab und an\b|\bnicht immer\b|\binstabil\w*|"
    r"\beinmal\b|\bzweite[rn]?\s+(?:Versuch|Lauf)\b|\b(?:second|next)\s+(?:try|run)\b",
    re.I,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]


@dataclass
class Named:
    """The outcome of the named tests on the live code."""

    tests: list[str] = field(default_factory=list)  # "tests/test_x.py::test_name"
    state: str = ""  # "green", "red", or "" (nothing clear)
    flaky: bool = False  # the issue says it fails only now and then: green runs prove nothing
    runs: int = 0
    commit: str = ""
    output: str = ""  # the end of the run that decided


# (the issue's text) -> what its named tests did, or None when it calls none red
RunNamed = Callable[[str], Awaitable[Named | None]]


def _called_red(clause: str) -> bool:
    """Does the clause (without the test names in it) say red, and neither deny it nor say green?
    "failed once and passed on the second run" says both and means a flaky test."""
    if not _RED.search(clause) or _DENIED.search(clause):
        return False
    return not _GREEN.search(clause) or _FLAKY.search(clause) is not None


def red_names(text: str) -> tuple[list[str], list[str]]:
    """``(files, names)``: the test functions a sentence of ``text`` calls red, and every hub test
    file the text names, where they may stand."""
    names: list[str] = []
    for sentence in _SENTENCE.split(text or ""):
        if _DEMAND.search(sentence):
            continue
        for clause in _CLAUSE.split(_FILE.sub(" ", sentence)):
            if _called_red(_NAME.sub(" ", clause)):
                names += _NAME.findall(clause)
    files = [f"hub/{m}" for m in _FILE.findall(text or "")]
    return list(dict.fromkeys(files)), list(dict.fromkeys(names))


async def find_named(text: str, read: Read) -> dict[str, list[str]]:
    """The tests the issue calls red as they stand in the live code: file -> test names. Empty
    when one of them is not there (then the issue is about a test that does not exist yet)."""
    files, names = red_names(text)
    if not files or not names or len(files) > MAX_FILES:
        return {}
    live = await read(files)
    out: dict[str, list[str]] = {}
    for name in names:
        home = next(
            (f for f in files if code_symbols.find(f, live.get(f) or "", name)[0]),
            None,
        )
        if home is None:
            return {}
        out.setdefault(home, []).append(name)
    return out


def verdict(state: str, output: str, names: list[str]) -> str:
    """What one run says about the named tests: "green", "red" or "". A whole file ran, so another
    test of it may be the red one; with a skipped test the named one may not have run at all."""
    hub = output.split(WEB_MARK, 1)[0]
    if state == "passed":
        clean = re.search(r"\b\d+ passed\b", hub) and not re.search(
            r"\b\d+ (?:skipped|xfailed|xpassed|deselected)\b", hub
        )
        return "green" if clean else ""
    if state == "failed":
        for name in names:
            if re.search(rf"^(?:FAILED|ERROR) \S*::{re.escape(name)}(?![\w])", hub, re.M):
                return "red"
    return ""


async def run_named(
    fixes: Any, user_id: uuid.UUID, text: str, read: Read, *, offline: bool = False
) -> Named | None:
    """The tests ``text`` calls red, run on the live code: ``None`` when it names none. ``offline``:
    the project holds what a screen read left (D131), so a template with a network is refused."""
    found = await find_named(text, read)
    if not found:
        return None
    out = Named(tests=[f"{f.removeprefix('hub/')}::{n}" for f, ns in found.items() for n in ns])
    names = [n for ns in found.values() for n in ns]
    paths = [f.removeprefix("hub/") for f in found]
    out.flaky = _FLAKY.search(text) is not None
    wanted = FLAKY_RUNS if out.flaky else 1
    # not the person's hand: the rules for an agent's test run hold (screen_reads)
    caller = Caller(user_id, True, "agent", application="dev")
    try:
        node = await fixes._live_node(caller)
        for _ in range(wanted):
            state, output, commit = await live_run(fixes, caller, node, paths, offline)
            if out.commit and commit != out.commit:
                out.state = ""  # the live code moved between the runs
                return out
            out.runs, out.commit = out.runs + 1, commit
            out.output = output.split(WEB_MARK, 1)[0].strip()[-OUTPUT_CHARS:]
            out.state = verdict(state, output, names)
            if out.state != "green":
                return out
    except (FixError, ToolError, TimeoutError) as exc:
        out.state = ""
        out.output = str(getattr(exc, "message", exc) or type(exc).__name__)[:OUTPUT_CHARS]
    return out


async def live_run(
    fixes: Any, caller: Caller, node: uuid.UUID, paths: list[str], offline: bool
) -> tuple[str, str, str]:
    """``(state, output, commit)`` of one run of ``paths``. The lock of the fixes is held only
    until the run has its copy of the live code."""
    repo = {"repo": work_repo.current()}
    async with fixes._lock:
        status = await fixes._read(caller, node, "repo.status", repo)
        if not status.get("clean") or status.get("branch") != f"topcoat/{LIVE_TOPIC}":
            raise FixError(409, "not_live", "the workshop is not on a clean live code")
        files = {"path": paths[0]} if len(paths) == 1 else {"paths": paths}
        marked: dict[str, Any] = {"offline": True} if offline else {}
        res = await fixes.tools.invoke(caller, node, "repo.test_start", {**repo, **files}, **marked)
        if not res.get("ok", True):
            err = res.get("error") or {}
            raise FixError(502, "workshop", f"repo.test_start: {err.get('message', err)}")
        job = str((res.get("output") or {}).get("job_id") or "")
    try:
        async with asyncio.timeout(WAIT_SECONDS):
            out = await fixes._wait_job(caller, node, job)
    except TimeoutError:
        await fixes._read(caller, node, "repo.test_cancel", {**repo, "job_id": job})
        raise
    return str(out.get("state") or ""), str(out.get("log") or ""), str(status.get("head") or "")


GREEN_TEXT = (
    "**Schon gelöst:** {tests} läuft auf dem heutigen Code grün.\n\n"
    "Das Issue nennt diesen Test als rot. Der Hub hat ihn vor jeder Planung in der Werkstatt "
    "laufen lassen: grün{commit}.\n\n"
    "```\n{output}\n```\n\n"
    "_Kein Plan. Stimmt das, kann das Issue geschlossen werden; sonst eine Rückmeldung, was "
    "noch fehlt: die nächste Untersuchung plant dann ohne diesen Schritt._"
)


def green_text(got: Named) -> str:
    """The report of an issue whose named test is green."""
    return GREEN_TEXT.format(
        tests=", ".join(f"`{t}`" for t in got.tests),
        commit=f" (Commit {got.commit[:12]})" if got.commit else "",
        output="\n".join(got.output.splitlines()[-3:]),
    )
