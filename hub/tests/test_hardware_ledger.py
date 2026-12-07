"""``docs/HARDWARE-CHECKS.md`` lists every file that carries the mark
``UNVERIFIED on real hardware`` (#627): a new mark needs a line there, and a line goes once its
file has no mark left."""

import os
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / "docs" / "HARDWARE-CHECKS.md"
MARK = b"UNVERIFIED on real hardware"

# directories that are built, fetched or tool state, not sources
SKIP_DIRS = {"node_modules", "target", "dist", "__pycache__"}
# rule texts that name the mark, decisions (history), the ledger itself, and the image
# generation runner (the maintainer's area)
NOT_LISTED = {
    "CLAUDE.md",
    "docs/DEVELOPMENT.md",
    "docs/HARDWARE-CHECKS.md",
    "hub/tests/test_hardware_ledger.py",
    "node/README.md",
    "node/internal/providers/runner/sdserver.go",
}
NOT_LISTED_DIRS = ("docs/decisions/",)


def marked_files() -> set[str]:
    found: set[str] = set()
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        for name in files:
            path = Path(root) / name
            rel = path.relative_to(REPO).as_posix()
            if rel in NOT_LISTED or rel.startswith(NOT_LISTED_DIRS):
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                if MARK in path.read_bytes():
                    found.add(rel)
            except OSError:
                continue
    return found


def ledger_files() -> set[str]:
    rows = re.findall(r"^\| `([^`]+)` \|", LEDGER.read_text(encoding="utf-8"), flags=re.MULTILINE)
    return set(rows)


def test_every_marked_file_has_a_line_in_the_ledger() -> None:
    missing = sorted(marked_files() - ledger_files())
    assert not missing, f"add these files to docs/HARDWARE-CHECKS.md: {missing}"


def test_every_line_of_the_ledger_still_has_its_mark() -> None:
    gone = sorted(ledger_files() - marked_files())
    assert not gone, f"no mark left, drop their lines from docs/HARDWARE-CHECKS.md: {gone}"


def test_the_ledger_names_no_file_twice() -> None:
    text = LEDGER.read_text(encoding="utf-8")
    rows = re.findall(r"^\| `([^`]+)` \|", text, flags=re.MULTILINE)
    assert len(rows) == len(set(rows))
