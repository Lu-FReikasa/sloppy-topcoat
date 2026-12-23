"""A node comes online: tasks that stopped for lack of one go on (docs/PLATFORM.md, section 4)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub import inbox
from topcoat_hub.agent_service import AgentError
from topcoat_hub.akten import TurnFilings
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask, Project, ProjectNode
from topcoat_hub.project_events import Actor
from topcoat_hub.project_messages import RETRIED_KEY
from topcoat_hub.project_runs import RunStore
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.resume_stuck import StuckTaskResumer


class StubAgents:
    """Stands in for the agent service: records who continued what, refuses what it is told to."""

    def __init__(self) -> None:
        self.resumed: list[tuple[str, uuid.UUID]] = []
        self.refuse: dict[uuid.UUID, str] = {}

    async def resume(self, user: Any, task_id: uuid.UUID) -> None:
        if task_id in self.refuse:
            raise AgentError(
                429 if self.refuse[task_id] == "too_many_tasks" else 409, self.refuse[task_id], "no"
            )
        self.resumed.append((user.id, task_id))


def task(
    title: str,
    *,
    user: uuid.UUID = DEV_ADMIN_ID,
    status: str = "failed",
    reason: str | None = "no_tools",
    hours_ago: float = 1,
    runs: int = 1,
) -> uuid.UUID:
    engine = create_engine(TEST_DB_URL)
    with Session(engine) as s:
        row = AgentTask(
            user_id=user,
            prompt=title,
            title=title,
            status=status,
            stop_reason=reason,
            runs=runs,
            finished_at=datetime.now(UTC) - timedelta(hours=hours_ago),
        )
        s.add(row)
        s.commit()
        task_id = row.id
    engine.dispose()
    return task_id


def resumer(client: TestClient, agents: StubAgents) -> StuckTaskResumer:
    state = client.app.state
    settings = state.settings
    settings.resume_stuck_enabled = True
    settings.resume_stuck_max = 5
    return StuckTaskResumer(state.bus, state.sessionmaker, agents, settings)  # type: ignore[arg-type]


def online(node: str, state: str = "available", name: str = "node-a") -> tuple[str, dict[str, Any]]:
    return "node_updated", {"id": node, "state": state, "name": name}


def test_only_the_change_to_online_counts(client: TestClient) -> None:
    r = resumer(client, StubAgents())
    assert r.came_online(*online("n1")) == "n1"  # first seen since the hub started: it came online
    assert r.came_online(*online("n1")) is None  # an update of a node that stays online
    assert r.came_online(*online("n1", "busy")) is None
    assert r.came_online(*online("n1", "offline")) is None
    assert r.came_online(*online("n1")) == "n1"  # offline, then online again
    assert r.came_online("node_event", {"id": "n1", "state": "available"}) is None
    assert r.came_online(*online("n2", "offline")) is None
    assert r.came_online("node_updated", {"state": "available"}) is None


def test_tasks_that_stopped_for_lack_of_a_node_go_on(client: TestClient) -> None:
    a = task("check the containers", reason="no_tools")
    b = task("look at the journal", reason="tools_missing")
    task("a task that failed for another reason", reason="time_budget")
    task("a task that is done", status="done", reason=None)
    task("too old", hours_ago=200)
    task("tried often enough", runs=3)
    agents = StubAgents()
    r = resumer(client, agents)
    assert client.portal.call(r.handle, *online("n1")) == 2
    assert {t for _, t in agents.resumed} == {a, b}
    assert {u for u, _ in agents.resumed} == {str(DEV_ADMIN_ID)}


def test_the_inbox_says_what_continues(client: TestClient) -> None:
    task("check the containers")
    r = resumer(client, StubAgents())
    client.portal.call(r.handle, *online("n1", name="node-tools"))
    items = client.get("/api/inbox", headers=AUTH).json()["items"]
    # the stub continues nothing, so the failed task still stands beside the note
    (item,) = [i for i in items if i["kind"] == "tasks_resumed"]
    assert item["application"] == "admin"
    assert item["urgent"] is False
    assert "node-tools" in item["title"] and "check the containers" in item["summary"]


def test_a_few_at_a_time_and_none_when_the_person_has_too_many_running(client: TestClient) -> None:
    ids = [task(f"task {i}", hours_ago=10 - i) for i in range(4)]
    agents = StubAgents()
    r = resumer(client, agents)
    client.app.state.settings.resume_stuck_max = 2
    assert client.portal.call(r.handle, *online("n1")) == 2
    assert [t for _, t in agents.resumed] == ids[:2]  # the oldest first

    again = StubAgents()
    again.refuse = {ids[0]: "too_many_tasks"}
    r2 = resumer(client, again)
    client.app.state.settings.resume_stuck_max = 5
    assert client.portal.call(r2.handle, *online("n9")) == 0  # the person's limit: nothing more


def test_a_task_that_cannot_be_continued_does_not_stop_the_others(client: TestClient) -> None:
    first = task("gone", hours_ago=5)
    second = task("fine", hours_ago=1)
    agents = StubAgents()
    agents.refuse = {first: "not_resumable"}
    r = resumer(client, agents)
    assert client.portal.call(r.handle, *online("n1")) == 1
    assert [t for _, t in agents.resumed] == [second]


def test_every_person_gets_their_own_tasks_continued_and_their_own_note(
    client: TestClient, clean_db: str
) -> None:
    other_id, other = make_user(clean_db, "user-b")
    mine = task("mine")
    theirs = task("theirs", user=other_id)
    agents = StubAgents()
    r = resumer(client, agents)
    assert client.portal.call(r.handle, *online("n1")) == 2
    by_user = {u: t for u, t in agents.resumed}
    assert by_user == {str(DEV_ADMIN_ID): mine, str(other_id): theirs}
    assert "theirs" not in client.get("/api/inbox", headers=AUTH).json()["items"][0]["summary"]
    assert "mine" not in client.get("/api/inbox", headers=other).json()["items"][0]["summary"]


def test_switched_off_it_does_nothing(client: TestClient) -> None:
    task("check")
    agents = StubAgents()
    r = resumer(client, agents)
    client.app.state.settings.resume_stuck_enabled = False
    assert client.portal.call(r.handle, *online("n1")) == 0
    assert agents.resumed == []


async def test_the_note_names_a_confidential_akte_and_nothing_of_it(client: TestClient) -> None:
    """Whatever ties the task to the Akte: a node, its page, or the turn that handed it on."""
    sm = client.app.state.sessionmaker
    store = ProjectStore(sm).with_actor(Actor("person"))
    project = await store.create_project(DEV_ADMIN_ID, title="Doctor")
    of_node, of_page, of_turn = (task(f"blood test {i}") for i in range(3))
    task("check the containers")
    node = await store.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Blood")
    async with sm() as db:
        (await db.get(Project, project.id)).confidential = True
        (await db.get(ProjectNode, node.id)).task_id = of_node
        (await db.get(AgentTask, of_page)).scope = {"project": str(project.id)}
        chats = ChatStore(db, DEV_ADMIN_ID)
        chat = (await chats.create_conversation("Blood", application="chat")).id
        (await db.get(AgentTask, of_turn)).conversation_id = chat
        turn = await chats.add_message(
            chat, "assistant", "Handed on", kind="handoff", agent_task_id=of_turn
        )
        turn_id = turn.id
        await db.commit()
    await TurnFilings(sm).file(DEV_ADMIN_ID, chat, turn_id, project.id)
    assert await resumer(client, StubAgents()).handle(*online("n1")) == 4
    items = client.get("/api/inbox", headers=AUTH).json()["items"]
    (item,) = [i for i in items if i["kind"] == "tasks_resumed"]
    assert sorted(item["summary"].split("; ")) == ["Doctor"] * 3 + ["check the containers"]


async def test_the_note_tells_an_earlier_try_with_its_akte(client: TestClient) -> None:
    """A node and a message name their last try; one before it may be the one that goes on."""
    sm = client.app.state.sessionmaker
    store = ProjectStore(sm).with_actor(Actor("person"))
    project = await store.create_project(DEV_ADMIN_ID, title="Doctor")
    node = await store.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Blood")
    order = await store.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Order")
    first, again, of_order = (task(f"blood test {i}") for i in range(3))
    runs = RunStore(sm, Actor("person"))
    for run in (first, again):
        await runs.set_run(DEV_ADMIN_ID, node.id, status="in_progress", task_id=run)
    async with sm() as db:
        (await db.get(Project, project.id)).confidential = True
        (await db.get(AgentTask, first)).origin = "batch"
        request = "[request from assistant in the project Doctor]\n\nblood test"
        (await db.get(AgentTask, of_order)).prompt = request
        (await db.get(ProjectNode, order.id)).stats = {RETRIED_KEY: {"manual": [str(of_order)]}}
        await db.commit()
    assert await resumer(client, StubAgents()).handle(*online("n1")) == 3
    items = client.get("/api/inbox", headers=AUTH).json()["items"]
    (item,) = [i for i in items if i["kind"] == "tasks_resumed"]
    assert item["summary"] == "Doctor; Doctor; Doctor"


async def test_the_note_follows_an_akte_made_confidential_later(client: TestClient) -> None:
    sm = client.app.state.sessionmaker
    store = ProjectStore(sm).with_actor(Actor("person"))
    project = await store.create_project(DEV_ADMIN_ID, title="Doctor")
    of_page = task("blood test", hours_ago=2)
    task("check the containers")
    async with sm() as db:
        (await db.get(AgentTask, of_page)).scope = {"project": str(project.id)}
        await db.commit()
    assert await resumer(client, StubAgents()).handle(*online("n1")) == 2

    def note() -> str:
        items = client.get("/api/inbox", headers=AUTH).json()["items"]
        (item,) = [i for i in items if i["kind"] == "tasks_resumed"]
        assert ("blood" in str(item["ref"])) == ("blood" in item["summary"])
        return str(item["summary"])

    assert note() == "blood test; check the containers"
    assert not await inbox.sync(sm, DEV_ADMIN_ID)
    project = await store.get_project(DEV_ADMIN_ID, project.id)
    await store.set_confidential(DEV_ADMIN_ID, project.id, revision=project.revision, on=True)
    assert note() == "Doctor; check the containers"
    assert not await inbox.sync(sm, DEV_ADMIN_ID)  # nothing is left to change
    for on, told in ((False, "blood test"), (True, "Doctor")):  # open again, and closed again
        project = await store.get_project(DEV_ADMIN_ID, project.id)
        await store.set_confidential(DEV_ADMIN_ID, project.id, revision=project.revision, on=on)
        assert note() == f"{told}; check the containers"
        assert not await inbox.sync(sm, DEV_ADMIN_ID)
    # once the Akte is deleted for good nothing says that the task belonged to it: still not told
    await store.trash_project(DEV_ADMIN_ID, project.id)
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Doctor")
    assert note() == "Doctor; check the containers"


async def test_the_note_keeps_the_akte_of_a_deleted_chat(client: TestClient) -> None:
    sm = client.app.state.sessionmaker
    store = ProjectStore(sm).with_actor(Actor("person"))
    project = await store.create_project(DEV_ADMIN_ID, title="Doctor")
    of_turn = task("blood test")
    async with sm() as db:
        chats = ChatStore(db, DEV_ADMIN_ID)
        chat = (await chats.create_conversation("Blood", application="chat")).id
        (await db.get(AgentTask, of_turn)).conversation_id = chat
        turn = await chats.add_message(
            chat, "assistant", "Handed on", kind="handoff", agent_task_id=of_turn
        )
        turn_id = turn.id
        await db.commit()
    await TurnFilings(sm).file(DEV_ADMIN_ID, chat, turn_id, project.id)
    assert await resumer(client, StubAgents()).handle(*online("n1")) == 1
    assert client.delete(f"/api/conversations/{chat}", headers=AUTH).status_code == 204
    project = await store.get_project(DEV_ADMIN_ID, project.id)
    await store.set_confidential(DEV_ADMIN_ID, project.id, revision=project.revision, on=True)
    items = client.get("/api/inbox", headers=AUTH).json()["items"]
    (item,) = [i for i in items if i["kind"] == "tasks_resumed"]
    assert item["summary"] == "Doctor" and "blood" not in str(item)
    assert not await inbox.sync(sm, DEV_ADMIN_ID)
