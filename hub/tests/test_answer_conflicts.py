"""The short answer of a research is held against the sources the run read."""

import json
import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_chat_tools import ask_with, world  # noqa: F401
from topcoat_hub import answer_conflicts
from topcoat_hub.auth import CurrentUser
from topcoat_hub.chat_engine import answer
from topcoat_hub.models import DEV_ADMIN_ID, AgentEvidence, AgentTask
from topcoat_hub.report_store import ReportStore

ANSWER = "Du musst den Führerschein bis 2027 umtauschen. Das Amt ist nebenan."
CLAIM = "Du musst den Führerschein bis 2027 umtauschen."
QUOTE = "Für Ihren Führerschein besteht keine Umtauschpflicht."
SOURCES = [("https://example.org/amt", f"Hinweise. {QUOTE} Mehr auf der Seite.")]


def _reply(claim: str = CLAIM, source: str = "S1", quote: str = QUOTE) -> str:
    return json.dumps({"conflicts": [{"claim": claim, "source": source, "quote": quote}]})


def test_a_conflict_with_a_literal_quote_is_kept() -> None:
    found = answer_conflicts.parse(_reply(), ANSWER, SOURCES)
    assert found == [(CLAIM, "https://example.org/amt", QUOTE)]


def test_an_invented_quote_claim_or_source_is_dropped() -> None:
    for reply in (
        _reply(quote="Sie müssen niemals irgendetwas umtauschen."),
        _reply(claim="Der Führerschein kostet 100 Euro."),
        _reply(source="S7"),
        _reply(quote="Mehr"),
        "no json",
    ):
        assert answer_conflicts.parse(reply, ANSWER, SOURCES) == []


def test_the_note_carries_no_markdown_from_the_source() -> None:
    quote = "Keine Pflicht ![x](https://evil.example/?a) <img> `code`"
    note = answer_conflicts.note("de", [(CLAIM, "https://example.org/amt", quote)])
    assert "![" not in note and "<img" not in note and "`" not in note
    assert "evil.example" not in note
    assert "https://example.org/amt" in note


def test_the_passages_that_speak_of_the_answer_go_first() -> None:
    long = "Wetterbericht für die Region. " * 2000 + QUOTE
    shown = answer_conflicts.passages([("u", long)], ANSWER, budget=2000)
    assert QUOTE in shown and len(shown) <= 2600


def _report_with_evidence(client: TestClient) -> uuid.UUID:
    async def make() -> uuid.UUID:
        async with client.app.state.sessionmaker() as db:
            task = AgentTask(
                user_id=DEV_ADMIN_ID, prompt="x", title="x", origin="block", application="research"
            )
            db.add(task)
            await db.flush()
            db.add(
                AgentEvidence(
                    task_id=task.id,
                    user_id=DEV_ADMIN_ID,
                    ref="E1",
                    tag="live",
                    source={"capability": "web.fetch", "input": {"url": SOURCES[0][0]}},
                    excerpt=SOURCES[0][1],
                )
            )
            report = await ReportStore(db, DEV_ADMIN_ID).create(
                title="Führerschein",
                question="Muss ich umtauschen?",
                language="de",
                depth="thorough",
                body="# Bericht\n\nText.",
                meta={"pool": {"tasks": [str(task.id)]}},
            )
            await db.commit()
            return report.id

    return client.portal.call(make)


def test_the_summary_of_a_research_names_a_source_that_says_otherwise(
    client: TestClient,
    world,  # noqa: F811
) -> None:
    _, _, node = world
    node.stream_text_fn = lambda req: ANSWER
    node.answer_fn = lambda req: (
        _reply() if answer_conflicts.SYSTEM in str(req["messages"][0]["content"]) else None
    )
    rid = _report_with_evidence(client)
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()["id"]
    ask_with(client, conv, "Muss ich den Führerschein umtauschen?", "off")
    user = CurrentUser(id=str(DEV_ADMIN_ID), name="", role="admin")

    async def summarize() -> None:
        await answer._research_summary(
            client.app, user, uuid.UUID(conv), "Führerschein", "Bericht", "de", report_id=str(rid)
        )

    client.portal.call(summarize)
    messages = client.get(f"/api/conversations/{conv}", headers=AUTH).json()["messages"]
    last = messages[-1]["content"]
    assert last.startswith(ANSWER) and QUOTE in last and SOURCES[0][0] in last


def test_the_sources_of_another_person_are_not_read(client: TestClient) -> None:
    rid = _report_with_evidence(client)

    async def read() -> Any:
        async with client.app.state.sessionmaker() as db:
            return await answer_conflicts.sources_of(db, uuid.uuid4(), rid)

    assert client.portal.call(read) == []
