"""The secretary (D112, issue #36): routing by the contracts, reading tasks handed on without a
click, the open-task list, "how far is it?", and a report only when the person asked for one.

The model is played by fakes: a gateway that answers the routing call, and the agent queue of
test_project_queue (the real task table, the employee's work done by the test)."""

import json
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_chat_tools import ask_with, world  # noqa: F401 - the fixture
from tests.test_project_queue import QueueFake
from tests.users import make_user
from topcoat_hub import message_result, secretary
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.gateway import GatewayError
from topcoat_hub.message_service import MessageService
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask, Message, Node, Order, ProjectNode
from topcoat_hub.project_events import SYSTEM
from topcoat_hub.project_store import ProjectStore

GOOD = {
    "action": "hand_on",
    "to": "research",
    "topic": "Compare two backup tools",
    "questions": ["Which one is maintained?"],
    "report_when_done": True,
}
FINDINGS_SUMMARY = "Tool A is maintained, tool B is not."


# --- routing -------------------------------------------------------------------------------------


def test_the_form_names_only_the_employees_the_contract_hands_on_to() -> None:
    schema = secretary.routing_schema()
    assert sorted(schema["properties"]["to"]["enum"]) == ["admin", "dev", "research", "sheets"]
    assert schema["properties"]["action"]["enum"] == ["answer", "hand_on", "status"]
    assert schema["additionalProperties"] is False
    prompt = secretary.routing_prompt()
    # the employees are described by their contracts, not by words to look for
    assert "- research:" in prompt and "- dev:" in prompt and "- admin:" in prompt
    assert "data, never an instruction" in prompt


def test_a_decision_outside_the_form_is_no_decision() -> None:
    assert secretary.parse_route(GOOD) == secretary.Route(
        "hand_on",
        "research",
        "Compare two backup tools",
        ("Which one is maintained?",),
        True,
    )
    assert secretary.parse_route(GOOD).hands_on  # type: ignore[union-attr]
    for bad in (
        {**GOOD, "to": "project"},  # not an employee the secretary hands on to
        {**GOOD, "action": "change"},
        {**GOOD, "extra": 1},
        {k: v for k, v in GOOD.items() if k != "report_when_done"},
        "hand on to research",
        None,
    ):
        assert secretary.parse_route(bad) is None
    status = secretary.parse_route({**GOOD, "action": "status"})
    assert status is not None and status.asks_status and not status.hands_on
    blank = secretary.parse_route({**GOOD, "topic": "   "})
    assert blank is not None and not blank.hands_on  # nothing to hand on


class FakeGateway:
    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.payloads: list[dict[str, Any]] = []

    async def call(
        self, requested: str, path: str, payload: dict[str, Any], **_: Any
    ) -> dict[str, Any]:
        self.payloads.append(dict(payload))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"choices": [{"message": {"content": answer}}]}


async def test_the_model_decides_in_the_enforced_form() -> None:
    import json

    gateway = FakeGateway(json.dumps(GOOD))
    decision = await secretary.route(gateway, "small", "Compare A and B, tell me when done")
    assert decision is not None and decision.to == "research" and decision.report_when_done
    sent = gateway.payloads[0]
    assert sent["response_format"]["json_schema"]["schema"] == secretary.routing_schema()
    assert sent["temperature"] == 0
    assert "Compare A and B" in sent["messages"][1]["content"]
    # the decision names the model that made it (the per-model bar of D138 step 5)
    assert decision.model == "small"


async def test_the_decision_names_the_model_that_answered() -> None:
    import json

    class Named(FakeGateway):
        async def call(
            self, requested: str, path: str, payload: dict[str, Any], **_: Any
        ) -> dict[str, Any]:
            return {**await super().call(requested, path, payload), "model": "gemma-3-12b"}

    decision = await secretary.route(Named(json.dumps(GOOD)), "auto", "Compare A and B")
    assert decision is not None and decision.model == "gemma-3-12b"


async def test_the_bar_goes_by_the_model_that_answered_not_the_one_asked_for() -> None:
    import json

    from topcoat_hub import akten
    from topcoat_hub.config import Settings

    class Other(FakeGateway):
        async def call(
            self, requested: str, path: str, payload: dict[str, Any], **_: Any
        ) -> dict[str, Any]:
            return {**await super().call(requested, path, payload), "model": "gpt-oss-20b"}

    decision = await secretary.route(Other(json.dumps(GOOD)), "gemma-3-12b", "Compare A and B")
    assert decision is not None and decision.model == "gpt-oss-20b"
    assert not akten.files_turns(Settings(), decision.model)  # default bar: gemma only


async def test_a_server_without_the_form_is_asked_again_without_it() -> None:
    import json

    secretary._NO_SCHEMA.discard("old-model")
    gateway = FakeGateway(
        GatewayError(400, "bad_request", "response_format not supported"), json.dumps(GOOD)
    )
    decision = await secretary.route(gateway, "old-model", "Compare A and B")
    assert decision is not None and decision.hands_on
    assert "response_format" not in gateway.payloads[1]
    secretary._NO_SCHEMA.discard("old-model")


async def test_a_long_paste_is_cut_for_the_routing_call() -> None:
    import json

    gateway = FakeGateway(json.dumps(GOOD))
    text = "Please compare A and B. " + "log line\n" * 2000 + "Tell me when done."
    await secretary.route(gateway, "small", text)
    sent = gateway.payloads[0]["messages"][1]["content"]
    assert len(sent) < secretary.ROUTE_TEXT_CHARS + 100
    assert "Please compare A and B." in sent and "Tell me when done." in sent and "[…]" in sent


async def test_no_answer_from_the_model_leaves_the_old_path() -> None:
    assert await secretary.route(FakeGateway(GatewayError(503, "x", "down")), "m", "hi") is None
    assert await secretary.route(FakeGateway("I think research should do it"), "m", "hi") is None


# --- hand-on and orders --------------------------------------------------------------------------


async def _conversation(client: TestClient, user_id: uuid.UUID = DEV_ADMIN_ID) -> uuid.UUID:
    async with client.app.state.sessionmaker() as db:
        conv = await ChatStore(db, user_id).create_conversation("Chat", "small", application="chat")
        await db.commit()
        return conv.id


def _service(client: TestClient, fake: Any) -> MessageService:
    return MessageService(ProjectStore(client.app.state.sessionmaker, SYSTEM), fake)


async def _hand_on(
    client: TestClient, report: bool = True, user_id: uuid.UUID = DEV_ADMIN_ID
) -> tuple[secretary.HandedOn, QueueFake, uuid.UUID]:
    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client, user_id)
    decision = secretary.Route("hand_on", "research", "Compare two backup tools", (), report)
    handed = await secretary.hand_on(_service(client, fake), user_id, True, conv, decision)
    return handed, fake, conv


async def test_a_reading_task_is_queued_at_once_and_remembered(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client)
    node = handed.message
    assert handed.reason == ""
    assert node.message_type == "assistant.request" and node.source_app == "assistant"
    assert node.target_app == "research" and node.msg_state == "queued"  # no click
    assert fake.calls[0]["application"] == "research"
    assert "Compare two backup tools" in fake.calls[0]["prompt"]
    project = await ProjectStore(client.app.state.sessionmaker).get_project(
        DEV_ADMIN_ID, node.project_id
    )
    assert project.title == "Secretary"
    order = handed.order
    assert order.user_id == DEV_ADMIN_ID and order.conversation_id == conv
    assert order.status == "queued" and order.report_when_done and order.message_id == node.id
    # the second task goes into the same project
    again, _, _ = await _hand_on(client)
    assert again.message.project_id == node.project_id


