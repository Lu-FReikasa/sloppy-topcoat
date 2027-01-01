"""The issue programs start for an administrator only, whichever way a run begins: the task's own
button, an iteration, "it does not work", a batch and the runs it starts later, a follow-up run, a
batch prepared or a version asked for in a chat, a step of a large task."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from tests.conftest import TEST_DB_URL
from tests.users import make_user, share_nodes
from topcoat_hub import project_programs as programs
from topcoat_hub.api import vorhaben as large_tasks
from topcoat_hub.auth import CurrentUser, person_user
from topcoat_hub.blocks.builtin import PROGRAMS
from topcoat_hub.blocks.engine import RunResult
from topcoat_hub.models import AgentTask, ProjectNode, User
from topcoat_hub.project_events import PERSON
from topcoat_hub.project_iterations import IterationStore
from topcoat_hub.project_runs import RunError
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.tools import Caller, ToolError

ISSUE_RUN = {"application": "dev", "program": "issue_investigate", "result": ["Diagnose"]}
ISSUE_BODY = "Die Suche findet nichts.\n\nArt: issue\n"
ROLES = pytest.mark.parametrize("role", ["admin", "user"])


class Blocks:
    """Block programs that start and go on: the names of the started ones."""

    def __init__(self) -> None:
        self.started: list[str] = []

    def programs(self) -> dict[str, dict[str, Any]]:
        return PROGRAMS

    def start(self, user: Any, program: dict[str, Any], inputs: dict[str, Any]) -> Any:
        self.started.append(program["name"])
        return SimpleNamespace(
            result=RunResult(status="running"), task=asyncio.get_running_loop().create_future()
        )


class World:
    """A person of ``role`` with a project, and the hub's run service on programs that go on."""

    def __init__(self, client: TestClient, role: str) -> None:
        self.client, self.role, self.admin = client, role, role == "admin"
        self.user, self.headers = make_user(TEST_DB_URL, f"{role}-{uuid.uuid4().hex[:6]}", role)
        self.sm = client.app.state.sessionmaker  # type: ignore[attr-defined]
        self.store = ProjectStore(self.sm)
        self.runs = client.app.state.project_runs  # type: ignore[attr-defined]
        self.runs.blocks = self.blocks = Blocks()

        async def places(_targets: set[str]) -> int:
            return 1

        self.runs.places = places

    def call(self, fn: Any) -> Any:
        return self.client.portal.call(fn)  # type: ignore[union-attr]

    def project(self, tasks: int = 1, **run: Any) -> tuple[uuid.UUID, list[uuid.UUID]]:
        async def make() -> tuple[uuid.UUID, list[uuid.UUID]]:
            project = await self.store.create_project(
                self.user, title=f"Akte{uuid.uuid4().hex[:6]}"
            )
            nodes = [
                await self.store.create_node(
                    self.user, project.id, kind="task", title=f"Search {i}", body=ISSUE_BODY,
                    fields={"run": {**ISSUE_RUN, **run}},
                )
                for i in range(tasks)
            ]  # fmt: skip
            return project.id, [n.id for n in nodes]

        out: tuple[uuid.UUID, list[uuid.UUID]] = self.call(make)
        return out

    def node(self, node_id: uuid.UUID) -> ProjectNode:
        node: ProjectNode = self.call(lambda: self.store.get_node(self.user, node_id))
        return node

    def set_role(self, role: str) -> None:
        async def change() -> None:
            async with self.sm() as db:
                await db.execute(update(User).where(User.id == self.user).values(role=role))
                await db.commit()

        self.call(change)

    def task_rows(self) -> int:
        async def count() -> int:
            async with self.sm() as db:
                return int(
                    await db.scalar(
                        select(func.count())
                        .select_from(AgentTask)
                        .where(AgentTask.user_id == self.user)
                    )
                )

        out: int = self.call(count)
        return out

    def settled(self, node_id: uuid.UUID, response: Any = None) -> None:
        """The start went through for an administrator; for anybody else nothing has begun."""
        node = self.node(node_id)
        if self.admin:
            assert len(self.blocks.started) == 1 and node.status == "in_progress"
            return
        assert self.blocks.started == [] and self.task_rows() == 0
        assert (node.status, node.next_iteration, node.requirements or []) == ("todo", None, [])
        if response is not None:
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "not_runnable"
            assert "administrator" in response.json()["detail"]["message"]


@pytest.fixture
def world(client: TestClient, role: str) -> World:
    return World(client, role)


