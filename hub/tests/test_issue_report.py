"""The issue_check report as the form issue_report (X2 step 2): the hub renders the sections with
its own headings, a question is told from a diagnosis by the object, not by a German heading, and
an answer that is no such object stays as it came."""

import json

from jsonschema import Draft202012Validator

from topcoat_hub import issue_report, output_schemas
from topcoat_hub.blocks import builtin

DIAGNOSIS = {
    "cause": "Der Zähler liest None.",
    "evidence": [{"place": "hub/src/topcoat_hub/x.py:12", "quote": "n = len(\n  text)"}],
    "affected": "`x.py`, `count`",
    "confidence": "medium",
    "confidence_why": "nur eine Stelle gelesen",
    "fix_sketch": "None als 0 zählen.\nIn `count`.",
    "test": "count(None) == 0",
}


def test_a_diagnosis_is_rendered_with_the_hubs_headings_in_either_language() -> None:
    text, asks = issue_report.render(json.dumps({"diagnosis": DIAGNOSIS})) or ("", True)
    assert not asks
    assert text.index("## Ursache") < text.index("## Belege") < text.index("## Test")
    assert "- `hub/src/topcoat_hub/x.py:12`: n = len( text)" in text
    assert "## Sicherheit\nmittel: nur eine Stelle gelesen" in text
    assert "None als 0 zählen.\nIn `count`." in text  # the sketch keeps its lines
    english, _ = issue_report.render(json.dumps({"diagnosis": DIAGNOSIS}), "en") or ("", True)
    assert "## Cause" in english and "## Confidence\nmedium:" in english


def test_a_question_asks_the_person_and_markdown_or_other_json_stays_as_it_came() -> None:
    shown = issue_report.render('{"question": {"read": "hub/a.py", "ask": "Welches Fenster?"}}')
    assert shown == ("## Gelesen\nhub/a.py\n\n## Rückfrage\nWelches Fenster?", True)
    assert issue_report.render("## Ursache\nx") is None
    assert issue_report.render('{"summary": "x"}') is None
    assert issue_report.render('## Ursache\n`x = {"a": 1}`') is None
    # a model without the form that writes a line before its object still asks the person
    led = 'Hier die Antwort:\n{"question": {"read": "hub/a.py", "ask": "Welches Fenster?"}}'
    assert issue_report.render(led) == shown
    fenced = "```json\n" + json.dumps({"diagnosis": {**DIAGNOSIS, "confidence": "sure"}}) + "\n```"
    text, asks = issue_report.render(fenced) or ("", True)
    assert not asks and "## Sicherheit\n(keine Angabe): " in text


def test_the_program_asks_for_the_form_and_the_form_takes_both_answers() -> None:
    asks = [
        b for b in builtin.ISSUE_CHECK["stack"] if isinstance(b, dict) and b.get("out") == "draft"
    ]
    assert [b.get("schema") for b in asks] == ["issue_report"]
    form = Draft202012Validator(output_schemas.get("issue_report"))
    assert form.is_valid({"diagnosis": DIAGNOSIS})
    assert form.is_valid({"question": {"read": "r", "ask": "a"}})
    assert not form.is_valid({"diagnosis": {**DIAGNOSIS, "confidence": "hoch"}})
