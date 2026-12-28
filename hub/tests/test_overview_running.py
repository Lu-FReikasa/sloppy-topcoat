"""The Overview's second block (#946): what runs now for the person, for what it waits, how it is
stopped, and one line per compute node."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_issue_fixes import ADMIN, GOOD, FakeTools, _issue, _service
from tests.users import make_user
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.akten import TurnFilings
from topcoat_hub.blocks.service import LiveBlockRun
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask, Node, NodeInventory
from topcoat_hub.project_events import Actor
from topcoat_hub.project_runs import RunStore
from topcoat_hub.project_store import ProjectStore


def look(client: TestClient, language: str = "en", who: dict[str, str] = AUTH) -> dict[str, Any]:
    r = client.get("/api/overview/running", params={"language": language}, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


async def task(client: TestClient, prompt: str, status: str = "running", **over: Any) -> AgentTask:
    async with client.app.state.sessionmaker() as db:
        store = AgentStore(db, over.pop("user_id", DEV_ADMIN_ID))
        row = await store.create_task(prompt, None, "gui", **over)
        await store.set_status(row, status)
        await db.refresh(row)
        return row


@pytest.fixture
def gateway(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """What the gateway says it does and holds back, set per test."""
    says = SimpleNamespace(busy=[], pool=[], slots=[])
    real = client.app.state.gateway
    basic = {"kind": "agent", "model": "m", "seconds": 5}
    monkeypatch.setattr(real, "activity", lambda: [{**basic, **b} for b in says.busy])
    monkeypatch.setattr(real, "pool_waiting_jobs", lambda: says.pool)
    monkeypatch.setattr(real, "waiting_jobs", lambda _node: says.slots)
    return says


async def compute_node(client: TestClient, name: str = "node-amd") -> None:
    async with client.app.state.sessionmaker() as db:
        node = Node(
            id=uuid.uuid4(),
            name=name,
            os="linux",
            arch="amd64",
            public_key="k",
            config={"roles": ["gpu"]},
            config_hash="h",
        )
        db.add(node)
        await db.flush()
        models = [{"name": "qwen-30b"}, {"name": "other"}]
        db.add(
            NodeInventory(
                node_id=node.id,
                inventory={"models": models},
                status={"loaded": [{"name": "qwen-30b"}]},
            )
        )
        await db.commit()


async def test_a_task_runs_on_its_machine_and_is_stopped_from_here(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    row = await task(client, "Compare the tariffs", application="research")
    await task(client, "This one ended", "done")
    gateway.busy = [{"node": "node-amd", "task_id": str(row.id)}]
    entry, ended = look(client)["running"]
    assert ended["title"] == "This one ended" and ended["ended"] == "done"
    assert entry["title"] == "Compare the tariffs" and entry["application"] == "research"
    assert entry["nodes"] == ["node-amd"] and entry["reason"] is None and entry["since"]
    assert entry["stop"] == {"kind": "task", "id": str(row.id)}
    r = client.post(f"/api/agent/tasks/{row.id}/cancel", headers=AUTH)
    assert r.status_code == 200, r.text
    # it stands there for a moment more, also while its last request is on its way out
    stopped = next(e for e in look(client)["running"] if e["ref_id"] == str(row.id))
    assert stopped["ended"] == "stopped" and stopped["stop"] is None


async def test_what_waits_says_for_what_and_stands_below_what_works(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    await compute_node(client)
    waits_node = await task(client, "Waits for one machine")
    waits_pool = await task(client, "Waits for any machine")
    queued = await task(client, "Not started", "queued")
    works = await task(client, "Works")
    gateway.busy = [{"node": "node-amd", "task_id": str(works.id)}]
    gateway.slots = [{"place": 0}, {"place": 2, "task_id": str(waits_node.id)}]
    gateway.pool = [{"task_id": str(waits_pool.id), "ahead": 2, "nodes": ["node-amd"]}]
    found = look(client)["running"]
    assert found[0]["ref_id"] == str(works.id)
    reasons = {e["ref_id"]: e["reason"] for e in found}
    assert reasons == {
        str(works.id): None,
        str(waits_node.id): {
            "code": "node",
            "node": "node-amd",
            "ahead": 1,
            "before": "Works",
        },
        # the job ahead of it, which belongs to no task
        "background": {"code": "node", "node": "node-amd", "ahead": 0, "before": "Works"},
        str(waits_pool.id): {"code": "pool", "nodes": ["node-amd"], "ahead": 2},
        str(queued.id): {"code": "machine"},
    }


async def test_a_coordinator_is_one_entry_with_the_machines_of_its_checks(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    head = await task(client, "Check every machine", kind="coordinator")
    checks = [await task(client, "a check", origin="child", parent_id=head.id) for _ in range(2)]
    gateway.busy = [
        {"node": n, "task_id": str(c.id)}
        for n, c in zip(("node-nvidia", "node-amd"), checks, strict=True)
    ]
    [entry] = look(client)["running"]
    assert entry["ref_id"] == str(head.id) and entry["nodes"] == ["node-amd", "node-nvidia"]


async def test_a_task_of_an_akte_names_its_node_and_a_confidential_one_only_the_akte(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    sm = client.app.state.sessionmaker
    store = ProjectStore(sm).with_actor(Actor("person"))
    project = await store.create_project(DEV_ADMIN_ID, title="Heat pump")
    node = await store.create_node(DEV_ADMIN_ID, project.id, title="Compare two pumps", kind="task")
    row = await task(client, "[internal heading] do it", application="research", origin="batch")
    await RunStore(sm, Actor("person")).set_run(
        DEV_ADMIN_ID, node.id, status="in_progress", task_id=row.id
    )
    [entry] = look(client)["running"]
    assert entry["title"] == "Compare two pumps" and entry["akte"]["title"] == "Heat pump"
    assert entry["open"] == {
        "module": "page.project",
        "props": {"project": str(project.id), "node": str(node.id)},
    }
    project = await store.get_project(DEV_ADMIN_ID, project.id)
    await store.set_confidential(DEV_ADMIN_ID, project.id, revision=project.revision, on=True)
    [entry] = look(client, "de")["running"]
    assert entry["title"] == "Arbeit in der vertraulichen Akte Heat pump"
    # the same run also works for an open Akte: the confidential one decides what is told
    other = await store.create_project(DEV_ADMIN_ID, title="Garden")
    again = await store.create_node(DEV_ADMIN_ID, other.id, title="The same pumps", kind="task")
    await RunStore(sm, Actor("person")).set_run(
        DEV_ADMIN_ID, again.id, status="in_progress", task_id=row.id
    )
    [entry] = look(client, "de")["running"]
    assert entry["title"] == "Arbeit in der vertraulichen Akte Heat pump"


async def test_a_task_of_a_filed_turn_names_its_akte_and_a_confidential_one_only_that(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    sm = client.app.state.sessionmaker
    store = ProjectStore(sm).with_actor(Actor("person"))
    project = await store.create_project(DEV_ADMIN_ID, title="Heat pump")
    async with sm() as db:
        chat = (await ChatStore(db, DEV_ADMIN_ID).create_conversation("Pumps")).id
        await db.commit()
    row = await task(client, "Compare two pumps", origin="tasks", conversation_id=chat)
    turns = []
    async with sm() as db:
        for _ in range(2):
            turn = await ChatStore(db, DEV_ADMIN_ID).add_message(
                chat, "assistant", "I'm handing this over", kind="handoff", agent_task_id=row.id
            )
            turns.append(turn.id)
        await db.commit()
    filings = TurnFilings(sm)
    await filings.file(DEV_ADMIN_ID, chat, turns[0], project.id)
    [entry] = look(client)["running"]
    assert entry["title"] == "Compare two pumps"
    assert entry["akte"] == {"id": str(project.id), "title": "Heat pump"}
    assert entry["open"] == {"module": "page.tasks", "props": {"id": str(row.id)}}
    project = await store.get_project(DEV_ADMIN_ID, project.id)
    await store.set_confidential(DEV_ADMIN_ID, project.id, revision=project.revision, on=True)
    [entry] = look(client)["running"]
    assert entry["title"] == "Work in the confidential case Heat pump"
    # another turn of the task, and a node, in an open Akte: the confidential one still decides
    other = await store.create_project(DEV_ADMIN_ID, title="Garden")
    await filings.file(DEV_ADMIN_ID, chat, turns[1], other.id)
    [entry] = look(client)["running"]
    assert entry["title"] == "Work in the confidential case Heat pump"
    node = await store.create_node(DEV_ADMIN_ID, other.id, title="The same pumps", kind="task")
    await RunStore(sm, Actor("person")).set_run(
        DEV_ADMIN_ID, node.id, status="in_progress", task_id=row.id
    )
    [entry] = look(client)["running"]
    assert entry["title"] == "Work in the confidential case Heat pump"
    assert entry["akte"]["id"] == str(project.id)
    assert entry["open"] == {"module": "page.tasks", "props": {"id": str(row.id)}}


async def test_a_run_on_the_page_of_a_confidential_akte_names_only_that(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    store = ProjectStore(client.app.state.sessionmaker).with_actor(Actor("person"))
    project = await store.create_project(DEV_ADMIN_ID, title="Heat pump")
    project = await store.get_project(DEV_ADMIN_ID, project.id)
    await store.set_confidential(DEV_ADMIN_ID, project.id, revision=project.revision, on=True)
    await task(client, "Sum page 4 up", scope={"project": str(project.id)})
    [entry] = look(client)["running"]
    assert entry["title"] == "Work in the confidential case Heat pump"


def program_run(going: Any, step: uuid.UUID, works_for: uuid.UUID | None = None) -> LiveBlockRun:
    return LiveBlockRun(
        uuid.uuid4(), DEV_ADMIN_ID, {"title": "Research report"},
        SimpleNamespace(  # type: ignore[arg-type]
            result=SimpleNamespace(started=1_750_000_000.0),
            ports=SimpleNamespace(task_id=works_for),
        ),
        task=going, function="research_report", inputs={"question": "Which heat pump?"},
        events=[("activity", {"path": "0", "data": {"task_id": str(step)}})],
    )  # fmt: skip


async def test_a_research_is_one_entry_and_its_steps_are_none(
    client: TestClient, gateway: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    step = await task(client, "a part", origin="block")
    going = asyncio.get_running_loop().create_future()
    run = program_run(going, step.id)
    monkeypatch.setitem(client.app.state.blocks._runs, run.run_id, run)
    gateway.busy = [{"node": "node-amd", "task_id": str(step.id)}]
    [entry] = look(client)["running"]
    assert (entry["kind"], entry["title"]) == ("program", "Which heat pump?")
    assert entry["nodes"] == ["node-amd"]
    assert entry["stop"] == {"kind": "program", "id": str(run.run_id)}
    # a program that a task of an Akte stands for is that task's entry
    stands = await task(client, "A thorough research", kind="program")
    run.engine.ports.task_id = stands.id
    monkeypatch.setitem(client.app.state.project_runs._programs, stands.id, run)
    [entry] = look(client)["running"]
    assert entry["ref_id"] == str(stands.id) and entry["nodes"] == ["node-amd"]
    assert entry["stop"] == {"kind": "program", "id": str(run.run_id)}
    # the program ended and its result is checked: a program that check asks belongs to the entry,
    # and there is nothing to stop any more
    going.set_result(None)
    later = await task(client, "a second part", origin="block")
    asked = program_run(asyncio.get_running_loop().create_future(), later.id, stands.id)
    monkeypatch.setitem(client.app.state.blocks._runs, asked.run_id, asked)
    gateway.busy = [{"node": "node-nvidia", "task_id": str(later.id)}]
    [entry] = look(client)["running"]
    assert entry["ref_id"] == str(stands.id) and entry["nodes"] == ["node-nvidia"]
    assert entry["stop"] is None
    asked.task.set_result(None)  # type: ignore[union-attr]


async def test_stopping_a_program_says_that_a_person_did(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run's own end looks the same when the hub goes down; the task it works for must not."""
    run = program_run(asyncio.ensure_future(asyncio.sleep(60)), uuid.uuid4())
    monkeypatch.setitem(client.app.state.blocks._runs, run.run_id, run)
    assert run.stopped is False
    assert await client.app.state.blocks.stop(DEV_ADMIN_ID, run.run_id)
    assert run.stopped and run.finished
    assert look(client)["running"] == []


