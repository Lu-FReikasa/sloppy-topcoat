"""What a machine works on is answered from what runs, not by a model."""

from datetime import UTC, datetime, timedelta

import pytest

from topcoat_hub import research_recall, work_question
from topcoat_hub.running_item import Running

NODES = ["node-nvidia", "node-amd", "hub"]
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "text",
    [
        "Woran arbeitet node-nvidia?",
        "Was macht node-nvidia gerade?",
        "was läuft aktuell auf node-nvidia",
        "What is node-nvidia working on right now?",
    ],
)
def test_the_plain_question_names_the_node(text: str) -> None:
    assert work_question.asks(text, NODES) == "node-nvidia"


@pytest.mark.parametrize(
    "text",
    [
        "Was macht node-nvidia so langsam?",
        "Woran arbeitet node-nvidia? Und starte ihn neu.",
        "Woran arbeitest du?",
        "Was läuft auf allen Servern?",
    ],
)
def test_anything_else_takes_its_normal_way(text: str) -> None:
    assert work_question.asks(text, NODES) is None


def test_the_answer_lists_what_runs_there_and_nothing_else() -> None:
    since = NOW - timedelta(minutes=12)
    entries = [
        Running("task", "1", "Recherche Fristen", "research", since, nodes=["node-nvidia"]),
        Running("task", "2", "Anderswo", "dev", since, nodes=["node-amd"]),
        Running("task", "3", "Fertig", "dev", since, nodes=["node-nvidia"], ended="done"),
    ]
    said = work_question.text(entries, "node-nvidia", "de", NOW)
    assert said == "Auf node-nvidia gerade von dir:\n- Recherche Fristen (läuft, seit 12 Min.)"
    assert "keine Arbeit" in work_question.text([], "node-nvidia", "de", NOW)


def test_filler_words_do_not_match_an_old_report() -> None:
    old = research_recall.Candidate("1", "Genauer Vergleich", "Was konkret kann das Plugin?", NOW)
    assert research_recall.best("Weißt du was genaueres und konkretes dazu?", [old]) is None


def test_a_whole_name_wins_over_the_end_of_another() -> None:
    nodes = ["dev-nvidia", "nvidia", "hub"]
    assert work_question.asks("Woran arbeitet nvidia?", nodes) == "nvidia"
    assert work_question.asks("Woran arbeitet dev-nvidia?", nodes) == "dev-nvidia"
    # two machines end alike and neither is meant by its whole name: the model may ask back
    assert work_question.asks("Woran arbeitet nvidia?", ["dev-nvidia", "lab-nvidia"]) is None