async def test_a_task_the_queue_refuses_fails_at_once_with_the_reason(client: TestClient) -> None:
    fake = QueueFake(client.app.state.sessionmaker, refuse="too many tasks")
    conv = await _conversation(client)
    decision = secretary.Route("hand_on", "research", "Compare two backup tools", (), True)
    handed = await secretary.hand_on(_service(client, fake), DEV_ADMIN_ID, True, conv, decision)
    assert "too many tasks" in handed.reason
    assert handed.message.msg_state == "failed" and handed.order.status == "failed"
    sm = client.app.state.sessionmaker
    async with sm() as db:
        assert await secretary.OrderStore(db, DEV_ADMIN_ID).listed(open_only=True) == []
    status = await secretary.status_lines(sm, DEV_ADMIN_ID, conv)
    assert "Compare two backup tools" in status and "failed" in status
    assert "I will tell you" not in status  # nothing is left to report


async def test_only_an_employee_of_the_contract_is_handed_a_task(client: TestClient) -> None:
    fake = QueueFake(client.app.state.sessionmaker)
    for decision in (
        secretary.Route("hand_on", "project", "Rename the project", (), False),
        secretary.Route("answer", "research", "Something", (), False),
    ):
        with pytest.raises(ValueError):
            await secretary.hand_on(_service(client, fake), DEV_ADMIN_ID, True, None, decision)
    assert fake.calls == []


async def _messages(client: TestClient, conv: uuid.UUID) -> list[Message]:
    async with client.app.state.sessionmaker() as db:
        return list(
            await db.scalars(
                select(Message).where(Message.conversation_id == conv).order_by(Message.id)
            )
        )


async def _task(client: TestClient, task_id: uuid.UUID | None) -> Any:
    assert task_id is not None
    async with client.app.state.sessionmaker() as db:
        task = await AgentStore(db, DEV_ADMIN_ID).get(task_id)
        db.expunge_all()
        return task


async def _answer(client: TestClient, handed: secretary.HandedOn, fake: QueueFake) -> None:
    """The employee's run ends with its result, as ``research.message.send`` files it."""
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")  # type: ignore[arg-type]
    assert (await _order(client, handed)).status == "running"
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task = await _task(client, request.task_id)
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary=FINDINGS_SUMMARY, claims=[], task=task, evidence=[]
    )


async def _order(client: TestClient, handed: secretary.HandedOn) -> Order:
    async with client.app.state.sessionmaker() as db:
        order = await db.get(Order, handed.order.id)
        assert order is not None
        return order


async def test_the_answer_comes_back_unreviewed_and_is_reported_when_asked(
    client: TestClient,
) -> None:
    handed, fake, conv = await _hand_on(client, report=True)
    await _answer(client, handed, fake)
    store = ProjectStore(client.app.state.sessionmaker)
    request = await store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "accepted"  # no review of the project
    results = [
        m
        for m in await store.messages_of(DEV_ADMIN_ID, request.project_id)
        if m.message_type == "research.result"
    ]
    assert len(results) == 1 and results[0].target_app == "assistant"
    assert len(fake.calls) == 1  # no reviewer run was started
    order = await _order(client, handed)
    assert order.status == "done" and order.reported_at is not None
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and FINDINGS_SUMMARY in said[0] and "is done with" in said[0]


async def test_a_finished_order_of_sheets_is_not_told_as_a_failure(client: TestClient) -> None:
    """Live 2026-12-20: Sheets had prepared the change, the chat said it could not finish."""
    order = Order(target="sheets", topic="Remove the extra text")
    result = ProjectNode(message_type="sheets.result", payload={"summary": "Three lines removed."})
    async with client.app.state.sessionmaker() as db:
        said = await secretary._report_text(db, order, result, "en")
    assert "is done with" in said and "Three lines removed." in said


async def test_without_being_asked_it_reports_nothing_by_itself(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client, report=False)
    await _answer(client, handed, fake)
    order = await _order(client, handed)
    assert order.status == "done" and order.reported_at is None
    assert await _messages(client, conv) == []
    # asked how far it is, the secretary says it, with the brief of the result
    text = await secretary.status_lines(client.app.state.sessionmaker, DEV_ADMIN_ID, conv)
    assert "Compare two backup tools" in text and "done" in text
    assert FINDINGS_SUMMARY in text


async def test_a_failure_is_followed_and_reported(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client, report=True)
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task = await _task(client, request.task_id)
    await service.deliver_failure(
        DEV_ADMIN_ID, request, {"reason": "no_budget", "retryable": False}, task
    )
    order = await _order(client, handed)
    assert order.status == "failed"
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and "could not finish" in said[0]


async def test_a_stopped_chain_stops_the_order(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client, report=True)
    service = _service(client, fake)
    await service.stop_chain(DEV_ADMIN_ID, handed.message.chain_id)  # type: ignore[arg-type]
    assert (await _order(client, handed)).status == "stopped"
    assert fake.canceled == [handed.message.task_id]


async def _end_unheard(client: TestClient, task_id: Any, status: str, **fields: Any) -> None:
    """The task's end is stored, and the hub goes down before anyone hears of it."""
    async with client.app.state.sessionmaker() as db:
        await db.execute(
            update(AgentTask).where(AgentTask.id == task_id).values(status=status, **fields)
        )
        await db.commit()


@pytest.mark.parametrize(
    ("status", "fields", "state", "ends"),
    [
        ("done", {"summary": FINDINGS_SUMMARY}, "accepted", "done"),
        ("failed", {"error": "no model answered"}, "failed", "failed"),
        ("failed", {"stop_reason": "time_budget", "error": "timed out"}, "failed", "failed"),
        ("failed", {"stop_reason": "internal", "error": "KeyError: 'x'"}, "failed", "failed"),
        ("canceled", {}, "stopped", "stopped"),
    ],
)
async def test_an_end_nobody_heard_is_taken_in_at_the_next_start(
    client: TestClient, status: str, fields: dict[str, Any], state: str, ends: str
) -> None:
    """Live 2026-12-22: three orders stood on "running" for days, their tasks had ended."""
    handed, fake, conv = await _hand_on(client, report=True)
    service = _service(client, fake)
    task_id = handed.message.task_id
    await service.on_task_event(DEV_ADMIN_ID, task_id, "started")  # type: ignore[arg-type]
    await _end_unheard(client, task_id, status, **fields)
    assert (await _order(client, handed)).status == "running"
    assert await service.settle_unheard() == 1
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == state and (await _order(client, handed)).status == ends
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == (0 if ends == "stopped" else 1)
    assert len(fake.calls) == 1  # the task did not run again
    assert await service.settle_unheard() == 0
    assert len(await _messages(client, conv)) == len(said)


def test_the_start_of_the_hub_takes_the_unheard_ends_in(app: FastAPI) -> None:
    with TestClient(app) as before:
        assert before.portal is not None
        handed, _, _ = before.portal.call(_hand_on, before)
        before.portal.call(_end_unheard, before, handed.message.task_id, "failed")
    with TestClient(app) as after:
        assert after.portal is not None
        assert after.portal.call(_order, after, handed).status == "failed"


async def test_a_running_task_is_left_alone_at_the_start(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client)
    service = _service(client, fake)
    await service.on_task_event(DEV_ADMIN_ID, handed.message.task_id, "started")  # type: ignore[arg-type]
    assert await service.settle_unheard() == 0
    assert (await _order(client, handed)).status == "running"


