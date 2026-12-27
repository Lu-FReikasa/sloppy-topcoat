"""Tests that are red without a draft too.

A whole suite that is red on the live code makes every draft red: its repair then changes code that
was right, and after a few rounds the drafts of every issue stop. So the red tests of a draft's
whole suite that stand in files the draft does not write run once more, on the live code the draft
was made from. A test that fails there with the same words is not the draft's. The draft passes only
when every red test is such a test and its run shows no error that the live code's run does not
show: the words of a summary line ("the hub said no") can hide another reason.

It is only ever an excuse for a test that has nothing to do with the issue: a test the issue or its
plan names is what the draft has to turn green. Whatever is not clear (a list that was cut, a node
that is away, a live code that moved, other words) excuses nothing, and the draft fails as it did
before. A test that fails now and then is green on the live code most of the time, so it is not
excused either."""

import logging
import re
import uuid
from collections.abc import Iterable
from typing import Any

from topcoat_hub.named_tests import live_run
from topcoat_hub.tools import Caller, ToolError

log = logging.getLogger(__name__)

MAX_FILES = 4  # test files run on the live code; more red files are something larger

# a line of pytest's short summary; "ERROR [topcoat_hub.x] ..." is a captured log record. The
# workshop runs in hub/, and a parameter in the id may hold spaces
_LINE = re.compile(
    r"^(FAILED|ERROR) (?:hub/)?(tests/[^\s\[:]+\.py)(::.+?)?(?: - (.*))?$", re.MULTILINE
)
# how the workshop's script (deploy/workshop/pytest/run-tests.sh) lists the errors of a red run; an
# image from before this list also cuts the summary lines at 80 characters, and excuses nothing
ERRORS_MARK = "=== the errors behind them, asserts too (times seen)"
MAX_ERRORS = 12  # lines of that list; a full one may be cut
MAX_ERROR_CHARS = 300  # of one line
_ERROR = re.compile(r"^(?:E +)?((?:[A-Za-z_.]*(?:Error|Exception): |assert ).*)$")
# what differs between two runs of the same failure
_VARIES = re.compile(
    r"\b0x[0-9a-f]+\b|\bpopen-gw\d+/|"
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.I,
)
# What the logging module prints when a task still logs after the tests closed its stream. It is in
# the whole run's error list, not in a few files' run, and no test is red for it: each red test is
# compared by its own words.
_LOG_NOISE = "ValueError: I/O operation on closed file."
_COUNT = re.compile(r"\b(\d+) (?:failed|errors?)\b")
_ENDED = re.compile(r"^.*\b\d+ (?:passed|failed|errors?)\b.* in \d.*$", re.MULTILINE)


def red_tests(output: str) -> dict[str, str]:
    """The red tests of a run of the hub's tests: ``FAILED tests/test_x.py::test_y`` -> what it
    said ("" when pytest cut it). Empty when the list is not whole (it names fewer tests than the
    summary counts)."""
    found: dict[str, str] = {}
    for kind, file, name, said in _LINE.findall(output):
        said = "" if said.rstrip().endswith("...") else _same(said)
        found.setdefault(f"{kind} {file}{name}", said)
    ended = _ENDED.findall(output)
    counted = sum(int(n) for n in _COUNT.findall(ended[-1])) if ended else 0
    return found if counted and len(found) == counted else {}


def _tests_ran(output: str) -> bool:
    """Whether a test passed: a suite that stopped at a file it could not import ran none."""
    ended = _ENDED.findall(output)
    return bool(ended) and re.search(r"\b[1-9]\d* passed\b", ended[-1]) is not None


def _same(text: str) -> str:
    """``text`` without what differs between two runs of the same failure."""
    return " ".join(_VARIES.sub("", text).split())


def new_errors(output: str, live: str) -> bool:
    """Whether the red run ``output`` shows an error the run of the live code does not show, or
    may (its list is missing or cut)."""
    if ERRORS_MARK not in output:
        return True
    # the list ends at the script's next heading (the node's result, D155)
    under = re.split(r"(?m)^=== ", output.rsplit(ERRORS_MARK, 1)[1])[0]
    listed = [re.sub(r"^\s*\d+ ", "", ln) for ln in under.splitlines() if ln.strip()]
    if len(listed) >= MAX_ERRORS or any(len(ln.encode()) >= MAX_ERROR_CHARS for ln in listed):
        return True
    there = {
        _same(m[1]) for ln in live.splitlines() if (m := _ERROR.match(re.sub(r"^\s*\d+ ", "", ln)))
    }
    return any(_same(ln) not in there for ln in listed if ln != _LOG_NOISE)


def file_of(test: str) -> str:
    """``hub/tests/test_x.py`` of ``FAILED tests/test_x.py::test_y``."""
    return "hub/" + test.split(" ", 1)[1].split("::", 1)[0]


def named_in(test: str, text: str) -> bool:
    """Whether ``text`` names the test or its file."""
    file, _, name = test.split(" ", 1)[1].partition("::")
    words = [file.rsplit("/", 1)[-1].removesuffix(".py")]
    words += re.sub(r"\[.*", "", name, flags=re.DOTALL).split("::")
    return any(w and re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) for w in words)


async def without_the_draft(
    fixes: Any,
    caller: Caller,
    node: uuid.UUID,
    *,
    output: str,
    base: str,
    written: Iterable[str],
    about: str,
) -> tuple[list[str], bool]:
    """``(tests, all)``: the red tests of ``output`` (a whole suite of a draft made from the commit
    ``base``) that are red on the live code too, and whether they explain the whole red run.
    ``written``: the files the draft writes; ``about``: the text of the issue and its plan."""
    from topcoat_hub.issue_fixes import FixError

    red = red_tests(output)
    mine = set(written)
    files = list(dict.fromkeys(file_of(t) for t in red))
    if not red or not base or not _tests_ran(output) or len(files) > MAX_FILES or mine & set(files):
        return [], False
    if any(named_in(t, about) for t in red):
        return [], False
    paths = [f.removeprefix("hub/") for f in files]
    try:
        state, live, commit = await live_run(fixes, caller, node, paths, False)
    except (FixError, ToolError, TimeoutError) as exc:
        log.info("fixes: the red tests did not run on the live code (%s)", exc)
        return [], False
    if state != "failed" or commit != base:
        return [], False
    there = red_tests(live)
    known = [t for t, said in red.items() if said and there.get(t) == said]
    every = len(known) == len(red)
    if every and new_errors(output, live):
        log.info("fixes: the red run shows an error the live code does not, nothing is excused")
        return [], False  # one of them fails for the draft's reason, and nothing says which
    return [t.split(" ", 1)[1] for t in known], every
