"""The screen-read mark at read time (D131, #461): a run that reads a stored result with screen
text through a hub tool (a node of a marked project, a knowledge file of a marked report) is
marked from then on, before its next capability call."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.test_agent import finish, tool, use, wait_for
from tests.test_screen_read_mark import _desktop_read
from tests.test_screen_read_results import _call, _node_with_task, _project, _report
from tests.test_screen_reads import _refused, _start, a_screen_node
from topcoat_hub import screen_reads
from topcoat_hub.models import DEV_ADMIN_ID

OTHER = uuid.uuid4()


def _a_node(client: TestClient, project_id: uuid.UUID) -> uuid.UUID:
    from topcoat_hub.project_store import ProjectStore

    store = ProjectStore(client.app.state.sessionmaker)
    return client.portal.call(
        lambda: store.create_node(DEV_ADMIN_ID, project_id, kind="task", title="read me")
    ).id


def _marked(
    client: TestClient, capability: str, call_input: Any, output: Any, user_id=DEV_ADMIN_ID
) -> bool:
    async def work(db: Any) -> bool:
        return await screen_reads.result_marked(db, user_id, capability, call_input, output)

    return _call(client, work)


def test_a_project_result_of_a_marked_project_is_marked(client: TestClient) -> None:
    marked = _project(client)
    _node_with_task(client, marked, "task_id", read=True)
    node = _a_node(client, marked)
    plain = _project(client)
    _node_with_task(client, plain, "task_id", read=False)
    plain_node = _a_node(client, plain)

    view = {"id": str(node), "project_id": str(marked), "body": "text"}
    plain_view = {"id": str(plain_node), "project_id": str(plain), "body": "text"}
    assert _marked(client, "project.node.get", {"node_id": str(node)}, view)
    # a list that shows a marked project among others
    listing = {"projects": [{"id": str(plain)}, {"id": str(marked)}]}
    assert _marked(client, "project.list", {}, listing)
    # only the call's input names it (a node id)
    assert _marked(client, "project.node.history", {"node_id": str(node)}, {"versions": []})
    assert not _marked(client, "project.node.get", {"node_id": str(plain_node)}, plain_view)
    # another person's view of the ids finds nothing
    assert not _marked(client, "project.node.get", {"node_id": str(node)}, view, OTHER)
    # other capabilities are not looked at
    assert not _marked(client, "kuma.monitors", {"project_id": str(marked)}, view)


def test_a_knowledge_file_of_a_marked_report_or_project_is_marked(client: TestClient) -> None:
    from topcoat_hub.agent_store import AgentStore

    async def reader(db: Any) -> uuid.UUID:
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")
        t.status = "done"
        _desktop_read(db, DEV_ADMIN_ID, t.id)
        return t.id

    marked_report = _report(client, task_id=_call(client, reader))
    plain_report = _report(client)
    marked_project = _project(client)
    _node_with_task(client, marked_project, "task_id", read=True)

    def hit(name: str) -> dict[str, Any]:
        return {"hits": [{"source": "Berichte", "path": name, "text": "..."}]}

    assert _marked(client, "knowledge.search", {}, hit(f"report-{str(marked_report)[:8]}-x.md"))
    assert not _marked(client, "knowledge.search", {}, hit(f"report-{str(plain_report)[:8]}-x.md"))
    assert _marked(
        client, "knowledge.read", {}, f"project-{str(marked_project)[:8]}-3-result.md\n..."
    )
    assert not _marked(
        client, "knowledge.search", {}, hit(f"report-{str(marked_report)[:8]}-x.md"), OTHER
    )


def _task_marked(client: TestClient, task_id: str) -> bool:
    async def work(db: Any) -> bool:
        return await screen_reads.task_marked(db, DEV_ADMIN_ID, uuid.UUID(task_id))

    return _call(client, work)


def test_a_project_run_that_reads_a_marked_projects_node_keeps_the_mark(
    client: TestClient, connect
) -> None:
    """The project agent (the planner, the inbox sorter) reads a node with project.node.get: its
    task keeps the mark, so its answer, its coordinator and its other checks carry it."""
    a_screen_node(client, connect)
    marked = _project(client)
    _node_with_task(client, marked, "task_id", read=True)
    node = _a_node(client, marked)
    use(
        client,
        tool("project", "project.node.get", node_id=str(node)),
        finish("Read the node."),
    )
    t = wait_for(client, _start(client, application="project"), "done")
    assert _task_marked(client, t["id"])
    plain = _project(client)
    plain_node = _a_node(client, plain)
    use(
        client,
        tool("project", "project.node.get", node_id=str(plain_node)),
        finish("Read the node."),
    )
    t = wait_for(client, _start(client, application="project"), "done")
    assert not _task_marked(client, t["id"])


def test_a_run_that_reads_a_marked_report_asks_the_web_nothing(client: TestClient, connect) -> None:
    """A released report is a file of the knowledge source "Berichte" (report_knowledge); one
    filed by a run that read the screen marks the run that finds it with knowledge.search."""
    from topcoat_hub.agent_store import AgentStore

    async def reader(db: Any) -> uuid.UUID:
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")
        t.status = "done"
        _desktop_read(db, DEV_ADMIN_ID, t.id)
        return t.id

    marked = _report(client, task_id=_call(client, reader))
    name = f"report-{str(marked)[:8]}-screen.md"
    knowledge = client.app.state.knowledge
    client.portal.call(
        lambda: knowledge.put_upload(
            DEV_ADMIN_ID, None, "Berichte", "private", name,
            "# Bank statement\n\nThe balance of the savings account was read from the screen.",
        )
    )  # fmt: skip
    _, net = a_screen_node(client, connect)
    use(
        client,
        tool("knowledge", "knowledge.search", query="savings account balance"),
        tool("tools-alpha", "web.search", query="what the report says"),
        finish("Answered from the report."),
    )
    t = wait_for(client, _start(client), "done")
    obs = [s["data"] for s in t["steps"] if s["kind"] == "observation"]
    assert obs[0]["tool"]["ok"] is True and name in obs[0]["text"], obs[0]["text"][:300]
    assert net.capability_calls == []
    refused = _refused(t)
    assert len(refused) == 1 and "stored result" in refused[0]["text"]
    assert _task_marked(client, t["id"])


def test_a_check_marked_at_read_time_marks_its_run(client: TestClient) -> None:
    from topcoat_hub.agent_store import AgentStore

    async def work(db: Any) -> tuple[bool, bool, bool]:
        store = AgentStore(db, DEV_ADMIN_ID)
        coordinator = await store.create_task("p", None, "gui", kind="coordinator")
        reader = await store.create_task("p", None, "gui", parent_id=coordinator.id)
        sibling = await store.create_task("p", None, "gui", parent_id=coordinator.id)
        alone = await store.create_task("p", None, "gui")
        await db.flush()
        await screen_reads.mark_task(db, DEV_ADMIN_ID, reader.id)
        await screen_reads.mark_task(db, OTHER, alone.id)  # not the person's task: nothing
        await db.flush()
        return (
            await screen_reads.read_in_run(db, DEV_ADMIN_ID, sibling.id),
            await screen_reads.read_in_run(db, DEV_ADMIN_ID, coordinator.id),
            await screen_reads.read_in_run(db, DEV_ADMIN_ID, alone.id),
        )

    assert _call(client, work) == (True, True, False)


def test_a_refused_request_from_a_marked_conversation_marks_its_project(
    client: TestClient,
) -> None:
    from topcoat_hub.message_service import MessageService
    from topcoat_hub.models import ProjectNode

    project = _project(client)
    node = _a_node(client, project)

    async def work(db: Any) -> bool:
        row = await db.get(ProjectNode, node)
        row.msg_state, row.target_app = "sent", "dev"
        await db.commit()
        from topcoat_hub.project_store import ProjectStore

        # no queue: the request stays sent, with the reason
        service = MessageService(ProjectStore(client.app.state.sessionmaker), None, None)
        _, reason = await service.queue(DEV_ADMIN_ID, True, row, screen_read=True)
        assert reason
        return await screen_reads.project_marked(db, DEV_ADMIN_ID, project)

    assert _call(client, work) is True
    assert not _call(client, lambda db: screen_reads.project_marked(db, OTHER, project))