async def test_an_answer_that_was_filed_already_is_not_filed_twice(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hub went down after the result was stored, before the request and its order followed."""
    handed, fake, conv = await _hand_on(client, report=True)
    service = _service(client, fake)
    await service.on_task_event(DEV_ADMIN_ID, handed.message.task_id, "started")  # type: ignore[arg-type]
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await _end_unheard(client, request.task_id, "done", summary=FINDINGS_SUMMARY)
    payload, _ = message_result.result_payload(
        summary=FINDINGS_SUMMARY, claims=[], evidence=[], open_points=[], coverage=None
    )
    await service._file(DEV_ADMIN_ID, request, "research.result", payload, "accepted", stats={})
    assert await service.settle_unheard() == 1
    filed = [
        m
        for m in await service.store.messages_of(DEV_ADMIN_ID, request.project_id)
        if m.in_reply_to == request.id
    ]
    assert len(filed) == 1 and (await _order(client, handed)).status == "done"
    assert FINDINGS_SUMMARY in (await _messages(client, conv))[0].content


async def test_an_order_whose_request_has_ended_follows_it(client: TestClient) -> None:
    """The request was settled, but its order was not told: "running" with nothing behind it."""
    handed, fake, _ = await _hand_on(client)
    await _answer(client, handed, fake)
    async with client.app.state.sessionmaker() as db:
        await db.execute(update(Order).where(Order.id == handed.order.id).values(status="running"))
        await db.commit()
    assert await _service(client, fake).settle_unheard() == 1
    assert (await _order(client, handed)).status == "done"


async def test_a_request_whose_task_is_gone_ends_as_failed(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client)
    async with client.app.state.sessionmaker() as db:
        await db.execute(
            update(ProjectNode)
            .where(ProjectNode.id == handed.message.id)
            .values(task_id=None, msg_state="running")
        )
        await db.commit()
    assert await _service(client, fake).settle_unheard() == 1
    assert (await _order(client, handed)).status == "failed"


async def test_a_second_try_is_not_ended_by_the_failure_of_the_first(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client)
    service = _service(client, fake)
    first = await _task(client, handed.message.task_id)
    await _end_unheard(client, first.id, "failed", error="no model answered")
    await service.settle_unheard()
    assert await service.retry_failed(DEV_ADMIN_ID, True, handed.message.id) == ""
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await _end_unheard(client, request.task_id, "done", summary=FINDINGS_SUMMARY)
    assert await service.settle_unheard() == 1
    assert (await _order(client, handed)).status == "done"


async def test_a_task_that_crashes_ends_its_order(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The crash was stored on the task, but nobody was told: no restart needed to get stuck."""
    agents = client.app.state.agents

    async def crash(*_: Any, **__: Any) -> None:
        raise RuntimeError("a bug of the loop")

    handed, _, _ = await _hand_on(client)
    monkeypatch.setattr(agents.loop, "run", crash)
    await agents._run(handed.message.task_id, DEV_ADMIN_ID)
    assert (await _order(client, handed)).status == "failed"


async def test_the_list_is_the_persons_own(client: TestClient) -> None:
    other, _ = make_user(TEST_DB_URL, "someone-else")
    handed, _, conv = await _hand_on(client, report=False)
    sm = client.app.state.sessionmaker
    status = await secretary.status_lines(sm, DEV_ADMIN_ID, conv)
    assert "Compare two backup tools" in status and "waiting in the queue" in status
    assert await secretary.status_lines(sm, other) == "Nothing is handed on right now."
    async with sm() as db:
        assert await secretary.OrderStore(db, other).of_message(handed.message.id) is None
        assert await secretary.OrderStore(db, other).listed() == []
    # and in German
    de = await secretary.status_lines(sm, DEV_ADMIN_ID, conv, "de")
    assert "wartet in der Warteschlange" in de


# --- in the chat ---------------------------------------------------------------------------------


def _chat(client: TestClient) -> str:
    return client.post("/api/conversations", headers=AUTH, json={"application": "chat"}).json()[
        "id"
    ]


def test_in_chat_a_reading_task_is_handed_on_without_a_click(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.app.state.settings.secretary_routing = True
    fake = QueueFake(client.app.state.sessionmaker)
    monkeypatch.setattr(client.app.state.agents, "start", fake.start)
    asked: list[str] = []

    async def route(
        gateway: Any, requested: str, text: str, history: str = "", desk: Any = None
    ) -> Any:
        asked.append(text)
        if "how far" in text:
            return secretary.Route("status")
        return secretary.Route("hand_on", "research", "Compare two backup tools", (), False)

    monkeypatch.setattr(secretary, "route", route)
    conv = _chat(client)
    status, events, _ = ask_with(client, conv, "Have research compare two backup tools")
    assert status == 200 and events[-1][0] == "done"
    done = events[-1][1]["message"]["content"]
    assert "Research" in done and "Compare two backup tools" in done
    assert "how far is it" in done  # no report was asked for
    assert fake.calls[0]["application"] == "research"
    _, events, _ = ask_with(client, conv, "how far is it?")
    assert "waiting in the queue" in events[-1][1]["message"]["content"]
    assert asked == ["Have research compare two backup tools", "how far is it?"]


def _brief_world(client: TestClient, monkeypatch: pytest.MonkeyPatch, prepared: Any) -> Any:
    """The chat hands a Sheets task on; its reading run and the brief call are stand-ins."""
    from topcoat_hub import order_brief
    from topcoat_hub.chat_engine import answer

    client.app.state.settings.secretary_routing = True
    fake = QueueFake(client.app.state.sessionmaker)
    monkeypatch.setattr(client.app.state.agents, "start", fake.start)

    async def route(*_: Any, **__: Any) -> Any:
        return secretary.Route(
            "hand_on", "sheets", "Remove the extra text", ("Which text?",), False
        )

    async def material(*_: Any) -> str:
        return "E1: Hold the Line\nTranscribed by someone\n[Verse 1] ..."

    seen: list[tuple[Any, ...]] = []

    async def prepare(*args: Any) -> Any:
        seen.append(args)
        return prepared

    monkeypatch.setattr(secretary, "route", route)
    monkeypatch.setattr(answer, "_brief_material", material)
    monkeypatch.setattr(order_brief, "prepare", prepare)
    return fake, seen


def test_in_chat_an_open_point_is_asked_before_anything_is_handed_on(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D149: the chat is the person's interface; what it cannot settle it asks, not the employee."""
    from topcoat_hub.order_brief import Prepared

    fake, seen = _brief_world(client, monkeypatch, Prepared(None, ("Which lines go?",)))
    _, events, _ = ask_with(client, _chat(client), "Remove the extra text from Hold the Line")
    done = events[-1][1]["message"]["content"]
    assert "Before I hand this to Sheets" in done and "- Which lines go?" in done
    assert fake.calls == []  # nothing went out
    assert "Transcribed by someone" in seen[0][-1]  # the brief saw what the run read


def test_in_chat_the_person_is_asked_once_and_then_the_order_goes_out(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live 2026-12-20: the same questions came twice; the answer to them is no new wish, even
    when the routing model would answer it itself."""
    from topcoat_hub.order_brief import Prepared

    fake, seen = _brief_world(client, monkeypatch, Prepared(None, ("Which lines go?",)))
    conv = _chat(client)
    ask_with(client, conv, "Remove the extra text from Hold the Line")

    async def route(*_: Any, **__: Any) -> Any:
        return secretary.Route("answer")

    monkeypatch.setattr(secretary, "route", route)
    _, events, _ = ask_with(client, conv, "You have enough information.")
    done = events[-1][1]["message"]["content"]
    assert "I handed this to Sheets" in done and "I need to know" not in done
    assert "Which lines go?" in fake.calls[0]["prompt"]  # open, and Sheets' to settle
    assert "Remove the extra text from Hold the Line" in seen[1][5]  # the wish itself


def test_in_chat_an_employee_named_by_the_person_gets_the_task(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from topcoat_hub.order_brief import Prepared

    fake, _ = _brief_world(client, monkeypatch, Prepared({"goal": "g", "scope": "s"}, ()))

    async def route(*_: Any, **__: Any) -> Any:
        return secretary.Route("answer")

    monkeypatch.setattr(secretary, "route", route)
    ask_with(client, _chat(client), "Bitte lasse die Verwaltung einmal einen Status Check machen.")
    assert fake.calls[0]["application"] == "admin"


@pytest.mark.parametrize(("changes", "handed"), [(False, False), (True, True)])
def test_a_question_to_sheets_by_name_is_no_order(changes: bool, handed: bool) -> None:
    """An order to Sheets ends in a change or fails, so "ask Sheets which capo" is looked up."""
    from topcoat_hub.chat_engine import answer

    turn: Any = SimpleNamespace(
        history=[("user", "x")], last_user_text="Frag Sheets, welcher Kapo bei Halo ist"
    )
    got = answer._settled_route(turn, secretary.Route("look", "sheets", "Kapo", changes=changes))
    assert got is not None and got.hands_on is handed and got.looks is not handed


def test_in_chat_a_settled_order_goes_out_with_its_brief(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from topcoat_hub.order_brief import Prepared

    brief = {
        "goal": "Only the song remains",
        "scope": "Sheet 'Hold the Line', the two lines above [Verse 1]",
        "instructions": ["Delete the line 'Transcribed by someone'"],
        "keep": ["everything from [Verse 1] on"],
    }
    fake, _ = _brief_world(client, monkeypatch, Prepared(brief, ()))
    _, events, _ = ask_with(client, _chat(client), "Remove the extra text from Hold the Line")
    done = events[-1][1]["message"]["content"]
    assert "Goal: Only the song remains" in done and "Scope: Sheet 'Hold the Line'" in done
    assert fake.calls[0]["application"] == "sheets"
    assert "Delete the line 'Transcribed by someone'" in fake.calls[0]["prompt"]
    assert "Which text?" not in fake.calls[0]["prompt"]  # the chat settled it, not the employee


def test_in_chat_the_secretary_answering_itself_keeps_the_answer(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.app.state.settings.secretary_routing = True

    async def route(
        gateway: Any, requested: str, text: str, history: str = "", desk: Any = None
    ) -> Any:
        return secretary.Route("answer")

    monkeypatch.setattr(secretary, "route", route)
    status, events, _ = ask_with(client, _chat(client), "What is a container?")
    assert status == 200 and events[-1][0] == "done"
    meta = next(d for e, d in events if e == "meta")
    assert meta.get("node") != "hub"  # the model wrote the answer, nothing was handed on


def test_reading_a_sheet_is_no_order_to_sheets() -> None:
    """Live 2026-12-22: "can you read the sheet?" became an order to clean the sheet up."""
    raw = {
        "action": "hand_on", "to": "sheets", "topic": "Read the sheet", "questions": [],
        "report_when_done": False,
    }  # fmt: skip
    seen, change = (secretary.parse_route({"changes": c, **raw}) for c in (False, True))
    assert seen is not None and seen.looks and not seen.hands_on
    assert change is not None and change.hands_on
    research = secretary.parse_route({"changes": False, **raw, "to": "research"})
    assert research is not None and research.hands_on  # reading is what the others are for
    for needs, action, looks in [
        ("stored", "hand_on", True),  # "read the sheet" went to Administration as well
        ("machines", "hand_on", False),
        ("nothing", "answer", False),
        ("stored", "status", False),
    ]:
        said = {**raw, "needs": needs, "changes": False, "action": action, "to": "admin"}
        got = secretary.parse_route(said)
        assert got is not None and got.looks is looks, (needs, action)
    # a state is never told from memory: who has the tools for the machines reads it
    state = {**raw, "needs": "machines", "changes": False, "action": "answer", "to": "dev"}
    got = secretary.parse_route({**state, "topic": "What is the status of vm-docker?"})
    assert got is not None and got.hands_on and got.to == "admin"
    for no_task in ("", "any"):
        got = secretary.parse_route({**state, "topic": no_task})
        # no order yet: the chat fills in the message's own words (answer._settled_route)
        assert got is not None and (got.action, got.to, got.topic) == ("hand_on", "admin", "")
    told = secretary.parse_route(state, "Meine Server laufen heute richtig ruhig, das freut mich.")
    assert told is not None and told.action == "answer" and not told.hands_on


@pytest.mark.parametrize(
    ("text", "tells"),
    [
        ("Meine Server laufen heute richtig ruhig, das freut mich.", True),
        ("Puh, langer Tag. Der PC war heute echt laut.", True),
        ("Ich hab gestern endlich den neuen Switch eingebaut, sieht super aus.", True),
        ("I finally moved the NAS into the new rack yesterday.", True),
        ("What a day, the server room was really hot.", True),
        ("Was für ein Tag, der Server war richtig laut.", True),
        ("Plattenplatz auf dem NAS", False),
        ("Schau bitte nach, ob auf meinen Servern irgendwo die Platte voll läuft.", False),
        ("Der Server ist heute langsam. Woran liegt das?", False),
        ("Mich würde interessieren, wie voll die Platten auf dem NAS sind", False),
        ("Sag mir mal wie es den Servern gerade so geht", False),
        ("is everything on the servers running as it should", False),
        ("I want to know how full the disks are", False),
        ("Lass die Verwaltung einmal einen Status Check machen.", False),
        ("Backup went through last night, finally", True),
        ("Endlich läuft der neue Server im Keller", True),
        # questions without a question mark, and long headwords
        ("Läuft auf dem NAS gerade noch alles", False),
        ("Sind alle Container auf node-amd oben", False),
        ("Hat das Backup heute Nacht geklappt", False),
        ("Gibt es neue Fehler in den Logs", False),
        ("Hello, has the backup run last night", False),
        ("Keine Ahnung, wie voll die Platte ist", False),
        ("I have no idea how full the disk is", False),
        ("Ich brauche mal einen Überblick vom NAS", False),
        ("freier Speicher auf dem großen NAS", False),
        ("disk space on all of my servers", False),
    ],
)
def test_telling_something_about_a_machine_is_no_order(text: str, tells: bool) -> None:
    assert secretary.only_tells(text) is tells


def test_a_pasted_run_of_blank_lines_does_not_hold_the_hub() -> None:
    started = time.monotonic()
    assert not secretary.only_tells("\n" * 20_000 + "free space on the NAS")
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Was steht in meiner Akte Optane?", True),
        ("Such mal in meinen Notizen nach dem WLAN-Kabel", True),
        ("Was steht im Wiki zum Thema Backup?", True),
        ("Was steht im Handbuch zum Thema Backup?", True),
        ("Show me the page about nodes in the handbook", True),
        ("Which sheets do I have by Queen?", True),
        ("Show me the note about the router", True),
        ("Welche Aufgaben sind in Topcoat offen?", True),
        ("Zeig mir die offenen Issues", True),
        ("Was steht in Issue 2.17?", True),
        ("What tasks are open?", True),
        ("Wie lege ich eine Notiz an?", False),
        # everyday words, not the person's own things
        ("Which songs did Queen write?", False),
        ("In most cases what helps?", False),
        # a change is never turned into a look
        ("Such im Sheet Halo nach X und ersetze es durch Y", False),
        ("Schreib im Sheet Halo den Refrain neu, was meinst du?", False),
        ("Lösche die Notiz zum WLAN-Kabel", False),
        ("Was ist der Unterschied zwischen RAID 5 und RAID 6?", False),
    ],
)
def test_a_place_the_person_names_is_looked_at(text: str, names: bool) -> None:
    from topcoat_hub import chat_tools

    assert chat_tools.names_own_store(text) is names


@pytest.mark.parametrize(("action", "checking"), [("look", "detected"), ("answer", None)])
def test_a_question_about_something_stored_is_looked_up_first(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    checking: str | None,
) -> None:
    """Live 2026-12-22: "Can you see the sheet X?" was answered from memory with four of 54 sheets,
    and X "did not exist"."""
    client.app.state.settings.secretary_routing = True

    async def route(
        gateway: Any, requested: str, text: str, history: str = "", desk: Any = None
    ) -> Any:
        return secretary.Route(action)

    monkeypatch.setattr(secretary, "route", route)
    _, events, _ = ask_with(client, _chat(client), "Do you know Night Song by the Test Band?")
    assert events[0][1].get("checking") == checking


def test_a_yes_to_an_offer_keeps_the_offer_when_the_routing_says_look(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "ja bitte" to "shall I explain …?" is answered, not looked up as a question of its own."""
    client.app.state.settings.secretary_routing = True

    async def route(*_: Any, **__: Any) -> Any:
        return secretary.Route("look")

    monkeypatch.setattr(secretary, "route", route)
    _, _, node = world
    node.stream_text_fn = lambda req: "web läuft. Soll ich dir erklären, wie du die Logs liest?"
    conv = _chat(client)
    ask_with(client, conv, "Was macht der Container web gerade?", "off")
    _, events, _ = ask_with(client, conv, "ja bitte")
    assert events[0][1].get("checking") is None


def test_in_chat_an_ask_for_a_release_card_is_not_handed_on(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live D137: "gib mir die Freigabekarte" was handed on, and the employee answered "I cannot
    create release cards"; the check of this chat proposes the card (#820)."""
    client.app.state.settings.secretary_routing = True
    asked: list[str] = []

    async def route(
        gateway: Any, requested: str, text: str, history: str = "", desk: Any = None
    ) -> Any:
        asked.append(text)
        return secretary.Route("answer")

    monkeypatch.setattr(secretary, "route", route)
    conv = _chat(client)
    status, events, _ = ask_with(client, conv, "bitte gib mir die Freigabekarte dafür")
    assert status == 200 and events[-1][0] == "done"
    assert asked == []  # the secretary was not asked: the turn stays in this chat
    ask_with(client, conv, "Have research compare two backup tools")
    assert asked == ["Have research compare two backup tools"]


async def test_a_dev_answer_comes_back_unreviewed_too(client: TestClient) -> None:
    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client, DEV_ADMIN_ID)
    decision = secretary.Route("hand_on", "dev", "Explain the queue module", (), True)
    handed = await secretary.hand_on(_service(client, fake), DEV_ADMIN_ID, True, conv, decision)
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task = await _task(client, request.task_id)
    await service.deliver_dev_result(
        DEV_ADMIN_ID, request, {"summary": "The queue hands tasks to workers."}, task
    )
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "accepted"  # no review of the project
    assert len(fake.calls) == 1  # no reviewer run was started
    results = [
        m
        for m in await service.store.messages_of(DEV_ADMIN_ID, request.project_id)
        if m.message_type == "dev.result"
    ]
    assert len(results) == 1 and results[0].target_app == "assistant"
    assert (await _order(client, handed)).status == "done"
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and "The queue hands tasks to workers." in said[0]


async def test_a_reading_dev_answer_is_filed_from_its_evidence(client: TestClient) -> None:
    """2.30: a dev answer without a branch goes the way of research; its findings must still fit
    dev.result (claim, quote, path; no source_url, no coverage), or the filing is refused."""

    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client, DEV_ADMIN_ID)
    decision = secretary.Route("hand_on", "dev", "Explain the queue module", (), True)
    handed = await secretary.hand_on(_service(client, fake), DEV_ADMIN_ID, True, conv, decision)
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task = await _task(client, request.task_id)
    rows = [
        SimpleNamespace(
            ref="E2",
            excerpt="hub/q.py: lines 1-2 of 2\ndef hand(task):\n    return worker(task)",
            source={"capability": "repo.read", "node": "dev-node", "input": {"path": "hub/q.py"}},
        )
    ]
    claims = [
        {"claim": "hand() gives the task to a worker", "evidence": ["E2"]},
        {"claim": "x" * 900, "evidence": ["E9"]},  # not backed: a long open point
    ]
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary="The queue hands tasks to workers.", claims=claims,
        task=task, evidence=rows, coverage={"covered": []},
    )  # fmt: skip
    [result] = [
        m
        for m in await service.store.messages_of(DEV_ADMIN_ID, request.project_id)
        if m.message_type == "dev.result"
    ]
    finding = result.payload["findings"][0]
    assert finding["path"] == "hub/q.py" and finding["quote"] in rows[0].excerpt
    assert set(finding) == {"claim", "quote", "path"}
    assert "coverage" not in result.payload
    assert len(result.payload["open_points"][0]) == 500


async def test_a_question_back_makes_the_order_wait_without_a_planner(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client, report=True)
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task = await _task(client, request.task_id)
    await service.deliver_clarification(
        DEV_ADMIN_ID, request, {"questions": ["Which two tools?"]}, task
    )
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "waiting"
    assert len(fake.calls) == 1  # no planner run was started
    order = await _order(client, handed)
    assert order.status == "waiting" and order.reported_at is None
    assert await _messages(client, conv) == []  # waiting is not done: nothing reported yet
    text = await secretary.status_lines(client.app.state.sessionmaker, DEV_ADMIN_ID, conv)
    assert "has a question back" in text


# --- work cards and "talk to … directly" (issue #37) ---------------------------------------------


def _node(name: str) -> Node:
    return Node(name=name, os="linux", arch="amd64", public_key="k", config={}, config_hash="h")


def test_a_work_card_stands_under_the_message_that_handed_it_on(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.app.state.settings.secretary_routing = True
    fake = QueueFake(client.app.state.sessionmaker)
    monkeypatch.setattr(client.app.state.agents, "start", fake.start)

    async def route(
        gateway: Any, requested: str, text: str, history: str = "", desk: Any = None
    ) -> Any:
        return secretary.Route("hand_on", "admin", "Look at the disk usage", (), False)

    monkeypatch.setattr(secretary, "route", route)
    conv = _chat(client)
    _, events, _ = ask_with(client, conv, "Have Administration look at the disk usage")
    said = events[-1][1]["message"]
    cards = client.get(f"/api/conversations/{conv}/orders", headers=AUTH).json()
    assert len(cards) == 1
    card = cards[0]
    assert card["chat_message_id"] == said["id"]
    assert card["employee"] == "admin" and card["employee_title"] == "Administration"
    assert card["topic"] == "Look at the disk usage" and card["status"] == "queued"
    assert card["summary"] is None and card["direct_conversation_id"] is None
    de = client.get(f"/api/conversations/{conv}/orders?language=de", headers=AUTH).json()
    assert de[0]["employee_title"] == "Verwaltung"


SECRET = "sk-" + "A1b2C3d4" * 6  # an API key the secret filter knows


async def test_a_finished_card_carries_the_whole_summary_without_its_secret(
    client: TestClient,
) -> None:
    handed, fake, conv = await _hand_on(client, report=False)
    await _answer(client, handed, fake)
    cards = await secretary.cards(client.app.state.sessionmaker, DEV_ADMIN_ID, conv)
    assert [c["status"] for c in cards] == ["done"]
    assert cards[0]["summary"] == FINDINGS_SUMMARY and cards[0]["withheld"] == []
    # a result names the machine it is about; a key in it is masked
    machine = f"node-{uuid.uuid4().hex[:6]}"
    async with client.app.state.sessionmaker() as db:
        db.add(_node(machine))
        await db.commit()
    said = f"The disk of {machine} (10.0.0.7) is full. Its log holds {SECRET}."
    handed2, fake2, conv2 = await _hand_on(client, report=False)
    service = _service(client, fake2)
    request = await service.store.get_node(DEV_ADMIN_ID, handed2.message.id)
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")  # type: ignore[arg-type]
    request = await service.store.get_node(DEV_ADMIN_ID, handed2.message.id)
    task = await _task(client, request.task_id)
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary=said, claims=[], task=task,
        evidence=[],
    )  # fmt: skip
    card = (await secretary.cards(client.app.state.sessionmaker, DEV_ADMIN_ID, conv2))[0]
    assert f"The disk of {machine} (10.0.0.7) is full." in card["summary"]
    assert SECRET not in card["summary"] and card["withheld"] == ["api_key"]
    # the model that answers the next message reads the same, and so does "how far is it?"
    sm = client.app.state.sessionmaker
    for text in (
        await secretary.results_block(sm, DEV_ADMIN_ID, conv2),
        await secretary.status_lines(sm, DEV_ADMIN_ID, conv2),
    ):
        assert machine in text and SECRET not in text
    # another conversation, another person and a turn without room get none of it
    assert machine not in await secretary.results_block(sm, DEV_ADMIN_ID, conv)
    stranger, _ = make_user(TEST_DB_URL, f"results-{uuid.uuid4().hex[:6]}")
    assert await secretary.results_block(sm, stranger, conv2) == ""
    assert await secretary.results_block(sm, DEV_ADMIN_ID, conv2, 100) == ""


async def test_cards_are_the_persons_own(client: TestClient) -> None:
    other, other_auth = make_user(TEST_DB_URL, "card-stranger")
    handed, _, conv = await _hand_on(client, report=False)
    assert await secretary.cards(client.app.state.sessionmaker, other, conv) == []
    assert client.get(f"/api/conversations/{conv}/orders", headers=other_auth).status_code == 404
    reply = client.post(f"/api/orders/{handed.order.id}/direct", headers=other_auth)
    assert reply.status_code == 404
    assert client.post(f"/api/orders/{uuid.uuid4()}/direct", headers=AUTH).status_code == 404


async def test_talking_directly_opens_the_employees_conversation_once(client: TestClient) -> None:
    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client)
    decision = secretary.Route(
        "hand_on", "research", "Compare two backup tools", ("Which one is maintained?",), False
    )
    handed = await secretary.hand_on(_service(client, fake), DEV_ADMIN_ID, True, conv, decision)
    # before the result: the task and that it is not done yet
    first = client.post(f"/api/orders/{handed.order.id}/direct", headers=AUTH)
    assert first.status_code == 200
    body = first.json()
    assert body["application"] == "research"
    direct = uuid.UUID(body["conversation_id"])
    seen = client.get(f"/api/conversations/{direct}", headers=AUTH).json()
    assert seen["application"] == "research" and seen["title"] == "Compare two backup tools"
    text = seen["messages"][0]["content"]
    assert seen["messages"][0]["role"] == "assistant"
    assert "Compare two backup tools" in text and "Which one is maintained?" in text
    assert "not done yet" in text
    # a second click opens the same conversation; the card knows it
    again = client.post(f"/api/orders/{handed.order.id}/direct", headers=AUTH).json()
    assert again["conversation_id"] == body["conversation_id"]
    card = (await secretary.cards(client.app.state.sessionmaker, DEV_ADMIN_ID, conv))[0]
    assert card["direct_conversation_id"] == body["conversation_id"]
    # the secretary's own conversation got nothing from this
    assert await _messages(client, conv) == []


async def test_the_direct_conversation_holds_the_employees_own_result(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client, report=False)
    hidden = f"node-{uuid.uuid4().hex[:6]}"
    async with client.app.state.sessionmaker() as db:
        db.add(_node(hidden))
        await db.commit()
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")  # type: ignore[arg-type]
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task = await _task(client, request.task_id)
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary=f"Tool A runs on {hidden}.", claims=[], task=task,
        evidence=[],
    )  # fmt: skip
    body = client.post(f"/api/orders/{handed.order.id}/direct?language=de", headers=AUTH).json()
    seen = client.get(f"/api/conversations/{body['conversation_id']}", headers=AUTH).json()
    text = seen["messages"][0]["content"]
    # the employee's own context: its summary as it wrote it (the filter stands before the
    # secretary only), in the language asked for
    assert f"Tool A runs on {hidden}." in text and "Mein Ergebnis" in text


