"""Tests that are red without a draft too.

A whole suite that is red on the live code makes every draft red: its repair then changes code that
was right, and after a few rounds the drafts of every issue stop. So the red tests of a draft's
whole suite that stand in files the draft does not write run once more, on the live code the draft
was made from. A test that fails there with the same words is not the draft's.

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
_COUNT = re.compile(r"\b(\d+) (?:failed|errors?)\b")
_ENDED = re.compile(r"^.*\b\d+ (?:passed|failed|errors?)\b.* in \d.*$", re.MULTILINE)


def red_tests(output: str) -> dict[str, str]:
    """The red tests of a run of the hub's tests: ``FAILED tests/test_x.py::test_y`` -> what it
    said. Empty when the list is not whole (it names fewer tests than
    the summary counts)."""
    found = {
        f"{kind} {file}{name}": " ".join(said.split())
        for kind, file, name, said in _LINE.findall(output)
    }
    ended = _ENDED.findall(output)
    counted = sum(int(n) for n in _COUNT.findall(ended[-1])) if ended else 0
    return found if counted and len(found) == counted else {}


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
    ``base``) that are red on the live code too, and whether that is every one of them. ``written``:
    the files the draft writes; ``about``: the text of the issue and its plan."""
    from topcoat_hub.issue_fixes import FixError

    red = red_tests(output)
    mine = set(written)
    files = list(dict.fromkeys(file_of(t) for t in red))
    if not red or not base or len(files) > MAX_FILES or mine & set(files):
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
    return [t.split(" ", 1)[1] for t in known], len(known) == len(red)
