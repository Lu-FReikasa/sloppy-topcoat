"""The hub tests a change of web/ alone still runs: those that read files of the GUI.

The workshop runs only these (and the web checks) for such a draft: deploy/workshop/pytest/
run-tests.sh reads the list below when it is given this file, issue_fixes.py gives it. A new test
that reads web/ belongs in the list; the guard below says so."""

import re
from pathlib import Path

READERS = (
    "test_block_editor_kinds.py",
    "test_draft_checks.py",  # only quotes such a path; cheap, so listed rather than excused
    "test_gui_map.py",
    "test_gui_names_i18n.py",
    "test_handbook.py",
    "test_hub_texts.py",
    "test_security_headers.py",
    "test_stream_keepalive.py",
    "test_theme_lint.py",
    "test_tool_groups_needs.py",
)

# a path below the repository root that goes into web/
_READS_WEB = re.compile(r"""(?:parents\[\d\]\)?|\b(?:ROOT|REPO|REPO_ROOT)\b)\s*/\s*["']web\b""")


def test_every_hub_test_that_reads_the_gui_is_listed() -> None:
    here = Path(__file__).parent
    readers = {
        p.name
        for p in here.glob("test_*.py")
        if p.name != Path(__file__).name and _READS_WEB.search(p.read_text(encoding="utf-8"))
    }
    assert not readers - set(READERS), "add these to READERS above"
    assert all((here / name).is_file() for name in READERS)
