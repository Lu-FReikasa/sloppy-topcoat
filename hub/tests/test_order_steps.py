"""What the work card says an order is doing (order_steps.py), and the event that tells the page an
order moved on (order_events.py). Live 2026-12-22: the change of a sheet was ready, and the card
read "works on it" for another 63 seconds."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from tests.test_project_queue import QueueFake
from tests.test_secretary import _conversation, _service
from topcoat_hub import order_events, secretary
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.message_service import MessageService
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask, Order


class FakeGateway:
    """What the gateway works on and what waits, as the test sets it."""

    def __init__(self) -> None:
        self.busy: list[dict[str, Any]] = []
        self.pool: list[dict[str, Any]] = []

    def activity(self) -> list[dict[str, Any]]:
        return [{"seconds": 1, "model": "m", **b} for b in self.busy]

    def pool_waiting_jobs(self) -> list[dict[str, Any]]:
        return self.pool

    def waiting_jobs(self, _node: uuid.UUID) -> list[dict[str, Any]]:
        return []


async def _ordered(client: TestClient, target: str) -> tuple[uuid.UUID, uuid.UUID, MessageService]:
    """An order of a new conversation whose run has started: conversation, run, service."""
    fake = QueueFake(client.app.state.sessionmaker)
    service = _service(client, fake)
    conv = await _conversation(client)
    route = secretary.Route("hand_on", target, "Remove the note", (), False)
    handed = await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, route)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task_id = request.task_id
    assert task_id is not None
    await _set_status(client, task_id, "running")
    await service.on_task_event(DEV_ADMIN_ID, task_id, "started")
    return conv, task_id, service


async def _set_status(client: TestClient, task_id: uuid.UUID, status: str) -> None:
    async with client.app.state.sessionmaker() as db:
        await db.execute(update(AgentTask).where(AgentTask.id == task_id).values(status=status))
        await db.commit()


async def _step(client: TestClient, conv: uuid.UUID, gateway: FakeGateway) -> Any:
    [card] = await secretary.cards(client.app.state.sessionmaker, DEV_ADMIN_ID, conv, "en", gateway)
    return card["step"]


async def test_a_card_follows_the_machine_that_is_woken_and_loads(client: TestClient) -> None:
    conv, task_id, _ = await _ordered(client, "research")
    gateway, tid = FakeGateway(), str(task_id)

    def busy(*kinds: str) -> None:
        gateway.busy = [{"node": "node-nvidia", "kind": k, "task_id": tid} for k in kinds]

    busy("waking")
    assert await _step(client, conv, gateway) == {"code": "waking", "node": "node-nvidia"}
    busy("waking", "load")
    assert await _step(client, conv, gateway) == {"code": "loading", "node": "node-nvidia"}
    busy("load", "agent")
    assert await _step(client, conv, gateway) == {"code": "working", "node": "node-nvidia"}
    # another task's work is not this order's
    gateway.busy = [{"node": "node-nvidia", "kind": "agent", "task_id": str(uuid.uuid4())}]
    gateway.pool = [{"task_id": tid, "nodes": ["node-nvidia"], "ahead": 1}]
    assert await _step(client, conv, gateway) == {"code": "queued", "node": None}
    gateway.pool = []
    assert await _step(client, conv, gateway) == {"code": "working", "node": None}
    await _set_status(client, task_id, "queued")  # held in the hub, on no machine's list
    assert await _step(client, conv, gateway) == {"code": "queued", "node": None}
    await _set_status(client, task_id, "done")  # the run ended and the order never heard of it
    assert await _step(client, conv, gateway) is None


async def test_a_sheet_order_reads_until_it_has_read_and_then_writes(client: TestClient) -> None:
    conv, task_id, service = await _ordered(client, "sheets")
    gateway = FakeGateway()
    gateway.busy = [{"node": "node-nvidia", "kind": "agent", "task_id": str(task_id)}]

    async def read(evidence: str | None) -> None:
        async with client.app.state.sessionmaker() as db:
            store = AgentStore(db, DEV_ADMIN_ID)
            task = await store.get(task_id)
            assert task is not None
            tool = {"node": "sheets", "capability": "sheets.read", "ok": evidence is not None}
            await store.add_step(
                task,
                "observation",
                {"kind": "tool", "text": "", "evidence": evidence, "tool": tool},
            )
            await db.commit()

    assert (await _step(client, conv, gateway))["code"] == "reading"
    await read(None)  # a refused read has read nothing
    assert (await _step(client, conv, gateway))["code"] == "reading"
    await read("E1")
    assert (await _step(client, conv, gateway))["code"] == "writing"
    # an order that is over has no step
    await _set_status(client, task_id, "failed")
    await service.on_task_event(DEV_ADMIN_ID, task_id, "failed")
    assert await _step(client, conv, gateway) is None


async def test_the_page_hears_of_an_order_only_when_the_change_can_be_read(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard: list[dict[str, Any]] = []
    monkeypatch.setattr(order_events, "on_change", heard.append)
    conv, _task, _ = await _ordered(client, "research")
    assert [h["status"] for h in heard] == ["queued", "running"]
    assert {h["conversation_id"] for h in heard} == {str(conv)}
    assert {h["_user"] for h in heard} == {str(DEV_ADMIN_ID)}

    heard.clear()
    async with client.app.state.sessionmaker() as db:
        order = await db.scalar(select(Order).where(Order.conversation_id == conv))
        assert order is not None
        order.topic = "Another topic"  # nothing a card waits for
        await db.commit()
        assert heard == []
        order.status = "done"
        await db.flush()
        assert heard == []  # not before the commit: a page that asks at once must find it
        await db.rollback()
        assert heard == []
        await db.refresh(order)
        order.status = "done"
        await db.commit()
    assert [h["status"] for h in heard] == ["done"]
