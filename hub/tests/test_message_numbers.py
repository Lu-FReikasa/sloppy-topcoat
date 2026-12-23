"""A chat message has a number of its day, and Akten refer to messages without owning them.

The number is the person's own count over all their chats and begins again each day (in their time
zone). A message may be noted in several Akten; what stands is the last line of each Verlauf."""

import asyncio
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL, alembic_config
from tests.users import make_user
from topcoat_hub import clock
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.models import DEV_ADMIN_ID, Project, User
from topcoat_hub.project_store import ProjectStore


@pytest.fixture(autouse=True)
def _clock_back() -> Any:
    yield
    clock.set_clock(None)


async def _chat(client: TestClient, user_id: uuid.UUID, *said: tuple[str, dict[str, Any]]) -> list:
    async with client.app.state.sessionmaker() as db:
        store = ChatStore(db, user_id)
        conv = await store.create_conversation()
        out = [conv.id]
        for role, meta in said:
            m = await store.add_message(conv.id, role, "x", **meta)
            out.append((m.id, m.day, m.day_number))
        await db.commit()
        return out


async def test_the_numbers_go_on_over_all_chats_and_begin_again_the_next_day(
    client: TestClient,
) -> None:
    user, _ = make_user(TEST_DB_URL, "Numbered")
    other, _ = make_user(TEST_DB_URL, "Other")
    async with client.app.state.sessionmaker() as db:
        (await db.get(User, user)).timezone = "Europe/Berlin"
        await db.commit()
    clock.set_clock(lambda: datetime(2026, 7, 1, 20, 0, tzinfo=UTC))
    _, a, report, b = await _chat(
        client, user, ("user", {}), ("assistant", {"kind": "report"}), ("assistant", {})
    )
    assert (a[1:], report[1:], b[1:]) == (
        (date(2026, 7, 1), 1),
        (None, None),
        (date(2026, 7, 1), 2),
    )
    _, c = await _chat(client, user, ("user", {}))
    assert c[2] == 3
    _, theirs = await _chat(client, other, ("user", {}))
    assert theirs[2] == 1
    # 22:30 UTC is the next day already where the person is
    clock.set_clock(lambda: datetime(2026, 7, 1, 22, 30, tzinfo=UTC))
    _, d = await _chat(client, user, ("user", {}))
    assert d[1:] == (date(2026, 7, 2), 1)


async def test_messages_written_at_the_same_time_get_their_own_numbers(client: TestClient) -> None:
    user, _ = make_user(TEST_DB_URL, "At once")
    chats = await asyncio.gather(*(_chat(client, user, ("user", {})) for _ in range(6)))
    assert sorted(m[2] for _, m in chats) == [1, 2, 3, 4, 5, 6]


async def test_several_akten_refer_to_one_message(client: TestClient) -> None:
    store = ProjectStore(client.app.state.sessionmaker)
    area = await store.create_project(DEV_ADMIN_ID, title="Homelab N")
    one = await store.create_project(DEV_ADMIN_ID, title="Backup N", parent_id=area.id)
    two = await store.create_project(DEV_ADMIN_ID, title="Media N", parent_id=area.id)
    conv, asked, _answer = await _chat(client, DEV_ADMIN_ID, ("user", {}), ("assistant", {}))

    def noted() -> list[tuple[int, str]]:
        r = client.get(f"/api/conversations/{conv}/akten", headers=AUTH)
        assert r.status_code == 200, r.text
        assert r.json()["filings"] == []  # the turn itself is filed nowhere by this
        return sorted((n["message_id"], n["title"]) for n in r.json()["noted"])

    def at(project: Any, message: int = asked[0]) -> str:
        return f"/api/conversations/{conv}/messages/{message}/noted/{project.id}"

    # the person's own words can be the evidence, not only an answer; a second click adds no line
    for project in (one, two, two):
        assert client.put(at(project), headers=AUTH).status_code == 204
    assert noted() == [(asked[0], "Backup N"), (asked[0], "Media N")]
    lines = await store.timeline(DEV_ADMIN_ID, two.id, limit=50)
    assert [x.kind for x in lines].count("message.noted") == 1

    assert client.delete(at(one), headers=AUTH).status_code == 204
    assert noted() == [(asked[0], "Media N")]
    assert client.put(at(one), headers=AUTH).status_code == 204
    assert len(noted()) == 2

    # an Akte that is finished takes no new message, but lets go of one
    async with client.app.state.sessionmaker() as db:
        (await db.get(Project, one.id)).status = "done"
        await db.commit()
    assert client.put(at(one, _answer[0]), headers=AUTH).status_code == 404
    assert client.delete(at(one), headers=AUTH).status_code == 204
    assert noted() == [(asked[0], "Media N")]
    async with client.app.state.sessionmaker() as db:
        (await db.get(Project, one.id)).status = "active"
        await db.commit()

    # another person's Akte or message is not there
    stranger, _ = make_user(TEST_DB_URL, "Stranger")
    theirs = await store.create_project(stranger, title="Theirs N")
    assert client.put(at(theirs), headers=AUTH).status_code == 404
    _, foreign = await _chat(client, stranger, ("user", {}))
    assert client.put(at(one, foreign[0]), headers=AUTH).status_code == 404


def test_md01_numbers_the_messages_that_are_there(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    user, _ = make_user(TEST_DB_URL, "Before md01")
    conv = uuid.uuid4()
    command.downgrade(cfg, "hb01_handbook_pictures")
    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE users SET timezone='Europe/Berlin' WHERE id=:u"), {"u": user})
            conn.execute(
                text("INSERT INTO conversations (id, user_id, title) VALUES (:c, :u, '')"),
                {"c": conv, "u": user},
            )
            for kind, at in (
                ("say", "2026-07-01T10:00Z"),
                ("report", "2026-07-01T10:01Z"),
                ("say", "2026-07-01T10:02Z"),
                ("say", "2026-07-01T22:30Z"),
            ):
                conn.execute(
                    text(
                        "INSERT INTO messages (conversation_id, user_id, role, content, status,"
                        " context_trimmed, kind, created_at)"
                        " VALUES (:c, :u, 'user', '', 'complete', 0, :k, :at)"
                    ),
                    {"c": conv, "u": user, "k": kind, "at": datetime.fromisoformat(at)},
                )
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT day, day_number FROM messages WHERE conversation_id=:c ORDER BY id"),
                {"c": conv},
            ).all()
        assert [tuple(r) for r in rows] == [
            (date(2026, 7, 1), 1),
            (None, None),
            (date(2026, 7, 1), 2),
            (date(2026, 7, 2), 1),
        ]
    finally:
        command.upgrade(cfg, "head")
        engine.dispose()
