"""The maintainer's decisions on the #462 review (D131): (a) a read of the screen stores the mark
on the task at once, also for a block program's task; (b) a research job from a marked
conversation runs without the web; (c) project.list marks a run only for projects whose title or
description a marked run wrote."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_agent import finish, tool, use, wait_for
from tests.test_screen_read_mark import _desktop_read
from tests.test_screen_read_results import _call, _mark, _node_with_task, _project
from tests.test_screen_reads import WINDOWS, _start, a_screen_node
from topcoat_hub import screen_reads
from topcoat_hub.models import DEV_ADMIN_ID

OTHER = uuid.uuid4()


def _scope(client: TestClient, task_id: str) -> dict[str, Any]:
    from topcoat_hub.models import AgentTask

    async def work(db: Any) -> dict[str, Any]:
        return (await db.get(AgentTask, uuid.UUID(task_id))).scope or {}

    return _call(client, work)


# --- (a) the mark is stored at the read -----------------------------------------------------------


def test_a_screen_read_stores_the_mark_on_the_task(client: TestClient, connect) -> None:
    a_screen_node(client, connect)
    use(client, tool("tools-alpha", "desktop.windows"), finish("A bank statement is open."))
    t = wait_for(client, _start(client), "done")
    assert _scope(client, t["id"]).get(screen_reads.SCOPE_KEY) is True
    # a run that never read the screen keeps no mark
    use(client, tool("tools-alpha", "docker.ps"), finish("Nothing runs."))
    t = wait_for(client, _start(client), "done")
    assert screen_reads.SCOPE_KEY not in _scope(client, t["id"])


def test_a_block_run_hands_the_mark_to_its_task_at_the_read(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.blocks import service

    class Tools:
        async def available(self, caller: Any) -> list[dict[str, Any]]:
            return [
                {"capability": c, "node": "pc", "node_id": "00000000-0000-0000-0000-000000000001"}
                for c in ("desktop.windows", "docker.ps")
            ]

        async def invoke(
            self, caller: Any, node_id: Any, capability: str, given: Any, **_: Any
        ) -> Any:  # the keywords of ToolService.invoke (offline, …) change nothing here
            return {"ok": True, "output": WINDOWS if capability.startswith("desktop.") else {}}

    class Agents:
        tools = Tools()

        async def _within_application(self, user: Any, app: Any, scope: Any) -> None:
            return None

    monkeypatch.setattr(service.tool_groups, "apply_scope", lambda usable, scope: usable)

    async def task(db: Any) -> uuid.UUID:
        return (await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")).id

    marks: list[bool] = []
    for cap in ("docker.ps", "desktop.windows"):
        task_id = _call(client, task)
        person = SimpleNamespace(uuid=DEV_ADMIN_ID, is_admin=True, via_key=False)
        settings = SimpleNamespace(agent_tools_wait_seconds=60.0)
        ports = service.HubBlockPorts(
            None, Agents(), client.app.state.sessionmaker, settings, person
        )  # type: ignore[arg-type]
        ports.task_id = task_id
        client.portal.call(ports.tool, cap, {}, None, "dev")

        async def look(db: Any, t: uuid.UUID = task_id) -> bool:
            return await screen_reads.task_marked(db, DEV_ADMIN_ID, t)

        marks.append(_call(client, look))
    assert marks == [False, True]


# --- (b) a research job from a marked conversation runs without the web ---------------------------


def test_a_research_job_from_a_marked_conversation_runs_marked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_research_api import _offer

    seen: list[bool] = []
    blocks = client.app.state.blocks
    real = blocks.start_function

    async def start_function(*args: Any, screen_read: bool = False, **kw: Any) -> Any:
        seen.append(screen_read)
        return await real(*args, screen_read=screen_read, **kw)

    monkeypatch.setattr(blocks, "start_function", start_function)
    for marked in (True, False):
        conv = client.post(
            "/api/conversations", headers=AUTH, json={"application": "research"}
        ).json()
        if marked:
            _mark(client, conv["id"])
        offer = _offer(client, conv["id"], "Was steht auf dem Kontoauszug?")
        r = client.post(
            f"/api/conversations/{conv['id']}/research",
            headers=AUTH,
            json={"offer_message_id": offer},
        )
        assert r.status_code == 202, r.text
    assert seen == [True, False]
    # the marked run refuses the web from its first block on
    run = blocks.runs_of(DEV_ADMIN_ID)[-1]
    assert run.engine.ports.screen_read is True


# --- (c) project.list: only titles and descriptions a marked run wrote ----------------------------


def test_project_list_marks_only_for_a_title_a_marked_run_wrote(client: TestClient) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.project_events import Actor
    from topcoat_hub.project_store import ProjectStore

    # a project with a marked result in it, but a title the person wrote
    results_only = _project(client)
    _node_with_task(client, results_only, "task_id", read=True)

    async def reader(db: Any) -> uuid.UUID:
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")
        t.status = "done"
        _desktop_read(db, DEV_ADMIN_ID, t.id)
        return t.id

    task_id = _call(client, reader)
    by_agent = ProjectStore(client.app.state.sessionmaker, Actor("agent", agent_task_id=task_id))
    titled = client.portal.call(
        lambda: by_agent.create_project(DEV_ADMIN_ID, title=f"From the screen {task_id.hex[:6]}")
    ).id

    def listed(*ids: uuid.UUID, user_id: uuid.UUID = DEV_ADMIN_ID) -> bool:
        out = {"projects": [{"id": str(i), "title": "t"} for i in ids]}

        async def work(db: Any) -> bool:
            return await screen_reads.result_marked(db, user_id, "project.list", {}, out)

        return _call(client, work)

    assert not listed(results_only)
    assert listed(results_only, titled)
    assert not listed(titled, user_id=OTHER)
    # reading the marked project's nodes still marks (project.get shows them)

    async def got(db: Any) -> bool:
        return await screen_reads.result_marked(
            db, DEV_ADMIN_ID, "project.get", {"project_id": str(results_only)}, {}
        )

    assert _call(client, got)


def test_the_title_events_are_events_of_the_akte() -> None:
    from topcoat_hub.project_events import KINDS

    assert set(screen_reads.TITLE_EVENTS) <= set(KINDS)


# --- review of PR #472 ----------------------------------------------------------------------------


def _marked_writer(client: TestClient) -> uuid.UUID:
    from topcoat_hub.agent_store import AgentStore

    async def reader(db: Any) -> uuid.UUID:
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")
        t.status = "done"
        _desktop_read(db, DEV_ADMIN_ID, t.id)
        return t.id

    return _call(client, reader)


def _listed(client: TestClient, *ids: uuid.UUID) -> bool:
    out = {"projects": [{"id": str(i), "title": "t"} for i in ids]}

    async def work(db: Any) -> bool:
        return await screen_reads.result_marked(db, DEV_ADMIN_ID, "project.list", {}, out)

    return _call(client, work)


def test_project_list_marks_a_title_a_marked_run_wrote_while_dropping_the_project(
    client: TestClient,
) -> None:
    """An update that drops the project is filed as ``project.archived``, and can change the
    title and description in the same call."""
    from topcoat_hub.project_events import Actor
    from topcoat_hub.project_store import ProjectStore

    pid = _project(client)
    assert not _listed(client, pid)
    by_agent = ProjectStore(
        client.app.state.sessionmaker, Actor("agent", agent_task_id=_marked_writer(client))
    )
    project = client.portal.call(lambda: by_agent.get_project(DEV_ADMIN_ID, pid))
    client.portal.call(
        lambda: by_agent.update_project(
            DEV_ADMIN_ID,
            pid,
            revision=project.revision,
            title=f"From the screen {pid.hex[:6]}",
            status="dropped",
        )
    )
    assert _listed(client, pid)


def test_a_copy_of_a_marked_project_is_marked(client: TestClient) -> None:
    """``project.duplicate`` copies the description and the nodes; the copy's Akte names the one
    who copied, not the run that wrote the text."""
    from topcoat_hub.project_events import Actor
    from topcoat_hub.project_store import ProjectStore
    from topcoat_hub.project_templates import TemplateStore

    by_agent = ProjectStore(
        client.app.state.sessionmaker, Actor("agent", agent_task_id=_marked_writer(client))
    )
    titled = client.portal.call(
        lambda: by_agent.create_project(
            DEV_ADMIN_ID, title=f"Screen {uuid.uuid4().hex[:6]}", description="from the screen"
        )
    ).id
    results_only = _project(client)
    _node_with_task(client, results_only, "task_id", read=True)
    plain = _project(client)
    templates = TemplateStore(client.app.state.sessionmaker)  # the person copies

    def copy(pid: uuid.UUID) -> uuid.UUID:
        title = f"Copy {uuid.uuid4().hex[:6]}"
        return client.portal.call(lambda: templates.duplicate(DEV_ADMIN_ID, pid, title=title))

    copy_of_titled = copy(copy(titled))  # a copy of a copy too
    copy_of_results = copy(results_only)
    copy_of_plain = copy(plain)
    assert _listed(client, copy_of_titled)
    assert not _listed(client, copy_of_plain)

    async def marked(db: Any, pid: uuid.UUID) -> bool:
        return await screen_reads.project_marked(db, DEV_ADMIN_ID, pid)

    assert _call(client, lambda db: marked(db, copy_of_results))
    assert not _call(client, lambda db: marked(db, copy_of_plain))


def test_the_runs_a_project_task_asks_mark_that_task_at_the_read() -> None:
    """The issue run's rounds and probes (``_asker``) are runs of their own: a read of the screen
    in one of them marks the project task whose result their answer goes into."""
    import asyncio

    from topcoat_hub.blocks import builtin
    from topcoat_hub.project_runs import RunService

    ports = SimpleNamespace(task_id=None, screen_read=False)

    class Blocks:
        def programs(self) -> dict[str, dict[str, Any]]:
            return builtin.PROGRAMS

        def start(self, user: Any, program: dict[str, Any], inputs: dict[str, Any]) -> Any:
            async def done() -> None:
                return None

            result = SimpleNamespace(status="ok", vars={"draft": "{}"}, authors={})
            return SimpleNamespace(
                task=asyncio.ensure_future(done()),
                result=result,
                engine=SimpleNamespace(ports=ports),
            )

    svc = object.__new__(RunService)
    svc.blocks = Blocks()

    async def user(_uid: uuid.UUID) -> Any:
        return SimpleNamespace(uuid=_uid, is_admin=True)

    async def unmarked(_uid: uuid.UUID, _pid: uuid.UUID) -> bool:
        return False

    svc._user = user  # type: ignore[method-assign]
    svc._project_marked = unmarked  # type: ignore[method-assign]
    task_id = uuid.uuid4()
    node = SimpleNamespace(
        body="", run={"program": "issue_investigate"}, project_id=uuid.uuid4(), task_id=task_id
    )

    async def go() -> None:
        ask = await svc._asker(uuid.uuid4(), node)  # type: ignore[arg-type]
        await ask("investigate_round", {})

    asyncio.run(go())
    assert ports.task_id == task_id