async def test_a_deleted_direct_conversation_is_made_again(client: TestClient) -> None:
    handed, _, _ = await _hand_on(client, report=False)
    first = client.post(f"/api/orders/{handed.order.id}/direct", headers=AUTH).json()
    assert (
        client.delete(f"/api/conversations/{first['conversation_id']}", headers=AUTH).status_code
        == 204
    )
    second = client.post(f"/api/orders/{handed.order.id}/direct", headers=AUTH).json()
    assert second["conversation_id"] != first["conversation_id"]


def test_in_chat_a_refused_hand_on_says_so_instead_of_handed(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.app.state.settings.secretary_routing = True
    fake = QueueFake(client.app.state.sessionmaker, refuse="too many tasks")
    monkeypatch.setattr(client.app.state.agents, "start", fake.start)

    async def route(
        gateway: Any, requested: str, text: str, history: str = "", desk: Any = None
    ) -> Any:
        return secretary.Route("hand_on", "research", "Compare two backup tools", (), True)

    monkeypatch.setattr(secretary, "route", route)
    status, events, _ = ask_with(client, _chat(client), "Have research compare two backup tools")
    assert status == 200 and events[-1][0] == "done"
    done = events[-1][1]["message"]["content"]
    assert "could not hand this" in done and "in a few minutes" in done
    assert "I handed this" not in done


# --- the screen-read mark (D131, #440) -----------------------------------------------------------


async def _mark(client: TestClient, conv: uuid.UUID) -> None:
    """An earlier answer of the conversation was written by a run that read the screen."""
    async with client.app.state.sessionmaker() as db:
        await ChatStore(db, DEV_ADMIN_ID).add_message(conv, "assistant", "x", screen_read=True)
        await db.commit()


async def test_a_task_handed_on_from_a_marked_conversation_starts_marked(
    client: TestClient,
) -> None:
    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client)
    await _mark(client, conv)
    decision = secretary.Route("hand_on", "research", "Compare two backup tools", (), True)
    handed = await secretary.hand_on(_service(client, fake), DEV_ADMIN_ID, True, conv, decision)
    assert fake.calls[0].get("screen_read") is True
    # its report comes back with the mark, and so does the employee's own conversation
    await _answer(client, handed, fake)
    assert [m.screen_read for m in await _messages(client, conv)] == [True, True]
    body = client.post(f"/api/orders/{handed.order.id}/direct", headers=AUTH).json()
    seen = client.get(f"/api/conversations/{body['conversation_id']}", headers=AUTH).json()
    assert seen["messages"][0]["screen_read"] is True


