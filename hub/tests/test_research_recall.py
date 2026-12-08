"""#818: a question about an earlier research is answered from its report in the library; a new
research starts only when nothing fits or the person asks for one."""

import asyncio
import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_research_starter import _start_calls
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.report_store import ReportStore
from topcoat_hub.research_recall import Candidate, best, refers_back

ASKED = (
    "ich habe vorhin eine Recherche zum Thema Blu-ray-Menüs in Plex oder Jellyfin gestartet. "
    "Kannst du mir die Ergebnisse zusammenfassen?"
)
BLU_RAY = "Plex und Jellyfin: Blu-Ray-Menüunterstützung und Workarounds"


@pytest.mark.parametrize(
    "text",
    [
        ASKED,
        "Fass meine Recherche zu Heimservern zusammen",
        "What did my research on NAS power use find?",
        "Summarize the report about Plex transcoding",
        "Was stand im Bericht über Jellyfin nochmal?",
        "I ran a research earlier on Zigbee hubs, what were the results?",
    ],
)
def test_messages_that_refer_to_an_earlier_research(text: str) -> None:
    assert refers_back(text)


@pytest.mark.parametrize(
    "text",
    [
        "Which home server uses least power?",
        "Recherchiere bitte, ob Jellyfin Blu-ray-Menüs kann",
        "Starte eine neue Recherche zu Blu-ray-Menüs in Plex, die alte ist veraltet",
        "research Plex Blu-ray menus again, my last report is old",
    ],
)
def test_fresh_questions_and_asks_for_a_new_research(text: str) -> None:
    assert not refers_back(text)


def test_the_report_on_the_topic_is_picked_the_newest_on_a_tie() -> None:
    old = datetime(2026, 12, 1, tzinfo=UTC)
    new = datetime(2026, 12, 8, tzinfo=UTC)
    reports = [
        Candidate("a", "Stromverbrauch von Heimservern", "", new),
        Candidate("b", BLU_RAY, "Können Plex oder Jellyfin Blu-ray-Menüs?", old),
        Candidate("c", "Jellyfin hardware transcoding", "", new),
    ]
    assert best(ASKED, reports) is reports[1]
    assert best(ASKED, [*reports, Candidate("d", BLU_RAY, "", new)]).id == "d"
    assert best("Fass meine Recherche zu Zigbee-Hubs zusammen", reports) is None


def _turn(conv_id: uuid.UUID, text: str) -> Any:
    return SimpleNamespace(
        conversation_id=conv_id,
        last_user_text=text,
        person_text=text,
        language="de",
        continues=None,
        checked=False,
        message_id=None,
        research_job=False,
    )


def _summaries(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    from topcoat_hub.chat_engine import answer

    seen: list[tuple[str, str]] = []

    async def summary(_app: Any, _user: Any, _conv: Any, title: str, body: str, _l: str) -> None:
        seen.append((title, body))

    monkeypatch.setattr(answer, "_research_summary", summary)
    return seen


def test_a_question_about_the_earlier_research_is_answered_from_its_report(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from topcoat_hub.chat_engine.answer import _research_or_recalled

    starts = _start_calls(monkeypatch)
    summaries = _summaries(monkeypatch)

    async def filed() -> str:
        async with client.app.state.sessionmaker() as db:
            r = await ReportStore(db, DEV_ADMIN_ID).create(
                title=BLU_RAY,
                question="Können Plex oder Jellyfin Blu-ray-Menüs abspielen?",
                language="de",
                depth="thorough",
                body="# Bericht\n\nJellyfin spielt keine Menüs ab.",
                meta={"by": "block program"},
            )
            await db.commit()
            return str(r.id)

    report_id = client.portal.call(filed)
    conv = client.post("/api/conversations", headers=AUTH, json={"application": "research"}).json()
    request = SimpleNamespace(app=client.app)
    user = SimpleNamespace(uuid=DEV_ADMIN_ID, role="admin")

    async def go(text: str) -> list[str]:
        turn = _turn(uuid.UUID(conv["id"]), text)
        out = [c async for c in _research_or_recalled(request, user, turn, "job")]  # type: ignore[arg-type]
        await asyncio.sleep(0.1)  # the summary turn runs in the background
        return out

    chunks = client.portal.call(go, ASKED)
    assert starts == []  # no new research
    text = json.loads(chunks[0].split("data: ", 1)[1])["text"]
    assert f"#/library/report%3A{report_id}" in text and BLU_RAY in text
    assert summaries == [(BLU_RAY, "# Bericht\n\nJellyfin spielt keine Menüs ab.")]
    # a fresh question still starts a research of its own
    client.portal.call(go, "Welcher Heimserver braucht am wenigsten Strom?")
    assert [c["question"] for c in starts] == ["Welcher Heimserver braucht am wenigsten Strom?"]
    assert len(summaries) == 1
