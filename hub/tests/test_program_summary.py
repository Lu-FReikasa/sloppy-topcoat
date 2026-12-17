"""The one line a finished program task shows (project_runs.program_summary): an investigation that
wrote a report says so and names a refused plan, instead of "0 result rows" (live 2026-12-16)."""

from topcoat_hub.issue_investigation import REFUSED_PLAN
from topcoat_hub.project_runs import program_summary


def test_rows_are_counted_as_before() -> None:
    assert program_summary({"program": "p", "table": [{}, {}]}) == "2 result rows by the program p"
    assert program_summary({"program": "p"}) == "0 result rows by the program p"


def test_a_report_with_a_refused_plan_names_the_reason() -> None:
    text = f"## Problem\nx\n\n{REFUSED_PLAN}step 4 shows no confirmation path"
    got = program_summary({"program": "issue_investigate", "report": {"text": text}})
    assert got == "report by issue_investigate; plan refused: step 4 shows no confirmation path"


def test_a_report_without_refusal_is_a_report() -> None:
    got = program_summary({"program": "issue_investigate", "report": {"text": "## Problem\nx"}})
    assert got == "report by issue_investigate"