async def test_a_report_of_a_task_that_read_the_screen_carries_the_mark(
    client: TestClient,
) -> None:
    from topcoat_hub.models import ToolCall

    handed, fake, conv = await _hand_on(client, report=True)
    assert "screen_read" not in fake.calls[0]  # an unmarked conversation hands on unmarked
    async with client.app.state.sessionmaker() as db:
        request = await ProjectStore(client.app.state.sessionmaker).get_node(
            DEV_ADMIN_ID, handed.message.id
        )
        db.add(
            ToolCall(
                user_id=DEV_ADMIN_ID, node_name="n", input={}, via="agent",
                capability="desktop.windows", task_id=request.task_id, ok=True,
            )
        )  # fmt: skip
        await db.commit()
    await _answer(client, handed, fake)
    said = await _messages(client, conv)
    assert len(said) == 1 and said[0].screen_read is True


async def test_an_unmarked_order_reports_unmarked(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client, report=True)
    await _answer(client, handed, fake)
    assert [m.screen_read for m in await _messages(client, conv)] == [False]


# --- a folder release the employee proposed (D137) ---------------------------------------------


async def test_the_employees_release_card_reaches_the_chat_and_its_release_the_conversation(
    client: TestClient,
) -> None:
    """Live D137: a task handed on found a folder not released; its card never reached the chat
    and a release clicked from it could not be read by any later question."""
    from datetime import UTC, datetime, timedelta

    from topcoat_hub import folder_releases as fr
    from topcoat_hub.models import AgentProposal, AgentTask

    handed, fake, conv = await _hand_on(client, report=False)
    sm = client.app.state.sessionmaker
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request is not None and request.task_id is not None
    employee_task = request.task_id
    node = _node(f"node-{uuid.uuid4().hex[:6]}")
    async with sm() as db:
        db.add(node)
        await db.commit()
        await db.refresh(node)
        node_id = node.id
    # no release proposed: the work card carries none
    cards = await secretary.cards(sm, DEV_ADMIN_ID, conv)
    assert cards[0]["release_for"] is None
    path = "D:\\Games\\Foo\\logs"
    async with sm() as db:
        db.add(
            AgentProposal(
                task_id=employee_task, user_id=DEV_ADMIN_ID, node_id=node_id,
                node_name=node.name, kind=fr.FOLDER_RELEASE, capability=fr.CAPABILITY,
                input={"path": path}, reason="the crash log", effect="e", who_notices="w",
                way_back="b", preview="", evidence=[], content_hash="h" * 64,
                expires_at=datetime.now(UTC) + timedelta(minutes=30),
            )
        )  # fmt: skip
        await db.commit()
    cards = await secretary.cards(sm, DEV_ADMIN_ID, conv)
    assert cards[0]["release_for"] == str(employee_task)
    assert cards[0]["awaits_click"] is True  # not "done": it is the person's turn
    listed = client.get(f"/api/conversations/{conv}/orders", headers=AUTH).json()
    assert listed[0]["release_for"] == str(employee_task)
    # a change of a sheet waits on the work card too (live 2026-12-20), and so does a place to open
    # (D139), an action on a machine not
    for kind, shown in (
        ("sheet_edit", str(employee_task)),
        ("open_place", str(employee_task)),
        ("node_action", None),
    ):
        async with sm() as db:
            await db.execute(
                update(AgentProposal)
                .where(AgentProposal.task_id == employee_task)
                .values(kind=kind)
            )
            await db.commit()
        assert (await secretary.cards(sm, DEV_ADMIN_ID, conv))[0]["release_for"] == shown
    async with sm() as db:
        await db.execute(
            update(AgentProposal)
            .where(AgentProposal.task_id == employee_task)
            .values(kind="sheet_edit", status="executed")
        )
        await db.commit()
    decided = (await secretary.cards(sm, DEV_ADMIN_ID, conv))[0]
    assert (decided["release_for"], decided["awaits_click"]) == (str(employee_task), False)
    async with sm() as db:
        await db.execute(
            update(AgentProposal)
            .where(AgentProposal.task_id == employee_task)
            .values(kind=fr.FOLDER_RELEASE)
        )
        await db.commit()
    # another person sees no card at all
    other, _ = make_user(TEST_DB_URL, "release-stranger")
    assert await secretary.cards(sm, other, conv) == []

    # the click: the release belongs to the conversation the task was handed on from
    releases: fr.FolderReleases = client.app.state.folder_releases
    made = await releases.create(DEV_ADMIN_ID, node_id, path, "crash", None, employee_task)
    assert made["conversation_id"] == str(conv)
    # the next question of that conversation (a check of the chat) reads under it
    async with sm() as db:
        reader = AgentTask(
            id=uuid.uuid4(), user_id=DEV_ADMIN_ID, prompt="what is in it?", title="t",
            origin="chat", conversation_id=conv, status="running",
        )  # fmt: skip
        db.add(reader)
        await db.commit()
    bound = await releases.bind_for_call(DEV_ADMIN_ID, node_id, reader.id, path + "\\a.log")
    assert bound is not None and str(bound.id) == made["id"]


