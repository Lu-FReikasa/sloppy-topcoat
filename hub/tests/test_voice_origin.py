"""What the live voice heard is not what the person wrote (D127, security review 2026-12-05):
its lines carry ``origin: voice`` and no URL in them is fetched without a search hit."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import web_access
from topcoat_hub.auth import CurrentUser
from topcoat_hub.chat_engine import answer
from topcoat_hub.chat_engine import turn as turn_prep
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.voice_dialogue import keep_message

ADMIN = CurrentUser(id=str(DEV_ADMIN_ID), name="admin", role="admin")
TYPED = "https://example.org/typed"
HEARD = "https://example.org/heard-in-the-room"
ASKED = "https://example.org/asked-aloud"


def test_lines_of_the_voice_are_marked_and_vouch_for_no_url(client: TestClient) -> None:
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    cid = uuid.UUID(conv["id"])

    async def go() -> Any:
        async with client.app.state.sessionmaker() as db:
            await ChatStore(db, DEV_ADMIN_ID).add_message(cid, "user", f"Notes at {TYPED}")
            await db.commit()
        # the transcript of the dialogue: what Haru answered was heard, and so was the person
        await keep_message(client.app.state.sessionmaker, DEV_ADMIN_ID, cid, "user", f"see {HEARD}")
        await keep_message(client.app.state.sessionmaker, DEV_ADMIN_ID, cid, "assistant", "Gern.")
        request: Any = SimpleNamespace(app=client.app)
        # an utterance the agent answers: stored as the person's message, heard too
        return await turn_prep.prepare(request, ADMIN, cid, f"Topcoat, read {ASKED}", spoken=True)

    turn = client.portal.call(go)
    # the model reads all of it, but only the typed line vouches for a URL
    assert any(HEARD in c for _, c in turn.history) and any(ASKED in c for _, c in turn.history)
    assert web_access.urls_in(turn.person_text) == {TYPED}
    assert turn.spoken
    shown = client.get(f"/api/conversations/{cid}", headers=AUTH).json()["messages"]
    assert [m["origin"] for m in shown] == [None, "voice", "voice", "voice"]

    async def typed_next() -> Any:
        request: Any = SimpleNamespace(app=client.app)
        return await turn_prep.prepare(request, ADMIN, cid, "and now the other one")

    later = client.portal.call(typed_next)
    assert not later.spoken and web_access.urls_in(later.person_text) == {TYPED}


def test_a_client_cannot_mark_its_message_as_heard(client: TestClient) -> None:
    """``origin`` is the hub's: the browser's message body has no such field."""
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        headers=AUTH,
        json={"content": "hello there", "origin": "voice"},
    )
    assert r.status_code == 422


def test_a_research_offer_made_of_a_spoken_question_vouches_for_no_url(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = client.post("/api/conversations", headers=AUTH, json={"application": "research"}).json()
    cid = uuid.UUID(conv["id"])
    question = f"Was steht auf {ASKED}?"

    async def offer() -> int:
        async with client.app.state.sessionmaker() as db:
            msg = await ChatStore(db, DEV_ADMIN_ID).add_message(
                cid,
                "assistant",
                "Soll ich dazu eine Recherche starten?",
                report={"research_offer": {"question": question, "spoken": True}},
            )
            await db.commit()
            return int(msg.id)

    offer_id = client.portal.call(offer)
    blocks = client.app.state.blocks
    seen: list[str | None] = []
    real = blocks.start_function

    async def start_function(*args: Any, person_text: str | None = None, **kw: Any) -> Any:
        seen.append(person_text)
        return await real(*args, person_text=person_text, **kw)

    monkeypatch.setattr(blocks, "start_function", start_function)
    r = client.post(
        f"/api/conversations/{cid}/research", headers=AUTH, json={"offer_message_id": offer_id}
    )
    assert r.status_code == 202, r.text
    assert seen == [""]
    shown = client.get(f"/api/conversations/{cid}", headers=AUTH).json()["messages"]
    kept = next(m for m in shown if m["id"] == offer_id)["report"]["research_offer"]
    assert kept["spoken"] is True and kept["started"]


def test_an_offer_made_of_a_spoken_turn_says_spoken_and_a_typed_one_does_not(
    client: TestClient,
) -> None:
    """The flag the start of the offer reads is written where the offer is made."""
    conv = client.post("/api/conversations", headers=AUTH, json={"application": "research"}).json()
    cid = uuid.UUID(conv["id"])

    async def offer_of(content: str, spoken: bool) -> dict[str, Any]:
        request: Any = SimpleNamespace(app=client.app)
        turn = await turn_prep.prepare(request, ADMIN, cid, content, spoken=spoken)
        async for _ in answer._research_offer_events(request, ADMIN, turn):
            pass
        async with client.app.state.sessionmaker() as db:
            last = (await ChatStore(db, DEV_ADMIN_ID).messages(cid))[-1]
        assert last.report is not None
        return dict(last.report["research_offer"])

    heard = client.portal.call(offer_of, f"Was steht auf {ASKED}?", True)
    assert heard == {"question": f"Was steht auf {ASKED}?", "spoken": True}
    typed = client.portal.call(offer_of, f"Was steht auf {TYPED}?", False)
    assert typed == {"question": f"Was steht auf {TYPED}?"}
