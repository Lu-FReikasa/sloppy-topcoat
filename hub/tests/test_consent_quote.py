"""A page's consent banner is no evidence for a claim."""

from types import SimpleNamespace

from topcoat_hub.message_result import findings_of
from topcoat_hub.report_doc import _for_reader, _holder
from topcoat_hub.report_service import question_of

BANNER = "Wir verwenden Cookies, um den Führerschein-Antrag und diese Webseite zu verbessern."
FACT = "Der Umtausch kostet 25 Euro."


def _findings(claim: str, excerpt: str) -> tuple[list[dict], list[str]]:
    rows = [SimpleNamespace(ref="E1", excerpt=excerpt, source={"url": "https://example.org"})]
    return findings_of([{"claim": claim, "evidence": ["E1"]}], rows)


def test_the_quote_is_not_taken_from_the_banner() -> None:
    claim = "Der Führerschein-Antrag kostet Geld."
    (found,), _ = _findings(claim, f"{BANNER}\n{FACT}")
    assert found["quote"] == FACT
    # as a tool's JSON keeps it: the line ends are written out, the quote stays a literal piece
    stored = '{"status":200,"text":"' + BANNER + "\\n" + FACT + '"}'
    (found,), _ = _findings(claim, stored)
    assert "Cookies" not in found["quote"] and found["quote"] in stored


def test_a_page_that_is_only_a_banner_backs_nothing() -> None:
    findings, still_open = _findings("Der Führerschein-Antrag kostet Geld.", BANNER)
    assert findings == [] and len(still_open) == 1


def test_a_claim_about_cookies_may_quote_them() -> None:
    (found,), _ = _findings("Die Webseite verwendet Cookies.", BANNER)
    assert found["quote"] == BANNER


def test_the_runs_own_quote_is_used_where_a_cited_source_holds_it() -> None:
    rows = [
        SimpleNamespace(ref="E1", excerpt="Vorspann über Führerscheine.", source={}),
        SimpleNamespace(
            ref="E2", excerpt='{"text":"Es droht ein Verwarnungsgeld\\nvon zehn Euro."}', source={}
        ),
    ]
    claim = {
        "claim": "Bei Führerscheine droht ein Verwarnungsgeld von 10 Euro.",
        "evidence": ["E1", "E2"],
        "quote": "Verwarnungsgeld von zehn Euro",
    }
    (found,), _ = findings_of([claim], rows)
    assert found["quote"] == "Verwarnungsgeld von zehn Euro" and found["source_url"].endswith("#E2")


def test_an_assumption_gets_no_quote() -> None:
    rows = [SimpleNamespace(ref="E1", excerpt=FACT, source={})]
    claim = {"claim": "Der Umtausch kostet 25 Euro.", "evidence": ["E1"], "tag": "assumption"}
    assert findings_of([claim], rows)[0] == []


def test_the_question_of_a_report_holds_no_words_of_the_hub() -> None:
    prompt = (
        "[request from assistant in the project X]\nreply_to: 1\ndepth: default\n\n"
        "Recherche zum Umtausch.\n\nWhat the person themselves wrote or said before this, oldest "
        "first.\n> Bitte recherchiere.\n> \nWhen you are done, answer with research.message.send."
    )
    assert question_of(prompt) == "Recherche zum Umtausch."
    assert _for_reader("Es gilt 2033. Zugestellt per research.message.send.") == "Es gilt 2033."


def test_a_navigation_line_is_no_quote() -> None:
    claim = "Der Umtausch in Deutschland kostet Geld."
    assert _findings(claim, "DirektZu:\nZum Inhalt:")[0] == []


def test_the_number_next_to_a_quote_is_the_source_that_holds_it() -> None:
    rows = {
        "E1": SimpleNamespace(excerpt="Bussgeldkatalog nennt den Januar als Frist."),
        "E2": SimpleNamespace(excerpt="Das Ministerium nennt den Juli als Frist."),
    }
    assert _holder("Ministerium nennt den Juli", ["E1", "E2"], rows) == "E2"


def test_the_brief_of_a_handed_on_order_is_not_the_question() -> None:
    prompt = "[request from assistant]\nreply_to: 1\n\nUmtausch klären.\n**Goal**\n- Frist"
    assert question_of(prompt) == "Umtausch klären."