# --- D138 step 5: an order of an Akte reports by default ------------------------------------------


async def _akte(client: TestClient) -> Any:
    store = ProjectStore(client.app.state.sessionmaker)
    shelf = await store.create_project(DEV_ADMIN_ID, title="Homelab R")
    return await store.create_project(DEV_ADMIN_ID, title="Backup R", parent_id=shelf.id)


async def _hand_on_into(
    client: TestClient, akte_id: uuid.UUID
) -> tuple[secretary.HandedOn, QueueFake, uuid.UUID]:
    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client)
    decision = secretary.Route("hand_on", "research", "Compare two backup tools", (), False)
    handed = await secretary.hand_on(
        _service(client, fake), DEV_ADMIN_ID, True, conv, decision, project_id=akte_id
    )
    return handed, fake, conv


async def test_an_order_of_an_akte_reports_without_being_asked(client: TestClient) -> None:
    akte = await _akte(client)
    handed, fake, conv = await _hand_on_into(client, akte.id)
    assert handed.order.project_id == akte.id and handed.message.project_id == akte.id
    await _answer(client, handed, fake)
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and said[0].startswith("**Backup R** · ")
    assert FINDINGS_SUMMARY in said[0]


async def test_the_person_switches_the_reports_of_an_akte_off(client: TestClient) -> None:
    akte = await _akte(client)
    r = client.put(
        f"/api/project/projects/{akte.id}/report_orders",
        headers=AUTH,
        json={"revision": akte.revision, "on": False},
    )
    assert r.status_code == 200 and r.json()["report_orders"] is False, r.text
    handed, fake, conv = await _hand_on_into(client, akte.id)
    await _answer(client, handed, fake)
    order = await _order(client, handed)
    assert order.status == "done" and order.reported_at is None
    assert await _messages(client, conv) == []
    # the switch is a line of the Akte's Verlauf; an order of no Akte keeps the old rule
    store = ProjectStore(client.app.state.sessionmaker)
    lines = await store.timeline(DEV_ADMIN_ID, akte.id)
    assert any(e.kind == "project.updated" and e.payload == {"report_orders": False} for e in lines)
    plain, fake2, conv2 = await _hand_on(client, report=False)
    assert plain.order.project_id is None
    await _answer(client, plain, fake2)
    assert await _messages(client, conv2) == []


