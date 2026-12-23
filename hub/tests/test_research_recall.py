"""#818: a question about an earlier research is answered from its report in the library; a new
research starts only when nothing fits or the person asks for one."""

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_research_starter import _start_calls
from tests.users import make_user
from topcoat_hub import screen_reads, waiting_cards
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.chat_store import ChatStore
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
        "Give me an update on my research about Plex",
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
        # the verb "research", "researchers", "berichten" and asks to write a report are new asks
        # with a word that points back (review of PR #827)
        "Research what changed in the last Jellyfin release",
        "Before I buy a NAS, research the best drives for Plex",
        "Can you research which NAS drives did best in reliability tests?",
        "What did researchers find about Blu-ray menus?",
        "I already have Plex; research whether Jellyfin supports Blu-ray menus",
        "Was berichten Nutzer schon über die neue Plex-Version?",
        "Schreib mir den Bericht über Blu-ray-Menüs in Jellyfin",
        "Erstelle einen Bericht über Jellyfin, ich habe schon Plex",
        "Update my research on Blu-ray menus in Plex",
    ],
)
def test_fresh_questions_and_asks_for_a_new_research(text: str) -> None:
    assert not refers_back(text)


def test_refers_back_stays_fast_on_long_messages() -> None:
    started = time.monotonic()
    for text in ("research " * 20000, "the research on x. " * 5000, "vorhin " * 30000):
        refers_back(text)
    assert time.monotonic() - started < 3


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


def _turn(conv_id: uuid.UUID, text: str, message_id: int | None = None) -> Any:
    return SimpleNamespace(
        conversation_id=conv_id,
        last_user_text=text,
        person_text=text,
        language="de",
        continues=None,
        checked=False,
        written="",
        saved=False,
        cause_sources=None,
        cards=waiting_cards.NONE,
        sources={},
        message_id=message_id,
        research_job=False,
    )


def _summaries(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    from topcoat_hub.chat_engine import answer

    seen: list[tuple[str, str]] = []

    async def summary(
        _app: Any, _user: Any, _conv: Any, title: str, body: str, _l: str, **_: Any
    ) -> None:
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


def test_a_report_of_another_user_is_never_recalled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, clean_db: str
) -> None:
    """Review of PR #827: the lookup reads only the asking person's reports."""
    from topcoat_hub.chat_engine.answer import _research_or_recalled

    starts = _start_calls(monkeypatch)
    summaries = _summaries(monkeypatch)
    other, _ = make_user(clean_db, "user-b")

    async def filed() -> None:
        async with client.app.state.sessionmaker() as db:
            await ReportStore(db, other).create(
                title=BLU_RAY,
                question="Können Plex oder Jellyfin Blu-ray-Menüs abspielen?",
                language="de",
                depth="thorough",
                body="# Bericht von B",
                meta={},
            )
            await db.commit()

    client.portal.call(filed)
    conv = client.post("/api/conversations", headers=AUTH, json={"application": "research"}).json()
    request = SimpleNamespace(app=client.app)
    user = SimpleNamespace(uuid=DEV_ADMIN_ID, role="admin")

    async def go() -> list[str]:
        turn = _turn(uuid.UUID(conv["id"]), ASKED)
        return [c async for c in _research_or_recalled(request, user, turn, "job")]  # type: ignore[arg-type]

    client.portal.call(go)
    assert summaries == []
    assert [c["question"] for c in starts] == [ASKED]


@pytest.mark.parametrize("marked", [True, False])
def test_an_answer_from_an_earlier_report_has_the_mark_of_the_report(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, marked: bool
) -> None:
    """D131: the conversation has it by the time the summary starts, and keeps it."""
    from topcoat_hub.chat_engine import answer

    starts = _start_calls(monkeypatch)
    sm = client.app.state.sessionmaker
    at_summary: list[bool] = []
    told = asyncio.Event()

    async def has_mark(conv: uuid.UUID) -> bool:
        async with sm() as db:
            return await screen_reads.conversation_marked(db, DEV_ADMIN_ID, conv)

    async def summary(_app: Any, _user: Any, conv: uuid.UUID, *_: Any, **__: Any) -> None:
        at_summary.append(await has_mark(conv))
        told.set()

    monkeypatch.setattr(answer, "_research_summary", summary)

    async def go() -> tuple[bool, bool]:
        async with sm() as db:
            scope = {screen_reads.SCOPE_KEY: True} if marked else {}
            task = await AgentStore(db, DEV_ADMIN_ID).create_task(
                "p", None, "gui", origin="block", scope=scope
            )
            await ReportStore(db, DEV_ADMIN_ID).create(
                title=BLU_RAY,
                question="Können Plex oder Jellyfin Blu-ray-Menüs abspielen?",
                language="de",
                depth="thorough",
                body="# Bericht",
                meta={},
                task_id=task.id,
            )
            chats = ChatStore(db, DEV_ADMIN_ID)
            conv = (await chats.create_conversation("c", application="research")).id
            placeholder = await chats.add_message(conv, "assistant", "", status="running")
            await db.commit()
            message_id = placeholder.id
        before = await has_mark(conv)
        request: Any = SimpleNamespace(app=client.app)
        user: Any = SimpleNamespace(uuid=DEV_ADMIN_ID, role="admin")
        turn = _turn(conv, ASKED, message_id)
        async for _ in answer._research_or_recalled(request, user, turn, "job"):
            pass
        await asyncio.wait_for(told.wait(), 10)  # the summary runs in the background
        return before, await has_mark(conv)

    assert client.portal.call(go) == (False, marked)
    assert at_summary == [marked]
    assert starts == []
