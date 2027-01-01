"""The comment above a declaration stays when an edit writes the declaration anew.

A model asked to change a function copies it into OLD with the comment above it and writes NEW
without that comment (live 2027-01-01: ``glideTo`` lost its doc comment). No test sees it.
"""

import re

_DECLARES = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function|class|const|interface|type|def|func(?:\s*\([^)]*\))?)\s+(\w+)"
)
_COMMENT = ("//", "#")


def _comment_start(lines: list[str], end: int) -> int:
    """Where the comment that ends right above line ``end`` begins; ``end`` when there is none."""
    start = end
    while start:
        line = lines[start - 1].strip()
        if line.startswith(_COMMENT):
            start -= 1
            continue
        if not line.endswith("*/"):
            break
        opened = start - 1
        while opened >= 0 and "/*" not in lines[opened]:
            opened -= 1
        if opened < 0 or not lines[opened].strip().startswith("/*"):
            break  # the comment's start is not in the block, or it follows code on its line
        start = opened
    return start


def _declarations(lines: list[str]) -> dict[str, int]:
    """Each declared name and the first line of its head (its decorators included)."""
    found: dict[str, int] = {}
    for i, line in enumerate(lines):
        if match := _DECLARES.match(line):
            head = i
            while head and lines[head - 1].strip().startswith("@"):
                head -= 1
            found.setdefault(match.group(1), head)
    return found


def kept(old: str, new: str) -> str:
    """``new`` with the comments ``old`` has above a declaration that ``new`` writes bare."""
    before, after = old.splitlines(), new.splitlines()
    was = _declarations(before)
    # from the end, so that a line number found stays right while lines go in above later ones
    for name, head in sorted(_declarations(after).items(), key=lambda d: -d[1]):
        if name not in was or _comment_start(after, head) != head:
            continue
        start = _comment_start(before, was[name])
        comment = before[start : was[name]]
        if comment and not all(line in after for line in comment):
            after[head:head] = comment
    return "\n".join(after) + ("\n" if new.endswith("\n") else "")