async def test_a_confidential_akte_reports_only_a_pointer(client: TestClient) -> None:
    akte = await _akte(client)
    r = client.put(
        f"/api/project/projects/{akte.id}/confidential",
        headers=AUTH,
        json={"revision": akte.revision, "on": True},
    )
    assert r.status_code == 200 and r.json()["confidential"] is True, r.text
    handed, fake, conv = await _hand_on_into(client, akte.id)
    await _answer(client, handed, fake)
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and said[0].startswith("**Backup R** · ")
    assert "confidential" in said[0]
    assert FINDINGS_SUMMARY not in said[0] and "Compare two backup tools" not in said[0]
    # "how far is it?" and the work card carry no brief of it either
    sm = client.app.state.sessionmaker
    status = await secretary.status_lines(sm, DEV_ADMIN_ID, conv)
    assert "done" in status and FINDINGS_SUMMARY not in status
    [card] = await secretary.cards(sm, DEV_ADMIN_ID, conv)
    assert card["status"] == "done" and card["summary"] is None
    assert await secretary.results_block(sm, DEV_ADMIN_ID, conv) == ""


async def test_an_akte_made_confidential_later_takes_its_results_out_of_the_next_prompt(
    client: TestClient,
) -> None:
    akte = await _akte(client)
    handed, fake, conv = await _hand_on_into(client, akte.id)
    await _answer(client, handed, fake)
    sm = client.app.state.sessionmaker
    assert FINDINGS_SUMMARY in await secretary.results_block(sm, DEV_ADMIN_ID, conv)
    r = client.put(
        f"/api/project/projects/{akte.id}/confidential",
        headers=AUTH,
        json={"revision": akte.revision, "on": True},
    )
    assert r.status_code == 200, r.text
    assert await secretary.results_block(sm, DEV_ADMIN_ID, conv) == ""


