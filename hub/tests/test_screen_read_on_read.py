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
    # a list shows titles and descriptions only: a marked result inside a project whose title the
    # person wrote does not mark it (maintainer on the #462 review; test_screen_read_review_462)
    listing = {"projects": [{"id": str(plain)}, {"id": str(marked)}]}
    assert not _marked(client, "project.list", {}, listing)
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


# --- review of PR #462: paths that carried marked text past the mark ---------------------------


def _marked_task(client: TestClient, user_id: uuid.UUID = DEV_ADMIN_ID) -> uuid.UUID:
    from topcoat_hub.agent_store import AgentStore

    async def work(db: Any) -> uuid.UUID:
        t = await AgentStore(db, user_id).create_task("p", None, "gui")
        t.status = "done"
        _desktop_read(db, user_id, t.id)
        return t.id

    return _call(client, work)


def test_a_project_a_marked_run_wrote_into_is_marked(client: TestClient) -> None:
    """A marked run that makes a node in another project (or whose change set the person applies
    there) carries its text into that project: the Akte names the run, so the project is marked."""
    from topcoat_hub.project_events import Actor
    from topcoat_hub.project_store import ProjectStore

    marked, plain = _marked_task(client), _plain_task(client)
    target, other = _project(client), _project(client)
    sm = client.app.state.sessionmaker
    for project, task, actor_kind in ((target, marked, "person"), (other, plain, "agent")):
        store = ProjectStore(sm, Actor(actor_kind, agent_task_id=task))
        client.portal.call(
            lambda s=store, p=project: s.create_node(DEV_ADMIN_ID, p, kind="task", title="copied")
        )
    assert _call(client, lambda db: screen_reads.project_marked(db, DEV_ADMIN_ID, target))
    assert not _call(client, lambda db: screen_reads.project_marked(db, DEV_ADMIN_ID, other))
    assert not _call(client, lambda db: screen_reads.project_marked(db, OTHER, target))


def _plain_task(client: TestClient) -> uuid.UUID:
    from topcoat_hub.agent_store import AgentStore

    async def work(db: Any) -> uuid.UUID:
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")
        t.status = "done"
        return t.id

    return _call(client, work)


def test_an_unsolicited_message_of_a_marked_run_marks_the_inbox(client: TestClient) -> None:
    from topcoat_hub.message_service import MessageService
    from topcoat_hub.project_store import ProjectStore

    service = MessageService(ProjectStore(client.app.state.sessionmaker), None, None)
    marked = _marked_task(client)

    async def send(task: uuid.UUID | None) -> uuid.UUID:
        node = await service.receive_unsolicited(
            DEV_ADMIN_ID,
            sender="research",
            kind="changelog",
            payload={"what": "Rebuilt the image"},
            agent_task_id=task,
        )
        return node.project_id

    inbox = client.portal.call(send, None)
    assert not _call(client, lambda db: screen_reads.project_marked(db, DEV_ADMIN_ID, inbox))
    assert client.portal.call(send, marked) == inbox
    assert _call(client, lambda db: screen_reads.project_marked(db, DEV_ADMIN_ID, inbox))


def test_an_order_that_joins_an_akte_brings_the_mark_of_its_entries(client: TestClient) -> None:
    """The line that names the run stays in the project the entry was written in; the mark goes
    by the entry as well, so the project it lies in now is marked."""
    from topcoat_hub import akten
    from topcoat_hub.models import Order, Project
    from topcoat_hub.project_events import Actor
    from topcoat_hub.project_store import ProjectStore
    from topcoat_hub.project_templates import TemplateStore

    def moved(task: uuid.UUID) -> uuid.UUID:
        source, akte = _project(client), _project(client)
        store = ProjectStore(client.app.state.sessionmaker, Actor("agent", agent_task_id=task))

        async def work(db: Any) -> None:
            node = await store.create_node(DEV_ADMIN_ID, source, kind="task", title="an entry")
            order = Order(user_id=DEV_ADMIN_ID, target="research", message_id=node.id, topic="t")
            target = await db.get(Project, akte)
            assert await akten._move_chain(db, DEV_ADMIN_ID, order, target, Actor("person")) == 1
            await db.commit()

        _call(client, work)
        return akte

    marked, plain = moved(_marked_task(client)), moved(_plain_task(client))
    assert _call(client, lambda db: screen_reads.project_marked(db, DEV_ADMIN_ID, marked))
    assert not _call(client, lambda db: screen_reads.project_marked(db, DEV_ADMIN_ID, plain))
    assert not _call(client, lambda db: screen_reads.project_marked(db, OTHER, marked))
    # entry by entry (an Akte that is read) the answer is the same
    assert _call(client, lambda db: screen_reads.nodes_marked(db, DEV_ADMIN_ID, marked))
    assert not _call(client, lambda db: screen_reads.nodes_marked(db, DEV_ADMIN_ID, plain))
    # a copy of the project is looked up through the project it was made from
    templates = TemplateStore(client.app.state.sessionmaker)
    for source, expected in ((marked, True), (plain, False)):
        copy = client.portal.call(
            lambda source=source: templates.duplicate(DEV_ADMIN_ID, source, title=f"{source} copy")
        )
        found = _call(
            client, lambda db, copy=copy: screen_reads.project_marked(db, DEV_ADMIN_ID, copy)
        )
        assert found is expected


