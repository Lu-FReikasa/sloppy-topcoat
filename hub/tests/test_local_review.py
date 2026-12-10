"""The local review step (B3, local_review.py): findings with path:line and a verdict from the
hub's checks over the added lines and the review run's answer; read-only."""

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from topcoat_hub import local_review as lr
from topcoat_hub.blocks import builtin

DIFF = """diff --git a/node/internal/x/run.go b/node/internal/x/run.go
--- a/node/internal/x/run.go
+++ b/node/internal/x/run.go
@@ -10,2 +10,4 @@ func run() {
 \ta := 1
+\tcmd := exec.Command("sh", "-c", in.Line)
+\t// see https://example.com/docs for the format
 \tb := 2
diff --git a/hub/src/topcoat_hub/api/things.py b/hub/src/topcoat_hub/api/things.py
--- a/hub/src/topcoat_hub/api/things.py
+++ b/hub/src/topcoat_hub/api/things.py
@@ -1 +1,5 @@
 x = 1
+@router.post("/things")
+async def make(db):
+    rows = await db.scalars(select(Thing))
+    return httpx.get("https://tracker.invalid/ping")
diff --git a/web/src/i18n/en.json b/web/src/i18n/en.json
--- a/web/src/i18n/en.json
+++ b/web/src/i18n/en.json
@@ -3,1 +3,3 @@
   "a": "A",
+  "keep": "Keep",
+  "drop": "Drop",
diff --git a/web/src/i18n/de.json b/web/src/i18n/de.json
--- a/web/src/i18n/de.json
+++ b/web/src/i18n/de.json
@@ -3,1 +3,2 @@
   "a": "A",
+  "keep": "Behalten",
diff --git a/hub/tests/test_things.py b/hub/tests/test_things.py
--- /dev/null
+++ b/hub/tests/test_things.py
@@ -0,0 +1,2 @@
+import subprocess
+subprocess.run(["true"])
"""


def test_added_lines_carry_their_new_line_numbers() -> None:
    added = lr.added_lines(DIFF.replace("\n", "\r\n"))  # a CRLF diff reads the same
    first = added[0]
    assert (first.path, first.line) == ("node/internal/x/run.go", 11)
    assert ("hub/src/topcoat_hub/api/things.py", 5) in {(a.path, a.line) for a in added}


def test_an_added_line_that_looks_like_a_header_stays_in_its_file() -> None:
    """Inside a hunk the header's counts decide: an added "++ x" (a diff quoted in a doc or a
    fixture) is a line of this file, not the next file's name (B3 review)."""
    diff = (
        "--- a/hub/src/topcoat_hub/q.py\n+++ b/hub/src/topcoat_hub/q.py\n@@ -1 +1,4 @@\n x\n"
        "+++ b/elsewhere.py\n"
        "+\n"
        "+subprocess.run(cmd)\n"
        "\\ No newline at end of file\n"
    )
    added = lr.added_lines(diff)
    assert [(a.path, a.line) for a in added] == [("hub/src/topcoat_hub/q.py", n) for n in (2, 3, 4)]
    assert [f.rule for f in lr.hub_findings(diff)] == ["no_shell"]


def test_the_hubs_checks_name_rule_and_place() -> None:
    found = {(f.path, f.line, f.rule) for f in lr.hub_findings(DIFF)}
    assert ("node/internal/x/run.go", 11, "no_shell") in found
    assert ("hub/src/topcoat_hub/api/things.py", 2, "person_click") in found
    assert ("hub/src/topcoat_hub/api/things.py", 4, "user_id_scope") in found
    assert ("hub/src/topcoat_hub/api/things.py", 5, "no_new_outbound") in found
    assert ("web/src/i18n/en.json", 5, "strings_en_de") in found  # "drop" has no German
    # a URL in a comment and a test that runs a process are no findings
    assert not any(f[1] == 12 for f in found if f[0] == "node/internal/x/run.go")
    assert not any(f[0].startswith("hub/tests/") for f in found)
    assert all(f.by == "hub" for f in lr.hub_findings(DIFF))


