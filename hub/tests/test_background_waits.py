"""A batch run whose only node is asleep waits for it and wakes nothing (#948)."""

import asyncio
import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually
from tests.test_agent import ScriptedModel, finish, task, use, wait_for
from tests.test_tools import tools_node
from tests.test_wake_on_demand import WakeThat, _asleep
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.auth import CurrentUser
from topcoat_hub.gateway import asked_by_person
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask
from topcoat_hub.node_policy import AppRow, NodePolicy
from topcoat_hub.project_store import ProjectStore

USER = CurrentUser(id=str(DEV_ADMIN_ID), name="dev-admin", role="admin")


@pytest.fixture
def night(client: TestClient, connect: Any) -> tuple[str, str, ScriptedModel]:
    """A tool node is up; node-a, the only node with the model ``big``, sleeps."""
    tools_node(client, connect, "vm-docker")
    node_id, key = _asleep(client, connect, timeout=20)
    client.app.state.gateway.set_policy(
        NodePolicy(house={"node-a": "big"}, applications={"dev": AppRow(nodes=("node-a",))})
    )
    client.app.state.wake = WakeThat()
    client.app.state.agents.node_poll_seconds = 0.05
    return node_id, key, use(client, finish("done"))


def _start(client: TestClient, model: str | None = "big@node-a", by_person: bool = False) -> str:
    async def go() -> uuid.UUID:
        kwargs = {"origin": "batch", "application": "dev"}
        if by_person:
            with asked_by_person():
                return (await client.app.state.agents.start(USER, "look", model, **kwargs)).id
        return (await client.app.state.agents.start(USER, "look", model, **kwargs)).id

    return str(client.portal.call(go))


def _parked(client: TestClient, task_id: str) -> None:
    def waits() -> None:
        assert uuid.UUID(task_id) in client.app.state.agents._parked

    eventually(waits)


@pytest.mark.parametrize("model", ["big@node-a", None])
def test_it_stays_queued_and_runs_once_the_node_connects(
    client: TestClient, connect: Any, night: Any, model: str | None
) -> None:
    """With the model named, and with the node read from the row of the application."""
    node_id, key, scripted = night
    task_id = _start(client, model)
    _parked(client, task_id)
    client.portal.call(asyncio.sleep, 0.3)  # several looks later
    t = task(client, task_id)
    assert (t["status"], t["error"], t["step_count"]) == ("queued", None, 0)
    assert scripted.calls == [] and client.app.state.wake.sent == []

    node = connect(node_id, key)
    node.handshake()
    node.loaded = [{"name": "big", "vram_used_mb": 4000}]
    node.serve()
    node.heartbeat()
    wait_for(client, task_id, "done")
    assert scripted.calls
    assert client.app.state.wake.sent == []
    assert client.app.state.agents._parked == {}


def test_a_waiting_run_takes_no_place_and_can_be_stopped(client: TestClient, night: Any) -> None:
    client.app.state.agents.settings.agent_max_active_per_user = 1
    first = _start(client)
    _parked(client, first)
    second = _start(client)  # refused with too_many_tasks if the first one counted
    _parked(client, second)
    for task_id in (first, second):
        assert client.post(f"/api/agent/tasks/{task_id}/cancel", headers=AUTH).status_code == 200
        assert task(client, task_id)["status"] == "canceled"
    assert client.app.state.agents._parked == {}


def test_it_starts_at_the_deadline_although_the_node_sleeps(client: TestClient, night: Any) -> None:
    client.app.state.agents.settings.background_node_wait_seconds = 0.2
    # the scripted model stands for the gateway: what counts is that the run was let go
    wait_for(client, _start(client), "done")
    assert client.app.state.wake.sent == []


def test_what_the_person_started_does_not_wait(client: TestClient, night: Any) -> None:
    """It may wake its node, so its first request does that instead (gateway, #947)."""
    wait_for(client, _start(client, by_person=True), "done")


def test_a_node_that_is_on_but_busy_is_no_sleeping_node(client: TestClient, connect: Any) -> None:
    """Such a refusal keeps its own wait (gateway_pinned_wait_seconds, #263)."""
    from tests.fakenode import online_node

    node = online_node(client, connect, "node-b", loaded=["big"])
    gateway = client.app.state.gateway
    assert client.portal.call(gateway.offline_nodes, "big@node-b") == []
    node.close()

    def off() -> None:
        assert client.portal.call(gateway.offline_nodes, "big@node-b") == ["node-b"]

    eventually(off)
    # a model no node has is no reason to wait either
    assert client.portal.call(gateway.offline_nodes, "nothing") == []


