"""An order of the secretary whose task failed on a full context (D138, answer 9; issue #849).

The model's context-full refusal is often passing (other requests hold the slots): the hub starts
the order's task once more by itself, and only on that error class. A second refusal fails the order
as before. The person's "try again" on a failed order starts the task anew and the order follows
it, reported again when the person asked for a report.

The agent queue is the fake of test_project_queue (the real task table); the test plays the end of
each run."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_project_queue import QueueFake
from tests.test_secretary import (
    FINDINGS_SUMMARY,
    _hand_on,
    _messages,
    _order,
    _service,
    _task,
)
from tests.users import make_user
from topcoat_hub import secretary
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.gateway import CONTEXT_FULL_MESSAGE
from topcoat_hub.message_service import RETRIED_KEY, MessageService
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask


async def _end(client: TestClient, task_id: uuid.UUID, error: str) -> None:
    """The run ends failed with ``error``, as the agent loop stores it."""
    async with client.app.state.sessionmaker() as db:
        task = await db.get(AgentTask, task_id)
        assert task is not None
        task.status, task.error, task.stop_reason = "failed", error, "model_unavailable"
        await db.commit()


async def _fail_current(
    client: TestClient, service: MessageService, handed: secretary.HandedOn, error: str
) -> uuid.UUID:
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.task_id is not None
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")
    await _end(client, request.task_id, error)
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "failed")
    return request.task_id


async def _succeed_current(
    client: TestClient, service: MessageService, handed: secretary.HandedOn
) -> None:
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.task_id is not None
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")
    task = await _task(client, request.task_id)
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary=FINDINGS_SUMMARY, claims=[], task=task, evidence=[]
    )


async def test_a_full_context_is_tried_once_more_and_the_order_ends_done(
    client: TestClient,
) -> None:
    handed, fake, conv = await _hand_on(client, report=True)
    service = _service(client, fake)
    first = await _fail_current(client, service, handed, CONTEXT_FULL_MESSAGE)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert len(fake.calls) == 2  # started once more, the same reading task
    assert fake.calls[1]["prompt"] == fake.calls[0]["prompt"]
    assert request.task_id != first and request.msg_state == "queued"
    assert (request.stats or {})[RETRIED_KEY] == {"auto": str(first)}
    order = await _order(client, handed)
    assert order.status == "queued" and order.reported_at is None
    assert await _messages(client, conv) == []  # no failure was told
    await _succeed_current(client, service, handed)
    order = await _order(client, handed)
    assert order.status == "done" and order.reported_at is not None
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and FINDINGS_SUMMARY in said[0]


async def test_the_second_run_gets_what_the_first_one_found(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client, report=True)
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    async with client.app.state.sessionmaker() as db:
        task = await db.get(AgentTask, request.task_id)
        source = {"capability": "web.fetch", "input": {"url": "https://example.org/a"}}
        await AgentStore(db, DEV_ADMIN_ID).add_evidence(
            task, "live", source, "The deadline is 31 March.", 25
        )
    await _fail_current(client, service, handed, CONTEXT_FULL_MESSAGE)
    prompt = fake.calls[1]["prompt"]
    assert "E1 | https://example.org/a | The deadline is 31 March." in prompt
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    async with client.app.state.sessionmaker() as db:
        rows = await AgentStore(db, DEV_ADMIN_ID).evidence(request.task_id)
        assert [(r.ref, r.excerpt) for r in rows] == [("E1", "The deadline is 31 March.")]


async def test_a_second_full_context_fails_the_order(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client, report=True)
    service = _service(client, fake)
    await _fail_current(client, service, handed, CONTEXT_FULL_MESSAGE)
    await _fail_current(client, service, handed, CONTEXT_FULL_MESSAGE)
    assert len(fake.calls) == 2  # once, not again
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "failed"
    assert (await _order(client, handed)).status == "failed"
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 1 and "could not finish" in said[0]


async def test_the_servers_own_words_count_as_a_full_context(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client, report=False)
    service = _service(client, fake)
    raw = 'the model answered 400: {"error": {"type": "exceed_context_size_error"}}'
    await _fail_current(client, service, handed, raw)
    assert len(fake.calls) == 2


async def test_another_failure_is_not_tried_again(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client, report=False)
    service = _service(client, fake)
    await _fail_current(client, service, handed, "not enough free RAM on node-amd")
    assert len(fake.calls) == 1
    assert (await _order(client, handed)).status == "failed"


async def test_a_request_of_a_project_is_not_tried_again(client: TestClient) -> None:
    """Only the secretary's orders: a project's own request has its review and its chain."""
    handed, _, _ = await _hand_on(client, report=False)
    fake = QueueFake(client.app.state.sessionmaker)
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    request.source_app = "research"  # as a project's request between two applications
    task: Any = type("T", (), {"error": CONTEXT_FULL_MESSAGE, "scope": None, "model": None})()
    assert await service._retry_context_full(DEV_ADMIN_ID, request, task) is False
    assert fake.calls == []


async def test_the_person_tries_a_failed_order_again(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client, report=True)
    service = _service(client, fake)
    await _fail_current(client, service, handed, "not enough free RAM on node-amd")
    order = await _order(client, handed)
    assert order.status == "failed" and order.reported_at is not None
    assert await secretary.retry_order(service, DEV_ADMIN_ID, True, order.id) == ""
    order = await _order(client, handed)
    assert order.status == "queued" and order.reported_at is None
    assert len(fake.calls) == 2
    await _succeed_current(client, service, handed)
    order = await _order(client, handed)
    assert order.status == "done" and order.reported_at is not None
    said = [m.content for m in await _messages(client, conv)]
    assert len(said) == 2 and FINDINGS_SUMMARY in said[1]  # told again, now with the result
    # only a failed order: a done one is not started again
    reason = await secretary.retry_order(service, DEV_ADMIN_ID, True, order.id)
    assert reason and len(fake.calls) == 2


@pytest.mark.parametrize("again", ["by the hub", "by the person", "refused"])
async def test_an_order_stopped_while_it_starts_again_stays_stopped(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, again: str
) -> None:
    handed, fake, _ = await _hand_on(client, report=False)
    service = _service(client, fake)
    if again != "by the hub":
        await _fail_current(client, service, handed, "boom")
    start = fake.start
    started: list[uuid.UUID] = []
    canceled: list[uuid.UUID] = []

    async def stopped_then(*args: Any, **more: Any) -> Any:
        task = await start(*args, **more)
        started.append(task.id)
        chain = handed.message.chain_id
        assert chain is not None
        await service.stop_chain(DEV_ADMIN_ID, chain)
        canceled.clear()  # the stop cancels the task it knows: the old one
        if again == "refused":
            raise RuntimeError("no room")
        return task

    async def cancel(_user: uuid.UUID, task_id: uuid.UUID) -> None:
        canceled.append(task_id)

    monkeypatch.setattr(fake, "start", stopped_then)
    monkeypatch.setattr(fake, "cancel", cancel)
    if again == "by the hub":
        await _fail_current(client, service, handed, CONTEXT_FULL_MESSAGE)
    else:
        assert await secretary.retry_order(service, DEV_ADMIN_ID, True, handed.order.id)
    assert len(started) == 1 and canceled == ([] if again == "refused" else started)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "stopped"
    stopped = secretary.STATUS_OF["stopped"]
    assert (await _order(client, handed)).status == stopped


async def test_try_again_is_the_persons_own_order(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client, report=False)
    service = _service(client, fake)
    await _fail_current(client, service, handed, "boom")
    stranger, who = make_user(TEST_DB_URL, "order stranger")
    try:
        await secretary.retry_order(service, stranger, False, handed.order.id)
        raise AssertionError("another person's order was tried again")
    except LookupError:
        pass
    got = client.post(f"/api/orders/{handed.order.id}/retry", headers=who)
    assert got.status_code == 404
    assert len(fake.calls) == 1


def test_the_route_answers_409_for_an_order_that_did_not_fail(client: TestClient) -> None:
    import asyncio

    async def made() -> uuid.UUID:
        handed, _, _ = await _hand_on(client, report=False)
        return handed.order.id

    order_id = asyncio.run(made())
    got = client.post(f"/api/orders/{order_id}/retry", headers=AUTH)
    assert got.status_code == 409, got.text
    assert got.json()["detail"]["code"] == "not_retried"


async def test_two_clicks_at_once_start_one_task(client: TestClient) -> None:
    """Two tabs press "try again" together: the request is claimed under its row's lock, so only
    one new task starts and the other click is told the order no longer failed."""
    import asyncio

    handed, fake, _ = await _hand_on(client, report=False)
    service = _service(client, fake)
    await _fail_current(client, service, handed, "boom")
    reasons = await asyncio.gather(
        secretary.retry_order(service, DEV_ADMIN_ID, True, handed.order.id),
        secretary.retry_order(service, DEV_ADMIN_ID, True, handed.order.id),
    )
    assert sorted(reasons) == ["", "only a failed order can be tried again"]
    assert len(fake.calls) == 2  # the first run and one retry
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "queued"


async def test_a_refused_retry_leaves_the_order_failed(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client, report=False)
    service = _service(client, fake)
    first = await _fail_current(client, service, handed, "boom")
    fake.refuse = "the agent is off"
    reason = await secretary.retry_order(service, DEV_ADMIN_ID, True, handed.order.id)
    assert "refused" in reason
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "failed" and request.task_id == first
    assert (await _order(client, handed)).status == "failed"
