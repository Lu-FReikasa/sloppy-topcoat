"""The fingerprint of a failed fix (plan 2026-11-24, B4 "stop on the same failure", step 1.13).

Live 2026-11-23: three iterations of issue 2.19 failed the same way, and 2.7 got the same pytest
output eleven times. The same context gives the same answer, so a failure that repeats is not
worth another automatic draft. The fingerprint is the error class, the first red test and the
first error line, with numbers, ids and paths taken out (they change from run to run while the
failure stays the same). Two drafts in a row with the same fingerprint stop the automatic drafts
(issue_fixes.FixService.next_draft); the person decides.

Pure functions, no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from topcoat_hub import work_repo

# pytest's short summary: "FAILED hub/tests/test_a.py::test_b[1] - AssertionError: assert 1 == 2"
# (a test's id names a .py file; "ERROR [topcoat_hub.x] ..." is a captured log record)
_SUMMARY = re.compile(r"^(?:FAILED|ERROR)\s+([^\s\[]+\.py\S*)(?:\s+-\s+(.*))?$")
# the "E   ..." lines under a pytest failure
_E_LINE = re.compile(r"^E\s+(.+)$")
# vitest prints the failed expectation without the "E" of pytest
_ASSERTION = re.compile(r"^AssertionError: (.+)$")
# vitest / tsc: "FAIL  src/a.test.tsx > panel > shows", "src/a.ts(3,4): error TS2304: …"
_WEB_FAIL = re.compile(r"^\s*(?:×|FAIL)\s+(\S+)(?:\s+>\s+(.*))?$")  # noqa: RUF001 (vitest)
_TS_ERROR = re.compile(r"error (TS\d+):\s*(.*)$")
# go test and the compiler: "--- FAIL: TestA (0.00s)", "internal/x/a.go:12:5: undefined: y"
_GO_FAIL = re.compile(r"^\s*--- FAIL: (\S+)")
_GO_LINE = re.compile(r"^\s*(?:vet: )?(?:[\w./-]+/)?\w+\.go:\d+(?::\d+)?: (.+)$")
_CLASS = re.compile(r"\b([A-Z]\w*(?:Error|Exception|Exit))\b")
# eslint: "  425:5  error  Calling setState synchronously …  react-hooks/set-state-in-effect"
_ESLINT = re.compile(r"^\s*\d+:\d+\s+error\s+(.*?)(?:\s{2,}([\w@/-]+))?$")
# any other line that says error (live 2026-11-25: an unparsed log printed only "tests ended")
_ANY_ERROR = re.compile(r"\berror\b", re.I)

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEX = re.compile(r"\b(?:0x)?[0-9a-f]{6,}\b", re.I)
_PATH = re.compile(r"(?:[\w.-]*[/\\])+[\w.-]+|\b[\w-]+\.(?:py|tsx?|jsx?|json|css|md|go)\b")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_ADDRESS = re.compile(r"\bat 0x[0-9a-f]+\b", re.I)
MAX_PART = 160
MAX_REASON = 400  # of a refusal, in the inbox item that says why the drafts stopped


def normalize(line: str) -> str:
    """A line of a failure without what changes between runs: paths, ids, numbers, spacing."""
    text = _ADDRESS.sub("at …", line)
    text = _UUID.sub("…", text)
    text = _PATH.sub("…", text)
    text = _HEX.sub("…", text)
    text = _NUMBER.sub("#", text)
    return " ".join(text.split())[:MAX_PART]


def _test_name(node_id: str) -> str:
    """``hub/tests/test_a.py::TestX::test_b[1]`` → ``test_a.py::TestX::test_b`` (the file's name
    stays, it says which test; the parameters go)."""
    head, sep, rest = node_id.partition("::")
    name = head.replace("\\", "/").rsplit("/", 1)[-1]
    return (name + sep + re.sub(r"\[.*\]$", "", rest))[:MAX_PART]


def _error_class(text: str) -> str:
    m = _CLASS.search(text)
    return m.group(1) if m else ""


def fingerprint(why: str, output: str = "") -> str:
    """``class | test | line`` of a failure. ``output`` is the test log (empty for a draft that was
    refused before any test: then ``why`` is what failed)."""
    # gofmt's diff (run-tests.sh marks its lines) is code of the draft, not an error
    output = "\n".join(ln for ln in (output or "").splitlines() if not ln.startswith("gofmt| "))
    test = line = cls = ""
    for raw in output.splitlines():
        s = raw.rstrip()
        m = _SUMMARY.match(s)
        if m and not test:
            test = _test_name(m.group(1))
            if m.group(2):
                line = line or m.group(2)
            continue
        m = _E_LINE.match(s) or _ASSERTION.match(s)
        if m and not line:
            line = m.group(1)
            continue
        if (m := _GO_FAIL.match(s)) and not test:
            test = m.group(1)
            continue
        if (m := _GO_LINE.match(s)) and not line:
            line = m.group(1)
            continue
        m = _WEB_FAIL.match(s)
        if m and not test:
            test = _test_name(m.group(1)) + (f" > {m.group(2)}" if m.group(2) else "")
            continue
        m = _TS_ERROR.search(s)
        if m and not line:
            cls, line = cls or m.group(1), m.group(2)
            continue
        m = _ESLINT.match(s)
        if m and not line:
            cls, line = cls or m.group(2) or "eslint", m.group(1)
    if not test and not line:
        # a log in no known form: its first line that says error
        line = next((ln.strip() for ln in output.splitlines() if _ANY_ERROR.search(ln)), "")
    if not test and not line:
        # no test named it: what the hub said (a refused draft, a workshop step that failed)
        line = next((ln for ln in (why or "").splitlines() if ln.strip()), "")
    cls = cls or _error_class(line) or _error_class(output)
    return " | ".join([cls, test, normalize(line)])


def of_fix(fix: Any) -> str:
    """The fingerprint of an ``IssueFix`` row (or anything with ``error`` and ``tests``)."""
    tests = getattr(fix, "tests", None) or {}
    output = str(tests.get("output") or "")
    if known := set(tests.get("known_red") or ()):
        # tests that are red without the draft too stand first in every run: with them, drafts that
        # fail in different ways would look like the same failure
        own = [
            ln
            for ln in output.splitlines()
            if _SUMMARY.match(ln)
            and ln.split(" ", 1)[1].split(" - ", 1)[0].strip().removeprefix("hub/") not in known
        ]
        output = "\n".join(own) or output
    return fingerprint(str(getattr(fix, "error", "") or ""), output)


def repeats(prints: Sequence[str]) -> int:
    """How many of the newest ``prints`` (newest first) are the same failure, at least 1."""
    if not prints:
        return 0
    n = 1
    while n < len(prints) and prints[n] == prints[0]:
        n += 1
    return n


# how the error of a repair round begins that got no answer from a model (fix_repair.py)
NO_ANSWER = "die Reparatur bekam keine Antwort: "


def unanswered(fix: Any) -> bool:
    """Whether ``fix`` stands for a repair round no model answered (its node was away, its places
    were taken). It holds the draft before it unchanged and says nothing about it."""
    return str(getattr(fix, "error", "") or "").startswith(NO_ANSWER)


def judged(drafts: Sequence[Any]) -> list[Any]:
    """The red drafts that count (``drafts``: newest first): without the rounds no model answered.
    When the last two were such rounds the repair has ended, and every draft counts as before."""
    if len(drafts) > 1 and unanswered(drafts[0]) and unanswered(drafts[1]):
        return list(drafts)
    return [d for d in drafts if not unanswered(d)]


# where a finding stands moves with every line a draft adds, also a second place it names
# ("x.py:9: f is defined 2 times, also at x.py:4; ..."); what is kept is the file's extension
_LINE = re.compile(r"(\.\w+)(?::\d+)+\b|:\d+(?=:)|\blines? \d+(?:-\d+)?", re.I)


# the lines that carry a failure's values: assert lines, compiler errors, what a test saw
_VALUES = re.compile(r"^E\s|AssertionError|error TS\d+|seen\| |\bassert |\bexpected\b")


def values_of(fix: Any) -> tuple[str, ...]:
    """The failure of a tested draft with its numbers, comparable between drafts."""
    output = str((getattr(fix, "tests", None) or {}).get("output") or "")
    lines = (_UUID.sub("…", _ADDRESS.sub("at …", ln.strip())) for ln in output.splitlines())
    return tuple(dict.fromkeys(ln for ln in lines if _VALUES.search(ln)))


def moving(drafts: Sequence[Any]) -> bool:
    """Whether every one of ``drafts`` failed with values of its own: the same test is still red,
    but what it measures changes, so the repair is not running in place (Tesseract run 3:
    pictures on the edge 192, 183, 148, ended after the third round). Rounds and time stay
    bounded by the caller."""
    said = [values_of(d) for d in drafts]
    return all(said) and len(set(said)) == len(said)


def no_headway(drafts: Sequence[Any]) -> str | None:
    """Why the repair of a red draft ends early (``drafts``: its row of ``IssueFix``, newest
    first), or None while it moves: the last two drafts are the same, both were refused before
    a test for the same reason, or both tests failed with the very same values. A round whose
    answer did not fit leaves the draft as it was, so it is the same as the one before it. The
    whole reason is compared, only line numbers left out: one finding of three fewer is headway.
    Red tests whose values changed are left to :func:`repeats`."""
    if len(drafts) < 2:
        return None
    new, old = drafts[0], drafts[1]
    why = " ".join(str(new.error or "").split())
    paths = [x.get("path") for d in (new, old) for x in [*(d.edits or []), *(d.files or [])]]
    if (new.edits or new.files) and at_spot(new.edits or [], new.files or [], paths) == at_spot(
        old.edits or [], old.files or [], paths
    ):
        return f"the last two drafts are the same: {why[:MAX_REASON]}"
    before = " ".join(str(old.error or "").split())
    refused = not (work_repo.tested(new.tests) or work_repo.tested(old.tests))
    if refused and why and _LINE.sub(r"\1", why) == _LINE.sub(r"\1", before):
        return f"the last two drafts were refused for the same reason: {why[:MAX_REASON]}"
    said = values_of(new)
    if said and said == values_of(old) and of_fix(new) == of_fix(old):
        # other code, the very same values: the change did not touch what fails
        return f"the same failure twice with the same values: {said[0][:MAX_REASON]}"
    return None


def spot_paths(paths: Iterable[str], why: str, output: str = "") -> list[str]:
    """The files of a draft the failure names (path or file name in the message or the log); all
    of them when it names none."""
    text = f"{why}\n{output}".replace("\\", "/")
    every = list(dict.fromkeys(p for p in paths if p))
    named = [p for p in every if _names(text, p)]
    return named or every


def _names(text: str, path: str) -> bool:
    """Whether ``text`` names the file: its path or its file name as a whole word (``x.py`` is
    not named by ``test_x.py``)."""
    name = path.rsplit("/", 1)[-1]
    return any(re.search(rf"(?<![\w.-]){re.escape(part)}(?![\w-])", text) for part in (path, name))


def at_spot(
    edits: Sequence[dict[str, Any]], files: Sequence[dict[str, Any]], spot: Iterable[str]
) -> set[tuple[str, ...]]:
    """What a draft writes into the files of ``spot``, comparable between drafts."""
    where = set(spot)
    out: set[tuple[str, ...]] = set()
    for e in edits:
        if e.get("path") in where:
            out.add(("edit", str(e["path"]), str(e.get("old") or ""), str(e.get("new") or "")))
    for f in files:
        if f.get("path") in where:
            out.add(("file", str(f["path"]), str(f.get("content") or "")))
    return out