def test_a_scoped_query_and_a_loopback_url_are_fine() -> None:
    diff = (
        "--- a/hub/src/topcoat_hub/q.py\n+++ b/hub/src/topcoat_hub/q.py\n@@ -1 +1,3 @@\n x\n"
        "+rows = select(Thing).where(Thing.user_id == user_id)\n"
        '+URL = "http://127.0.0.1:8080/health"\n'
    )
    assert lr.hub_findings(diff) == []


def test_the_review_runs_answer_and_the_verdict() -> None:
    answer = (
        "```json\n"
        + json.dumps(
            {
                "verdict": "changes",
                "findings": [
                    {"path": "web/src/a.tsx", "line": "12", "text": "the brief asks for a reload"},
                    {"path": "x", "text": ""},
                ],
            }
        )
        + "\n```"
    )
    said, found = lr.parse(answer)
    assert said == "changes" and len(found) == 1
    assert found[0].line == 12 and found[0].rule == "acceptance" and found[0].by == "model"
    assert lr.parse("no json at all") == ("unclear", [])
    assert lr.verdict_of("pass", [], []) == "pass"
    assert lr.verdict_of("unclear", [], []) == "unclear"
    hub = lr.hub_findings(DIFF)
    assert lr.verdict_of("pass", hub, []) == "changes"  # the hub's findings outweigh a pass
    text = lr.report("changes", hub, found, cut=True)
    assert "`web/src/a.tsx:12` [acceptance]" in text and "its end was not reviewed" in text
    assert "still goes to Claude" in text


def test_the_material_cuts_a_long_diff() -> None:
    text, cut = lr.material("# Brief for Claude: X", "+x\n" * 20000, [])
    assert cut and "[... the diff is cut here]" in text and "- none" in text
    assert len(text) < lr.MAX_DIFF_CHARS + 2000


def test_the_review_program_uses_no_tool() -> None:
    """Read-only by construction: the program has one ask and no tool block at all."""
    stack = builtin.PROGRAMS["issue_review"]["stack"]
    assert [b["b"] for b in stack] == ["ask"]


async def _issue(client: TestClient) -> tuple[Any, Any]:
    from topcoat_hub.models import DEV_ADMIN_ID as USER
    from topcoat_hub.project_store import ProjectStore

    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Review {uuid.uuid4().hex[:6]}")
    return USER, await store.create_node(
        USER,
        project.id,
        kind="task",
        title="Things",
        body="Art: issue\n",
        fields={"run": {"application": "dev", "program": "issue_review", "result": ["Diagnose"]}},
    )


@pytest.mark.asyncio
async def test_the_run_reads_the_newest_fix_and_files_findings(client: TestClient) -> None:
    from topcoat_hub.project_runs import RunError

    user, issue = await _issue(client)
    runs = client.app.state.project_runs
    fixes: list[object] = []

    async def of_issue(user_id: object, issue_id: object) -> list[object]:
        return fixes

    runs.fixes = SimpleNamespace(of_issue=of_issue)
    with pytest.raises(RunError, match="no fix with a diff"):
        await runs._review_material(user, issue)
    fixes += [
        SimpleNamespace(id="f0", diff="old", state="discarded", created_at=None, summary=""),
        SimpleNamespace(id="f1", diff=DIFF, state="passed", created_at=None, summary="Things"),
    ]
    text = await runs._review_material(user, issue)
    assert text.startswith("# The fix to review: Things") and "exec.Command" in text
    assert "(no brief:" in text  # the empty template is no brief
    assert "[no_shell]" in text
    answer = json.dumps({"verdict": "pass", "findings": []})
    report, outcome, problems = runs._review_report(issue.id, answer)
    assert outcome == "review_changes" and any("[no_shell]" in p for p in problems)
    assert "node/internal/x/run.go:11" in report
    # the findings were the run's: a second answer without a run has none of them
    assert runs._review_report(issue.id, answer)[1] == "review_pass"
