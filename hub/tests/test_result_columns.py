"""Result columns by role, not by one German name (X2 step 2): the evidence column of an English
form counts like a Beleg, a verdict is read in English and in the old German words, and the report
shows the hub's label."""

from topcoat_hub import result_columns as rc
from topcoat_hub.project_check import row_lines
from topcoat_hub.project_results import result_document
from topcoat_hub.project_revise import unknown_refs


def test_a_column_is_known_by_its_role_in_either_language() -> None:
    assert rc.role_of("Beleg (Pfad/Zeile)") == rc.EVIDENCE
    assert rc.role_of(" Evidence ") == rc.EVIDENCE
    assert rc.role_of("Befund") == rc.VERDICT and rc.role_of("Verdict") == rc.VERDICT
    assert rc.role_of("Neuer  Stand") == rc.NEW_STATE and rc.role_of("New state") == rc.NEW_STATE
    assert rc.role_of("Aussage") is None and rc.role_of("Quelle") is None


def test_a_verdict_is_read_in_english_and_in_the_old_words_and_prose_is_none() -> None:
    assert rc.verdict_of("outdated") == "outdated"
    assert rc.verdict_of(" **Veraltet.** ") == "outdated"
    assert rc.verdict_of("unzutreffend") == "wrong" and rc.verdict_of("Unklar") == "unclear"
    assert rc.verdict_of("Bild-Code liegt in images/") is None and rc.verdict_of(None) is None
    assert rc.verdict_label("aktuell", "en") == "current"
    assert rc.verdict_label("wrong", "de") == "unzutreffend"
    assert rc.verdict_label("vielleicht", "de") is None


def test_an_english_form_cites_its_sources_like_a_german_one() -> None:
    row = {"Claim": "three migrations", "Verdict": "outdated", "Evidence": "E2"}
    text = row_lines([row], {"E2": "rr01 si01 cn01"})
    assert "Beleg: E2" in text and "rr01" in text and "Evidence:" not in text.split("Rows:")[1]
    assert unknown_refs([row], {"E2"}) == [] and unknown_refs([row], {"E1"}) == [1]


def test_the_report_shows_verdicts_as_the_hubs_label_for_new_and_old_tables() -> None:
    table = [
        {"Aussage": "a", "Befund": "outdated", "Beleg": "F3"},
        {"Aussage": "b", "Befund": "aktuell", "Beleg": "F1"},
        {"Aussage": "c", "Befund": "free words", "Beleg": "F2"},
    ]
    doc = result_document(
        {"summary": "s", "table": table}, "in_review", "", "t1", ["Aussage", "Befund", "Beleg"]
    )
    assert "| a | veraltet | F3 |" in doc and "| b | aktuell | F1 |" in doc
    assert "| c | free words | F2 |" in doc
    english = result_document(
        {"summary": "s", "table": table[:1]},
        "in_review",
        "",
        "t1",
        ["Aussage", "Befund", "Beleg"],
        language="en",
    )
    assert "| a | outdated | F3 |" in english


def test_the_report_shows_a_doc_section_as_its_heading_for_keys_and_old_names() -> None:
    table = [
        {"Abschnitt": "purpose", "Text": "a", "Beleg": "E1"},
        {"Abschnitt": "Ablauf", "Text": "b", "Beleg": "E1"},
        {"Abschnitt": "Sonstiges", "Text": "c", "Beleg": "E1"},
    ]
    doc = result_document({"table": table}, "in_review", "", "t1", ["Abschnitt", "Text", "Beleg"])
    assert "| Zweck | a | E1 |" in doc and "| Ablauf | b | E1 |" in doc
    assert "| Sonstiges | c | E1 |" in doc
    row = {"Section": "Zweck", "Text": "a", "Evidence": "E1"}
    english = result_document(
        {"table": [row]}, "in_review", "", "t1", ["Section", "Text", "Evidence"], language="en"
    )
    assert "| Purpose | a | E1 |" in english
