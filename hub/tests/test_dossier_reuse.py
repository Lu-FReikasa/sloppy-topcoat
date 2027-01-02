"""Dossiers as the person's own knowledge base (lu, 2027-01-01): unreleased research reports are
searchable for Research and the chat only, and a report says when searches missed an engine."""

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from topcoat_hub import knowledge_rules, report_knowledge, report_service, search_gate, tools
from topcoat_hub.knowledge_rules import UNREVIEWED_APPLICATIONS
from topcoat_hub.knowledge_store import KnowledgeStore


def pair(question: str, day: int, *, released: int | None = None, **meta: Any) -> tuple[Any, Any]:
    report = SimpleNamespace(
        id=uuid.uuid4(),
        title=question,
        question=question,
        application=meta.pop("application", "research"),
        released_version=released,
        current_version=1,
    )
    when = datetime(2026, 12, day, tzinfo=UTC)
    return report, SimpleNamespace(version=1, body=f"body {day}", created_at=when, meta=meta)


def test_only_the_newest_unreleased_research_dossier_of_a_question_is_indexed() -> None:
    files = report_knowledge.unreviewed_files(
        [
            pair("How does X work", 1),
            pair("how  does x work", 5),
            pair("released one", 2, released=1),
            pair("ended early", 3, stop_reason="no_progress"),
            pair("a wiki page", 4, application="wiki"),
        ]
    )
    (text,) = files.values()
    assert "body 5" in text and "Unreviewed dossier of 2026-12-05" in text


def test_only_research_and_chat_may_read_unreviewed_dossiers() -> None:
    assert set(UNREVIEWED_APPLICATIONS) == {"research", "chat"}
    default = KnowledgeStore(None, uuid.uuid4())  # type: ignore[arg-type]
    assert default.unreviewed is False
    assert "knowledge_sources.name !=" in str(default._readable())


def test_a_search_without_brave_is_counted_and_a_hit_text_about_it_is_not() -> None:
    down = json.dumps({"count": 1, "results": [], "unresponsive": [{"engine": "braveapi"}]})
    talk = json.dumps({"count": 1, "results": [{"snippet": 'the "braveapi" engine'}]})
    assert report_service.gaps_in([down, talk], ["braveapi"]) == (1, "braveapi")


def test_the_same_words_in_another_order_are_one_search_but_a_phrase_is_not() -> None:
    def key(query: str) -> str:
        return search_gate.cache_key("n", {"query": query})

    assert key("jellyfin plex menus") == key("Menus  plex jellyfin")
    assert key('"to be" or not') != key('be to" not or "')
    assert key("site:example.org a b") != key("b a site:example.org")


def test_after_an_unreviewed_dossier_only_reads_run_without_a_click() -> None:
    caller = tools.Caller(uuid.uuid4(), True, "agent")
    scratch = {"scratch": True}
    assert tools.runs_without_click(caller, scratch)
    assert knowledge_rules.holds_unreviewed({"hits": [{"source": "Dossiers (ungeprüft)"}]})
    assert knowledge_rules.holds_unreviewed(json.dumps({"source": "Dossiers (ungeprüft)"}))
    assert not knowledge_rules.holds_unreviewed({"hits": [{"source": "Berichte"}]})
    careful = replace(caller, card_only=True)
    assert not tools.runs_without_click(careful, scratch)
    assert tools.runs_without_click(careful, {"read_only": True})