def _connect(connect: Any, node_id: str, key: str) -> None:
    node = connect(node_id, key)
    node.handshake()
    node.loaded = [{"name": "big", "vram_used_mb": 4000}]
    node.serve()
    node.heartbeat()


def test_two_runs_that_wait_for_the_same_node_both_run(
    client: TestClient, connect: Any, night: Any
) -> None:
    node_id, key, scripted = night
    scripted.replies.append(finish("done"))
    both = [_start(client), _start(client)]
    for task_id in both:
        _parked(client, task_id)
    _connect(connect, node_id, key)
    for task_id in both:
        wait_for(client, task_id, "done")
    assert client.app.state.agents._parked == {}


def test_a_failed_look_or_a_pause_does_not_end_the_wait(
    client: TestClient, connect: Any, night: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hours of looks: one lost database connection must not fail the run, and an admin's pause of
    background work must not let it go into the refusal."""
    node_id, key, scripted = night
    gateway = client.app.state.gateway
    task_id = _start(client)
    _parked(client, task_id)

    looks: list[int] = []

    async def broken(*args: Any) -> list[str]:
        looks.append(1)
        raise OSError("the database is away")

    with monkeypatch.context() as m:
        m.setattr(gateway.resolver, "sleeping_for", broken)
        eventually(lambda: _at_least(looks, 2))
    policy = gateway.policy
    paused = dataclasses.replace(policy, paused_until=datetime.now(UTC) + timedelta(hours=1))
    gateway.set_policy(paused)
    client.portal.call(asyncio.sleep, 0.3)
    assert task(client, task_id)["status"] == "queued" and scripted.calls == []
    _parked(client, task_id)

    gateway.set_policy(policy)
    _connect(connect, node_id, key)
    wait_for(client, task_id, "done")


def _at_least(seen: list[int], n: int) -> None:
    assert len(seen) >= n


def test_after_a_hub_restart_a_cut_run_waits_as_queued(client: TestClient, night: Any) -> None:
    """The restart cut it while it ran: it waits for its node again and does not show "running"."""
    agents = client.app.state.agents
    task_id = _start(client)
    _parked(client, task_id)

    async def restart() -> int:
        await agents.shutdown()
        assert agents._parked == {}
        async with agents.sessionmaker() as db:
            row = await db.get(AgentTask, uuid.UUID(task_id))
            assert row is not None and row.status == "queued"  # a shutdown ends no wait
            row.status = "running"
            await db.commit()
        return await agents.recover()

    assert client.portal.call(restart) == 1
    _parked(client, task_id)
    eventually(lambda: _is(client, task_id, "queued"))


def _is(client: TestClient, task_id: str, status: str) -> None:
    assert task(client, task_id)["status"] == status


def test_without_a_row_it_waits_for_any_node_with_a_model(client: TestClient, night: Any) -> None:
    client.app.state.gateway.set_policy(NodePolicy())
    task_id = _start(client, None)
    _parked(client, task_id)


def test_stopping_the_batch_calls_a_waiting_run_off(client: TestClient, night: Any) -> None:
    """The person's stop: a run that has not begun must not start hours later (#948)."""
    runs = client.app.state.project_runs

    async def one(targets: set[str]) -> int:
        return 1

    runs.places = one
    store = ProjectStore(client.app.state.sessionmaker)

    async def begin() -> tuple[uuid.UUID, uuid.UUID, str]:
        project = await store.create_project(DEV_ADMIN_ID, title="Night")
        node = await store.create_node(
            DEV_ADMIN_ID,
            project.id,
            kind="task",
            title="Read it",
            body="- [ ] a",
            fields={"run": {"application": "dev", "result": ["Befund"], "program": "free"}},
        )
        batch = await runs.create_batch(DEV_ADMIN_ID, project.id, [node.id], max_runs=3)
        started = await store.get_node(DEV_ADMIN_ID, node.id)
        assert started.status == "in_progress"
        return batch.id, node.id, str(started.task_id)

    batch_id, project_node, task_id = client.portal.call(begin)
    _parked(client, task_id)
    client.portal.call(runs.stop_batch, DEV_ADMIN_ID, batch_id)
    assert task(client, task_id)["status"] == "canceled"
    after = client.portal.call(store.get_node, DEV_ADMIN_ID, project_node)
    assert (after.status, after.task_id) == ("todo", None)


def test_a_waiting_run_does_not_count_as_active(client: TestClient, night: Any) -> None:
    client.app.state.agents.settings.agent_max_active_per_user = 1
    _parked(client, _start(client))

    async def active() -> int:
        agents = client.app.state.agents
        async with agents.sessionmaker() as db:
            return await agents.active(AgentStore(db, DEV_ADMIN_ID), DEV_ADMIN_ID)

    assert client.portal.call(active) == 0
