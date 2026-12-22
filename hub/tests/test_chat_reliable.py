"""Two faults of the chat replayed through its real route (live 2026-12-22): it made up a cause,
and it said "created" while the change waited on a card. The models say here what they said then."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from tests.conftest import AUTH
from tests.test_agent import finish, tool, use
from tests.test_chat import new_conv
from tests.test_chat_tools import ask_with, world  # noqa: F401
from tests.test_project_queue import QueueFake
from tests.test_secretary import _conversation, _messages, _service
from topcoat_hub import secretary, sheet_proposals, waiting_cards
from topcoat_hub.models import DEV_ADMIN_ID, AgentProposal, AgentTask, Message, User

PREPARED = "Prepared, not done yet: the change waits for your click on the card."


def card(task_id: uuid.UUID, user_id: uuid.UUID = DEV_ADMIN_ID, **kw: Any) -> AgentProposal:
    given: dict[str, Any] = {
        "node_name": sheet_proposals.NODE,
        "kind": sheet_proposals.SHEET_EDIT,
        "capability": sheet_proposals.CAPABILITY,
        "status": "pending",
        "expires_at": datetime.now(UTC) + timedelta(hours=1),
        **sheet_proposals.texts("Song", "en"),
    }
    return AgentProposal(
        id=uuid.uuid4(), task_id=task_id, user_id=user_id, input={}, evidence=[], reason="r",
        content_hash="0" * 64, **{**given, **kw},
    )  # fmt: skip


def answered(client: TestClient, conv: str, text: str, tools: str = "off") -> str:
    status, _, r = ask_with(client, conv, text, tools)
    assert status == 200, r.text
    stored = client.get(f"/api/conversations/{conv}", headers=AUTH).json()["messages"]
    return [m for m in stored if m["role"] == "assistant"][-1]["content"]


def english(client: TestClient) -> None:
    async def go() -> None:
        async with client.app.state.sessionmaker() as db:
            await db.execute(update(User).where(User.id == DEV_ADMIN_ID).values(language="en"))
            await db.commit()

    client.portal.call(go)


def with_card(client: TestClient, conv: str, **kw: Any) -> uuid.UUID:
    """An earlier answer of the conversation, whose check left a card."""

    async def go() -> uuid.UUID:
        async with client.app.state.sessionmaker() as db:
            task = AgentTask(id=uuid.uuid4(), user_id=DEV_ADMIN_ID, prompt="p", title="t",
                             status="done", via="gui", origin="chat")  # fmt: skip
            db.add(task)
            await db.flush()
            db.add(
                Message(conversation_id=uuid.UUID(conv), user_id=DEV_ADMIN_ID, role="assistant",
                        content="The card is below.", agent_task_id=task.id)
            )  # fmt: skip
            row = card(task.id, **kw)
            db.add(row)
            await db.commit()
            return row.id

    return client.portal.call(go)


def set_card(client: TestClient, card_id: uuid.UUID, **values: Any) -> None:
    async def go() -> None:
        async with client.app.state.sessionmaker() as db:
            await db.execute(
                update(AgentProposal).where(AgentProposal.id == card_id).values(**values)
            )
            await db.commit()

    client.portal.call(go)


# --- "created" while only a card waits -----------------------------------------------------------


def test_a_follow_up_does_not_say_created_until_the_click(
    client: TestClient,
    world: Any,  # noqa: F811
) -> None:
    model = world[2]
    english(client)
    asked: list[str] = []

    def says(req: dict[str, Any]) -> str:
        asked.append(str(req["messages"]))
        return "Yes, I created the song. It is in G."

    model.stream_text_fn = says
    conv = new_conv(client)
    waiting = with_card(client, conv)
    question = "Is the song in my sheets now?"
    assert answered(client, conv, question) == f"{PREPARED} It is in G."
    assert "WAITING for the person's click" in asked[-1]
    # the person clicked: now it is true, and nothing is added
    set_card(client, waiting, status="executed")
    assert answered(client, conv, question) == "Yes, I created the song. It is in G."
    assert "WAITING for the person's click" not in asked[-1]


@pytest.mark.parametrize(
    "gone", [{"status": "refused"}, {"expires_at": datetime(2026, 1, 1, tzinfo=UTC)}]
)
def test_a_card_nobody_can_click_any_more_does_not_wait(
    client: TestClient,
    world: Any,  # noqa: F811
    gone: dict[str, Any],
) -> None:
    conv = new_conv(client)
    with_card(client, conv, **gone)
    assert read_cards(client, conv) == waiting_cards.NONE


def read_cards(
    client: TestClient, conv: str, user: uuid.UUID = DEV_ADMIN_ID, before: int | None = None
) -> waiting_cards.Cards:
    async def go() -> waiting_cards.Cards:
        async with client.app.state.sessionmaker() as db:
            return await waiting_cards.of_conversation(db, user, uuid.UUID(conv), before)

    return client.portal.call(go)


def test_the_cards_are_the_persons_own_and_of_this_conversation(client: TestClient) -> None:
    conv, other = new_conv(client), new_conv(client)
    with_card(client, conv)
    assert read_cards(client, conv).waiting == (sheet_proposals.CAPABILITY,)
    assert read_cards(client, other) == waiting_cards.NONE
    assert read_cards(client, conv, uuid.uuid4()) == waiting_cards.NONE

    async def first() -> int:
        async with client.app.state.sessionmaker() as db:
            return (
                await db.scalar(
                    select(Message.id).where(Message.conversation_id == uuid.UUID(conv))
                )
            ) or 0

    # the answer is written again: its own card goes with it
    assert read_cards(client, conv, before=client.portal.call(first)) == waiting_cards.NONE


def test_a_card_for_a_machine_leaves_the_words_and_says_what_waits(
    client: TestClient,
    world: Any,  # noqa: F811
) -> None:
    """ "web was restarted" may tell of what the logs show; the card is about something to come."""
    english(client)
    world[2].stream_text_fn = lambda req: "web was restarted at 7."
    conv = new_conv(client)
    with_card(client, conv, node_name="vm-docker", kind="capability", capability="docker.restart")
    said = answered(client, conv, "What happened to web?")
    assert said.startswith("web was restarted at 7.")
    assert "One change still waits for your click" in said


async def test_the_report_of_an_order_says_prepared_while_its_card_waits(
    client: TestClient,
) -> None:
    sm = client.app.state.sessionmaker
    async with sm() as db:
        await db.execute(update(User).where(User.id == DEV_ADMIN_ID).values(language="en"))
        await db.commit()
    service = _service(client, QueueFake(sm))
    conv = await _conversation(client)
    decision = secretary.Route("hand_on", "sheets", "Add the song", (), True)
    handed = await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, decision)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    async with sm() as db:
        task = await db.get(AgentTask, request.task_id)
        task.status = "done"
        task.diagnosis = {"summary": "I created the song.", "findings": [], "notes": []}
        row = card(task.id)
        db.add(row)
        await db.commit()
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "done")
    [report] = await _messages(client, conv)
    assert "has prepared something for" in report.content and PREPARED in report.content
    assert "is done with" not in report.content and "I created" not in report.content

    async def told() -> list[str]:
        [shown] = await secretary.cards(sm, DEV_ADMIN_ID, conv, "en")
        return [
            str(shown),
            await secretary.status_lines(sm, DEV_ADMIN_ID, conv, "en"),
            await secretary.results_block(sm, DEV_ADMIN_ID, conv),
        ]

    for text in await told():
        assert "I created the song" not in text and "click" in text
    async with sm() as db:
        await db.execute(
            update(AgentProposal).where(AgentProposal.id == row.id).values(status="executed")
        )
        await db.commit()
    for text in await told():
        assert "I created the song" in text


# --- made-up causes ------------------------------------------------------------------------------

MADE_UP = "The PC was loud because the audio interface was active."


def test_a_cause_no_result_shows_is_marked_and_no_finding(client: TestClient, world: Any) -> None:  # noqa: F811
    _, machine, model = world
    english(client)
    machine.capability_answers["system.info"] = {
        "hostname": "vm", "uptime_seconds": 1000, "audio": "Focusrite USB Audio, status ok",
    }  # fmt: skip
    use(
        client,
        tool("vm-docker", "system.info"),
        finish(MADE_UP, [{"claim": MADE_UP, "tag": "live", "evidence": ["E1"]}]),
    )
    model.stream_text_fn = lambda req: f"{MADE_UP} The interface is present."
    conv = new_conv(client)
    said = answered(client, conv, "Why was vm-docker so loud last night?", "on")
    assert said.startswith(f"*A guess, not checked:* {MADE_UP} The interface is present.")

    async def findings() -> list[dict[str, Any]]:
        async with client.app.state.sessionmaker() as db:
            task = await db.scalar(select(AgentTask).order_by(AgentTask.created_at.desc()).limit(1))
            return task.diagnosis["findings"]

    assert [f["tag"] for f in client.portal.call(findings)] == ["assumption"]


def test_a_cause_the_log_shows_stays_a_fact(client: TestClient, world: Any) -> None:  # noqa: F811
    english(client)
    cause = "web stopped because it ran out of memory."
    use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=50),
        finish(cause, [{"claim": cause, "tag": "live", "evidence": ["E1"]}]),
    )
    world[2].stream_text_fn = lambda req: cause
    said = answered(client, new_conv(client), "Why did web stop on vm-docker?", "on")
    assert said.startswith(cause) and "A guess" not in said


def test_a_why_without_a_look_is_marked_too(client: TestClient, world: Any) -> None:  # noqa: F811
    english(client)
    world[2].stream_text_fn = lambda req: MADE_UP
    conv = new_conv(client)
    said = answered(client, conv, "Why was my PC so loud last night?")
    assert said.startswith("*A guess, not checked:* ")
    world[2].stream_text_fn = lambda req: "The cause was the audio interface."
    said = answered(client, conv, "And what was the cause then?")
    assert said.startswith("*A guess, not checked:* ")