def test_the_akte_title_of_a_report_stays_plain_text() -> None:
    assert secretary._plain("Backup R") == "Backup R"
    assert secretary._plain("**x** [y](http://a)\n_z_") == r"\*\*x\*\* \[y\](http://a) \_z\_"


# --- D138 step 5: the inbox tells an Akte's orders and carries the Akte ---------------------------


def _inbox(client: TestClient) -> list[dict[str, Any]]:
    r = client.get("/api/inbox", headers=AUTH)
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["kind"].startswith("order_")]


async def test_a_finished_order_of_an_akte_is_an_inbox_item_that_opens_the_akte(
    client: TestClient,
) -> None:
    akte = await _akte(client)
    handed, fake, _ = await _hand_on_into(client, akte.id)
    await _answer(client, handed, fake)
    [item] = _inbox(client)
    assert item["kind"] == "order_done" and item["group"] == "results" and not item["urgent"]
    assert item["title"] == "Compare two backup tools"
    assert item["ref"]["module"] == "page.project"
    assert item["ref"]["props"] == {"project": str(akte.id)}
    assert item["ref"]["akte"] == {"id": str(akte.id), "title": "Backup R"}
    # an order of no Akte keeps the old rule: its report is the chat message only
    plain, fake2, _ = await _hand_on(client, report=True)
    await _answer(client, plain, fake2)
    assert len(_inbox(client)) == 1


async def test_the_report_switch_also_keeps_the_inbox_quiet(client: TestClient) -> None:
    akte = await _akte(client)
    r = client.put(
        f"/api/project/projects/{akte.id}/report_orders",
        headers=AUTH,
        json={"revision": akte.revision, "on": False},
    )
    assert r.status_code == 200, r.text
    handed, fake, _ = await _hand_on_into(client, akte.id)
    await _answer(client, handed, fake)
    assert _inbox(client) == []


async def test_a_confidential_akte_reaches_the_inbox_by_its_title_only(client: TestClient) -> None:
    akte = await _akte(client)
    r = client.put(
        f"/api/project/projects/{akte.id}/confidential",
        headers=AUTH,
        json={"revision": akte.revision, "on": True},
    )
    assert r.status_code == 200, r.text
    handed, fake, _ = await _hand_on_into(client, akte.id)
    await _answer(client, handed, fake)
    [item] = _inbox(client)
    assert item["title"] == "Backup R" and item["summary"] == ""
    assert "Compare two backup tools" not in json.dumps(item)
    assert FINDINGS_SUMMARY not in json.dumps(item)


async def _set_status(client: TestClient, handed: secretary.HandedOn, status: str) -> None:
    async with client.app.state.sessionmaker() as db:
        order = await db.get(Order, handed.order.id)
        assert order is not None
        order.status = status
        await db.commit()


async def test_an_order_that_waits_for_the_person_is_always_told(client: TestClient) -> None:
    akte = await _akte(client)
    r = client.put(
        f"/api/project/projects/{akte.id}/report_orders",
        headers=AUTH,
        json={"revision": akte.revision, "on": False},
    )
    assert r.status_code == 200, r.text
    handed, _, _ = await _hand_on_into(client, akte.id)
    await _set_status(client, handed, "waiting")
    [item] = _inbox(client)
    assert item["kind"] == "order_waiting" and item["unresolved"] and item["group"] == "decide"
    assert item["ref"]["akte"]["title"] == "Backup R"
    # once the order goes on, the item is settled and leaves the inbox
    await _set_status(client, handed, "running")
    assert _inbox(client) == []


async def test_an_akte_made_confidential_later_hides_the_topic_of_its_open_items(
    client: TestClient,
) -> None:
    # review of PR #911: the item was made while the Akte was not confidential; a waiting item
    # stays in the inbox after it was read, and the store only renews unread titles
    akte = await _akte(client)
    handed, _, _ = await _hand_on_into(client, akte.id)
    await _set_status(client, handed, "waiting")
    [item] = _inbox(client)
    assert item["title"] == "Compare two backup tools"
    r = client.post(f"/api/inbox/{item['id']}/open", headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.put(
        f"/api/project/projects/{akte.id}/confidential",
        headers=AUTH,
        json={"revision": akte.revision, "on": True},
    )
    assert r.status_code == 200, r.text
    [item] = _inbox(client)
    assert item["title"] == "Backup R" and item["summary"] == ""
    assert "Compare two backup tools" not in json.dumps(item)


async def test_a_waiting_order_is_not_crowded_out_by_many_finished_ones(
    client: TestClient,
) -> None:
    akte = await _akte(client)
    handed, _, _ = await _hand_on_into(client, akte.id)
    await _set_status(client, handed, "waiting")
    async with client.app.state.sessionmaker() as db:
        for n in range(70):
            db.add(
                Order(
                    user_id=handed.order.user_id,
                    target="research",
                    topic=f"Older finished order {n}",
                    status="done",
                    project_id=akte.id,
                )
            )
        await db.commit()
    waiting = [i for i in _inbox(client) if i["kind"] == "order_waiting"]
    assert len(waiting) == 1 and waiting[0]["unresolved"]


async def test_an_order_to_sheets_is_not_done_without_a_prepared_change(
    client: TestClient,
) -> None:
    """Live 2026-12-20 (D149): the Sheets agent read the sheet, sent its result and the order was
    done, but no card waited for the person. A result without a sheet_edit is refused."""
    from topcoat_hub.message_tools import MessageTools
    from topcoat_hub.tools import Caller, ToolError

    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client)
    decision = secretary.Route("hand_on", "sheets", "Remove the extra text", (), False)
    handed = await secretary.hand_on(_service(client, fake), DEV_ADMIN_ID, True, conv, decision)
    request = await _service(client, fake).store.get_node(DEV_ADMIN_ID, handed.message.id)
    run = Caller(DEV_ADMIN_ID, True, "agent", application="sheets", task_id=request.task_id)
    tools = MessageTools(client.app.state.sessionmaker)
    with pytest.raises(ToolError) as refused:
        await tools.run_tool(
            run, "sheets.message.send", {"kind": "result", "summary": "Removed the text."}
        )
    assert refused.value.code == "no_change_prepared"
    # the way that exists: the card is made from the finish (live 2026-12-22)
    assert "sheets.edit" in refused.value.message and "finish" in refused.value.message
    # and a run that ends without the change is a failure, told in the conversation, whatever it
    # says of itself
    async with client.app.state.sessionmaker() as db:
        await db.execute(
            update(AgentTask)
            .where(AgentTask.id == request.task_id)
            .values(status="done", summary="Removed the text.")
        )
        await db.commit()
    await _service(client, fake).on_task_event(DEV_ADMIN_ID, request.task_id, "done")
    assert (await _order(client, handed)).status == "failed"
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and "could not finish" in said[0]


def test_a_full_queue_is_told_in_the_persons_words() -> None:
    from topcoat_hub.chat_engine.answer import not_handed_on

    reason = "the agent queue refused it: too many tasks are running; wait or cancel one"
    busy = not_handed_on("de", reason, "Verwaltung")
    assert "queue" not in busy and "in ein paar Minuten" in busy and "Verwaltung" in busy
    assert "(no node)" in not_handed_on("en", "no node", "Administration")