def test_a_result_with_too_many_ids_counts_as_marked(client: TestClient, monkeypatch) -> None:
    """A long list is not cut off unread: past the bound it counts as marked."""
    plain = _project(client)
    listing = {"projects": [{"id": str(plain)}] + [{"id": str(uuid.uuid4())} for _ in range(5)]}
    assert not _marked(client, "project.list", {}, listing)
    monkeypatch.setattr(screen_reads, "IDS_MAX", 3)
    assert _marked(client, "project.list", {}, listing)


def test_topcoat_state_of_a_marked_chat_or_task_is_marked(client: TestClient) -> None:
    """``topcoat.state`` shows a conversation's messages (what=chat) and a task's summary
    (what=task): reading a marked one marks the reader."""
    from tests.test_screen_read_results import _mark
    from topcoat_hub.chat_store import ChatStore

    async def convs(db: Any) -> tuple[str, str]:
        chats = ChatStore(db, DEV_ADMIN_ID)
        return str((await chats.create_conversation("m")).id), str(
            (await chats.create_conversation("p")).id
        )

    marked_conv, plain_conv = _call(client, convs)
    _mark(client, marked_conv)
    task, plain = str(_marked_task(client)), str(_plain_task(client))
    state = "topcoat.state"
    assert _marked(client, state, {"what": "chat", "id": marked_conv}, {})
    assert not _marked(client, state, {"what": "chat", "id": plain_conv}, {})
    assert _marked(client, state, {"what": "task", "id": task}, {})
    assert not _marked(client, state, {"what": "task", "id": plain}, {})
    assert not _marked(client, state, {"what": "chat", "id": marked_conv}, {}, OTHER)
    assert not _marked(client, state, {"what": "chats"}, {})
    assert not _marked(client, "topcoat.guide", {"what": "chat", "id": marked_conv}, {})


def test_a_research_job_that_read_marked_text_marks_its_conversation(
    client: TestClient, monkeypatch
) -> None:
    """The chat's research job (a block program) that read a marked report in the knowledge base
    writes its result line marked, so the conversation's next turns carry the mark."""
    from types import SimpleNamespace

    from topcoat_hub.auth import CurrentUser
    from topcoat_hub.chat_engine import answer
    from topcoat_hub.chat_store import ChatStore

    async def conv(db: Any) -> tuple[uuid.UUID, int]:
        chats = ChatStore(db, DEV_ADMIN_ID)
        c = await chats.create_conversation("r")
        m = await chats.add_message(c.id, "assistant", "researching", status="running")
        return c.id, m.id

    monkeypatch.setattr(answer, "WATCH_SECONDS", 0)

    async def no_summary(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(answer, "_research_summary", no_summary)
    user = CurrentUser(id=str(DEV_ADMIN_ID), name="", role="admin")
    for read in (False, True):
        conv_id, msg_id = _call(client, conv)
        run = SimpleNamespace(
            finished=True,
            result=SimpleNamespace(status="ok", filed=["r1"], vars={"draft": "x"}),
            engine=SimpleNamespace(ports=SimpleNamespace(screen_read=read)),
        )
        monkeypatch.setattr(client.app.state.blocks, "get", lambda _u, _r, run=run: run)
        client.portal.call(
            lambda c=conv_id, m=msg_id: answer._research_watch(
                client.app, user, c, m, uuid.uuid4(), "en", "q"
            )
        )
        got = _call(
            client, lambda db, c=conv_id: screen_reads.conversation_marked(db, DEV_ADMIN_ID, c)
        )
        assert got is read