async def test_a_fix_in_the_workshop_runs_until_its_tests_end(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    fix = await service.create(DEV_ADMIN_ID, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    assert look(client)["running"] == []  # a draft waits for its click, it does not run
    await service._set(fix.id, state="testing")
    [entry] = look(client)["running"]
    assert entry["title"] == f"Test the fix for {issue.number} Fenster springt"
    assert entry["stop"] is None and entry["application"] == "dev"
    await service._set(fix.id, state="waiting")  # in line for the workshop: nothing runs yet
    [entry] = look(client)["running"]
    assert entry["step"]["code"] == "queued" and entry["reason"] == {"code": "machine"}
    await service._set(fix.id, state="draft")
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*service._tasks)
    assert look(client)["running"] == []


def test_the_notes_from_chats_are_one_entry(
    client: TestClient, gateway: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = {"running": 0, "waiting": 3}
    monkeypatch.setattr(client.app.state.digester, "status", lambda _user=None: status)
    [entry] = look(client)["running"]
    assert entry["title"] == "Take notes from 3 chats"
    assert entry["reason"] == {"code": "machine"} and entry["stop"] is None
    status.update(running=1, waiting=0)
    [entry] = look(client, "de")["running"]
    assert entry["title"] == "Notizen aus 1 Chat ziehen" and entry["reason"] is None


async def test_everybody_sees_their_own_work_and_only_an_admin_the_machines(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    await compute_node(client)
    row = await task(client, "Mine")
    gateway.busy = [{"node": "node-amd", "task_id": str(row.id)}]
    [line] = look(client)["machines"]
    assert line["name"] == "node-amd" and line["models"] == ["qwen-30b"] and line["busy"] is True
    _, headers = make_user(TEST_DB_URL, f"m{uuid.uuid4().hex[:6]}")
    assert look(client, who=headers) == {"running": [], "machines": []}
