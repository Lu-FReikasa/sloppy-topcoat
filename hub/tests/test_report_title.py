"""#828: a research files its report under the topic its draft names, not under the raw question,
and the chat's done line names the report as it was filed."""

import uuid
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.report_service import draft_title, report_title
from topcoat_hub.report_store import ReportStore

QUESTION = (
    "ich habe vorhin eine Recherche zum Thema Blu-ray-Menüs in Plex und Jellyfin gestartet. "
    "Kannst du mir die Ergebnisse zusammenfassen?"
)
TOPIC = "Plex und Jellyfin: Blu-ray-Menüunterstützung und Workarounds"


def test_the_drafts_own_title_names_the_report() -> None:
    assert draft_title(f"# {TOPIC}\n\n## Vorwort\n\nText") == TOPIC
    assert draft_title(f"\n# **{TOPIC}**\nText") == TOPIC  # marks around it go
    # no title of its own: chapters first, a title in code, a word that names no topic, a question
    assert draft_title(f"## Vorwort\n\n# {TOPIC}") is None
    assert draft_title(f"```\n# {TOPIC}\n```\n\nText") is None
    assert draft_title("# Bericht\n\nText") is None
    assert draft_title("# Was können Plex und Jellyfin?\n\nText") is None
    assert draft_title("#hashtag\n\nText") is None
    assert draft_title("") is None
    # then the question's first sentence, as before
    assert report_title(f"# {TOPIC}\n\nText", QUESTION) == TOPIC
    assert report_title("Text", QUESTION).startswith("ich habe vorhin eine Recherche")


def test_a_program_files_its_report_under_the_drafts_topic(client: TestClient) -> None:
    from topcoat_hub.blocks.service import HubBlockPorts

    sm = client.app.state.sessionmaker
    ports = HubBlockPorts(None, None, sm, None, SimpleNamespace(uuid=DEV_ADMIN_ID))  # type: ignore[arg-type]

    async def go() -> tuple[str, str]:
        rid = await ports.file_report(QUESTION, f"# {TOPIC}\n\n## Ergebnis\n\nMenüs fehlen.")
        assert rid is not None
        async with sm() as db:
            report = await ReportStore(db, DEV_ADMIN_ID).get(uuid.UUID(rid))
        return report.title, report.question

    title, question = client.portal.call(go)
    assert title == TOPIC and question == QUESTION  # the question stays the report's question


def test_the_done_line_and_the_summary_name_the_filed_title(
    client: TestClient, monkeypatch
) -> None:
    from topcoat_hub.auth import CurrentUser
    from topcoat_hub.chat_engine import answer
    from topcoat_hub.chat_store import ChatStore

    sm = client.app.state.sessionmaker

    async def seed() -> tuple[uuid.UUID, int, uuid.UUID]:
        async with sm() as db:
            chats = ChatStore(db, DEV_ADMIN_ID)
            c = await chats.create_conversation("r")
            m = await chats.add_message(c.id, "assistant", "researching", status="running")
            report = await ReportStore(db, DEV_ADMIN_ID).create(
                title=TOPIC, question=QUESTION, language="de", depth="thorough", body="# x", meta={}
            )
            await db.commit()
            return c.id, m.id, report.id

    conv_id, msg_id, report_id = client.portal.call(seed)
    summaries: list[str] = []

    async def summary(_app: Any, _user: Any, _conv: Any, title: str, *_a: Any, **_k: Any) -> None:
        summaries.append(title)

    monkeypatch.setattr(answer, "WATCH_SECONDS", 0)
    monkeypatch.setattr(answer, "_research_summary", summary)
    run = SimpleNamespace(
        finished=True,
        result=SimpleNamespace(status="ok", filed=[str(report_id)], vars={"draft": "x"}),
        engine=SimpleNamespace(ports=SimpleNamespace(screen_read=False)),
    )
    monkeypatch.setattr(client.app.state.blocks, "get", lambda _u, _r: run)
    user = CurrentUser(id=str(DEV_ADMIN_ID), name="", role="admin")
    client.portal.call(
        lambda: answer._research_watch(
            client.app, user, conv_id, msg_id, uuid.uuid4(), "de", QUESTION
        )
    )

    async def line() -> str:
        async with sm() as db:
            msgs = await ChatStore(db, DEV_ADMIN_ID).messages(conv_id)
        return next(m.content for m in msgs if m.id == msg_id)

    done = client.portal.call(line)
    assert f"„{TOPIC}“" in done and "ich habe vorhin" not in done
    assert summaries == [TOPIC]


def test_a_failed_title_read_keeps_the_done_line(monkeypatch) -> None:
    """The report is filed: a database error while reading its title falls back to the question
    instead of turning the done line into "something broke" (review of #870)."""
    import asyncio

    from topcoat_hub.auth import CurrentUser
    from topcoat_hub.chat_engine import answer

    def broken() -> Any:
        raise OSError("database gone")

    monkeypatch.setattr(answer, "services_of", lambda _app: SimpleNamespace(sessionmaker=broken))
    user = CurrentUser(id=str(DEV_ADMIN_ID), name="", role="admin")
    assert asyncio.run(answer._filed_title(None, user, str(uuid.uuid4()))) is None
    assert asyncio.run(answer._filed_title(None, user, "not-an-id")) is None