@ROLES
@pytest.mark.parametrize("program", programs.ISSUE_PROGRAMS + programs.ISSUE_PARTS)
def test_every_issue_program_asks_for_the_right(world: World, program: str) -> None:
    _, [task] = world.project(program=program)
    if world.admin:
        world.call(lambda: world.runs.may_start(world.user, task))
        return
    with pytest.raises(RunError, match="administrator"):
        world.call(lambda: world.runs.may_start(world.user, task))
    with pytest.raises(RunError, match="administrator"):
        world.call(lambda: world.runs.start_node(world.user, task))
    world.settled(task)


def test_every_program_of_the_hub_is_sorted() -> None:
    """A new built-in program is either named here as anybody's or it is an administrator's."""
    anybody = {
        "research_report", "research_team", "research_team_workers", "theme_design",
        "persona_design", "two_node_check", "wiki_check", "doc_section", "checklist_check",
        "decompose", "find_passages",
    }  # fmt: skip
    entries = {programs.ISSUE_CHECK_PROGRAM, programs.FIX_PROGRAM}  # names without a program
    assert {p for p in PROGRAMS if not programs.admin_only(p)} == anybody
    assert {*programs.ISSUE_PROGRAMS, *programs.ISSUE_PARTS} - entries <= set(PROGRAMS)


@ROLES
def test_the_tasks_own_start(world: World) -> None:
    _, [task] = world.project()
    world.settled(task, world.client.post(f"/api/project/nodes/{task}/run", headers=world.headers))


@ROLES
def test_an_iteration_that_names_the_program(world: World) -> None:
    # the task itself is a free run: the request brings the program
    _, [task] = world.project(program="free")
    body = {"program": "issue_investigate", "feedback": "look at the index", "keep": True}
    r = world.client.post(f"/api/project/nodes/{task}/iterate", headers=world.headers, json=body)
    world.settled(task, r)
    if world.admin:
        assert r.status_code == 201


@ROLES
def test_it_does_not_work(world: World) -> None:
    _, [task] = world.project()
    app: Any = world.client.app
    app.dependency_overrides[person_user] = lambda: CurrentUser(
        id=str(world.user), name="", role=world.role
    )
    r = world.client.post(
        f"/api/project/nodes/{task}/confirm",
        headers=world.headers,
        json={"works": False, "feedback": "still empty"},
    )
    world.settled(task, r)


@ROLES
def test_it_does_not_work_on_the_issue_the_rollout_closed(world: World) -> None:
    """The next fix starts although the issue is done, and the hub does not ask about that roll-out
    again; a start that is refused leaves the question open."""
    _, [task] = world.project()
    app: Any = world.client.app
    app.dependency_overrides[person_user] = lambda: CurrentUser(
        id=str(world.user), name="", role=world.role
    )
    fixes = app.state.fixes

    async def rolled_out() -> uuid.UUID:
        fix = await fixes.create(world.user, task, None, "a fix", [], [])
        await fixes._set(fix.id, state="live", rollout={"build": "b1"})
        await fixes._issue_done(fix)
        made: uuid.UUID = fix.id
        return made

    fix_id = world.call(rolled_out)
    assert world.node(task).status == "done"
    r = world.client.post(
        f"/api/project/nodes/{task}/confirm",
        headers=world.headers,
        json={"works": False, "feedback": "still empty"},
    )
    said = world.call(lambda: fixes.get(world.user, fix_id)).rollout
    if world.admin:
        assert r.status_code == 200, r.text
        assert world.node(task).status == "in_progress"
        assert said == {"build": "b1", "answer": "fails"}
    else:
        assert r.status_code == 409, r.text
        assert world.node(task).status == "done" and said == {"build": "b1"}


@ROLES
def test_a_batch_and_the_check_of_the_open_issues(world: World) -> None:
    project, [task] = world.project()
    batches = f"/api/project/projects/{project}/batches"
    for path, body in (
        (batches, {"node_ids": [str(task)], "max_runs": 1}),
        ("/api/project/issues/check-open", {"project_id": str(project)}),
    ):
        r = world.client.post(path, headers=world.headers, json=body)
        world.settled(task, r)
        if world.admin:
            return
    assert world.client.get(batches, headers=world.headers).json()["batches"] == []


@ROLES
def test_a_batch_that_goes_on_after_a_restart(world: World) -> None:
    """The role counts at each start, not only when the batch was approved."""
    world.set_role("admin")
    project, tasks = world.project(tasks=2)
    batch = world.call(lambda: world.runs.create_batch(world.user, project, tasks, 4))
    assert world.blocks.started == ["issue_investigate"]  # one place: the second task waits
    world.set_role(world.role)

    async def restart() -> None:
        world.runs._programs.clear()  # the runs of a process that is gone
        await world.runs.settle_cut_runs()
        await world.runs.kick_all()  # a node connects

    world.call(restart)
    [row] = [
        b for b in world.call(lambda: world.runs.batches(world.user, project)) if b.id == batch.id
    ]
    if world.admin:
        assert len(world.blocks.started) == 2 and row.status == "active"
        return
    assert len(world.blocks.started) == 1
    assert row.status == "stopped" and "administrator" in row.stop_reason
    assert [world.node(t).status for t in tasks] == ["todo", "todo"]


