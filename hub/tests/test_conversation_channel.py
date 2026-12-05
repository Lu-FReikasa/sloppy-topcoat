"""A voice conversation is its own kind (D127 "One conversation", V5): the Voice page lists only
these, a new section keeps the channel, and every other conversation is a text one."""

import asyncio
import uuid

from fastapi.testclient import TestClient

from tests.conftest import AUTH


def create(client: TestClient, **body: object) -> dict:
    r = client.post("/api/conversations", headers=AUTH, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_a_voice_conversation_is_listed_apart_and_keeps_its_channel(client: TestClient) -> None:
    text = create(client, title="typed")
    voice = create(client, title="spoken", channel="voice")
    assert text["channel"] == "text" and voice["channel"] == "voice"
    assert (
        client.get(f"/api/conversations/{voice['id']}", headers=AUTH).json()["channel"] == "voice"
    )

    def listed(query: str) -> list[str]:
        r = client.get(f"/api/conversations{query}", headers=AUTH)
        assert r.status_code == 200, r.text
        return [c["title"] for c in r.json()]

    assert sorted(listed("")) == ["spoken", "typed"]
    assert listed("?channel=voice") == ["spoken"]
    assert listed("?channel=text") == ["typed"]
    assert listed("?channel=voice&q=typ") == []
    assert client.get("/api/conversations?channel=video", headers=AUTH).status_code == 422
    r = client.post("/api/conversations", headers=AUTH, json={"channel": "video"})
    assert r.status_code == 422


def test_a_new_section_of_a_voice_conversation_is_a_voice_one(client: TestClient) -> None:
    from topcoat_hub.chat_store import ChatStore
    from topcoat_hub.models import Conversation

    voice = create(client, channel="voice")
    app = client.app

    async def go() -> str:
        async with app.state.sessionmaker() as db:  # type: ignore[attr-defined]
            prev = await db.get(Conversation, uuid.UUID(voice["id"]))
            assert prev is not None
            nxt = await ChatStore(db, prev.user_id).continue_conversation(prev)
            await db.commit()
            return nxt.channel

    assert asyncio.run(go()) == "voice"