@ROLES
@pytest.mark.parametrize(
    "how",
    [
        {"retry": True},
        {"iterate": True, "program": "issue_steps"},
        {"iterate": True, "program": "issue_repair"},
    ],
)
def test_a_follow_up_run(world: World, how: dict[str, Any], monkeypatch: Any) -> None:
    """The run again, the next draft and the repair of a red one start through start_node."""
    _, [task] = world.project()

    async def started(user: CurrentUser, node: Any, name: str, *_a: Any, **_k: Any) -> Any:
        reached.append(name)
        raise RunError("far enough")

    reached: list[str] = []
    monkeypatch.setattr(world.runs, "_start_program", started)
    with pytest.raises(RunError, match="far enough" if world.admin else "administrator"):
        world.call(lambda: world.runs.start_node(world.user, task, **how))
    assert reached == ([how.get("program", "issue_investigate")] if world.admin else [])


@ROLES
def test_a_batch_prepared_in_a_chat(world: World) -> None:
    project, [task] = world.project()
    tools = world.client.app.state.project_tools  # type: ignore[attr-defined]
    args = {"project_id": str(project), "node_ids": [str(task)], "max_runs": 1}

    def prepare(caller: Caller) -> Any:
        return world.call(lambda: tools._batch(world.store, caller, args))

    agent = Caller(world.user, False, "agent", application="project", stage_writes=True)
    click = Caller(world.user, world.admin, "gui")
    if world.admin:
        assert prepare(agent)["staged"] and world.blocks.started == []
        assert prepare(click)["started"]
    else:
        for caller in (agent, click):
            with pytest.raises(ToolError, match="administrator"):
                prepare(caller)
    world.settled(task)


@ROLES
def test_the_next_version_asked_for_in_a_chat(world: World, connect: Any) -> None:
    from tests.fakenode import online_node
    from tests.test_chat import new_conv, use_model
    from tests.test_chat_tools import ask_with

    online_node(world.client, connect, "node-a", loaded=["small"])
    share_nodes(TEST_DB_URL, world.user)
    use_model(world.client)
    project, [task] = world.project()

    async def result() -> str:
        report = await world.store.create_node(
            world.user, project, kind="report", report_kind="document", title="Ergebnis",
            body="v1", parent_id=task,
        )  # fmt: skip
        await IterationStore(world.sm, PERSON).file(world.user, task, report.id)
        return str((await world.store.get_project(world.user, project)).title)

    title = world.call(result)
    conv = new_conv(world.client, world.headers, application="project")
    text = f"Bitte mach in {title} eine v2 aus 1.1, sie soll kürzer sein"
    status, events, _ = ask_with(world.client, conv, text, who=world.headers)
    assert status == 200 and events[-1][0] == "done", events
    cards = [d["message"]["report"] for e, d in events if e == "report"]
    answer = events[-1][1]["message"]["content"]
    if world.admin:
        assert cards[0]["iterate"]["task_id"] == str(task)
    else:
        assert cards == [] and "nur für Admins" in answer


@ROLES
def test_the_answer_to_a_filed_issue_names_only_what_the_person_can_do(role: str) -> None:
    from topcoat_hub import project_issues as issues

    task: Any = SimpleNamespace(number="2.1", title="Search", body="")
    for language, button in (("de", "Issue prüfen"), ("en", "Check issue")):
        text = issues.filed_answer(language, task, "Topcoat", [], role == "admin")
        assert (button in text) == (role == "admin")
        assert ("only" in text or "nur für Admins" in text) == (role == "user")


@pytest.mark.asyncio
async def test_a_step_of_a_large_task_says_why_it_did_not_start(monkeypatch: Any) -> None:
    async def tick(*_a: Any) -> None:
        raise RunError("a run of this task is already active")

    async def get_node(*_a: Any) -> Any:
        return SimpleNamespace()

    coord = SimpleNamespace(store=SimpleNamespace(get_node=get_node), tick=tick)
    monkeypatch.setattr(large_tasks, "coordinator", lambda _r: coord)
    monkeypatch.setattr(large_tasks, "_ports", lambda *_a: (None, None, None))
    user = CurrentUser(id=str(uuid.uuid4()), name="", role="admin")
    request: Any = SimpleNamespace()
    with pytest.raises(HTTPException) as refused:
        await large_tasks.tick_large_task(uuid.uuid4(), request, user)
    assert refused.value.status_code == 409
