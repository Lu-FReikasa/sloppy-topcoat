"""Results that leave a conversation that read the screen keep the mark (D131, #456): such a
conversation feeds no memory, a report filed from it starts its revision marked, and a project
that holds a result of a marked run starts its runs marked."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_agent import finish, tool, use, wait_for
from tests.test_memory_honest import LIL_SWITCH, memory_event, notes
from tests.test_memory_honest import node as node  # the fixture of the chat tests
from tests.test_screen_read_mark import _desktop_read
from tests.test_screen_reads import _refused, _start, a_screen_node
from topcoat_hub import screen_reads
from topcoat_hub.models import DEV_ADMIN_ID

OTHER = uuid.uuid4()


def _call(client: TestClient, work: Any) -> Any:
    async def go() -> Any:
        async with client.app.state.sessionmaker() as db:
            out = await work(db)
            await db.commit()
            return out

    return client.portal.call(go)


def _mark(client: TestClient, conv: str) -> None:
    """An earlier answer of the conversation read the screen."""
    from topcoat_hub.chat_store import ChatStore

    async def work(db: Any) -> None:
        await ChatStore(db, DEV_ADMIN_ID).add_message(
            uuid.UUID(conv), "assistant", "a bank statement", screen_read=True
        )

    _call(client, work)


# --- memory --------------------------------------------------------------------------------------


def test_a_marked_conversation_notes_nothing_and_says_why(client: TestClient, node: Any) -> None:
    from tests.test_chat import new_conv
    from tests.test_memory import chat_once

    queued: list[uuid.UUID] = []
    client.app.state.digester.after_answer = lambda user_id, conv_id: queued.append(conv_id)
    conv = new_conv(client)
    _mark(client, conv)
    event = memory_event(chat_once(client, LIL_SWITCH, conv))
    assert event is not None and event["not_noted"] == "screen_read"
    assert event["remembered"] == []
    assert not any("lil switch" in n["text"].lower() for n in notes(client))
    assert queued == []  # no running summary, no learned notes (the chat digest)
    # an unmarked conversation still notes what it is asked to, and is digested
    clean = new_conv(client)
    event = memory_event(chat_once(client, LIL_SWITCH, clean))
    assert event is not None and event.get("not_noted") is None
    assert queued == [uuid.UUID(clean)]


# --- reports -------------------------------------------------------------------------------------


def _report(client: TestClient, user_id: uuid.UUID = DEV_ADMIN_ID, **kw: Any) -> uuid.UUID:
    from topcoat_hub.report_store import ReportStore

    async def work(db: Any) -> uuid.UUID:
        report = await ReportStore(db, user_id).create(
            title="Screen", question="q", language="en", depth="thorough", body="# A\n", meta={},
            **kw,
        )  # fmt: skip
        return report.id

    return _call(client, work)


def test_a_report_of_a_marked_run_or_conversation_carries_the_mark(client: TestClient) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.chat_store import ChatStore
    from topcoat_hub.models import Report

    async def tasks(db: Any) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
        store = AgentStore(db, DEV_ADMIN_ID)
        reader = await store.create_task("p", None, "gui")
        _desktop_read(db, DEV_ADMIN_ID, reader.id)
        started = await store.create_task("p", None, "gui", scope={screen_reads.SCOPE_KEY: True})
        plain = await store.create_task("p", None, "gui")
        chats = ChatStore(db, DEV_ADMIN_ID)
        marked = await chats.create_conversation("m")
        await chats.add_message(marked.id, "assistant", "screen", screen_read=True)
        clean = await chats.create_conversation("c")
        return reader.id, started.id, plain.id, marked.id, clean.id

    reader, started, plain, marked, clean = _call(client, tasks)
    reports = {
        "reader": _report(client, task_id=reader),
        "started": _report(client, task_id=started),
        "plain": _report(client, task_id=plain),
        "conversation": _report(client, conversation_id=marked),
        "clean": _report(client, conversation_id=clean),
    }

    async def look(db: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, rid in reports.items():
            report = await db.get(Report, rid)
            out[name] = await screen_reads.report_marked(db, DEV_ADMIN_ID, report)
        # another person's id never finds the mark
        out["other"] = await screen_reads.report_marked(
            db, OTHER, await db.get(Report, reports["reader"])
        )
        return out

    assert _call(client, look) == {
        "reader": True,
        "started": True,
        "plain": False,
        "conversation": True,
        "clean": False,
        "other": False,
    }


def test_the_revision_of_a_marked_report_starts_marked(
    client: TestClient, monkeypatch: Any
) -> None:
    from topcoat_hub.agent_service import AgentError
    from topcoat_hub.agent_store import AgentStore

    async def reader_task(db: Any) -> uuid.UUID:
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")
        _desktop_read(db, DEV_ADMIN_ID, t.id)
        return t.id

    marked = _report(client, task_id=_call(client, reader_task))
    plain = _report(client)
    seen: list[bool] = []

    async def start(*args: Any, screen_read: bool = False, **kw: Any) -> Any:
        seen.append(screen_read)
        raise AgentError(409, "busy", "stop here")

    monkeypatch.setattr(client.app.state.agents, "start", start)
    for rid in (marked, plain):
        client.post(f"/api/reports/{rid}/revise", headers=AUTH, json={"note": "shorter"})
    assert seen == [True, False]


# --- projects ------------------------------------------------------------------------------------


def _project(client: TestClient, user_id: uuid.UUID = DEV_ADMIN_ID) -> uuid.UUID:
    from topcoat_hub.project_store import ProjectStore

    store = ProjectStore(client.app.state.sessionmaker)
    title = f"Home lab {uuid.uuid4().hex[:6]}"
    return client.portal.call(lambda: store.create_project(user_id, title=title)).id


def _node_with_task(
    client: TestClient, project_id: uuid.UUID, field: str, *, read: bool, started: bool = False
) -> None:
    """A node of the project whose request (``task_id``) or run (``run_id``) is a task that read
    the screen (``read``), started marked (``started``), or neither."""
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.models import ProjectNode
    from topcoat_hub.project_store import ProjectStore

    node = client.portal.call(
        lambda: ProjectStore(client.app.state.sessionmaker).create_node(
            DEV_ADMIN_ID, project_id, kind="task", title="look"
        )
    )

    async def work(db: Any) -> None:
        scope = {screen_reads.SCOPE_KEY: True} if started else None
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui", scope=scope)
        if read:
            # the read was made by a check of the task's coordinator
            check = await AgentStore(db, DEV_ADMIN_ID).create_task(
                "p", None, "gui", origin="child", parent_id=t.id
            )
            _desktop_read(db, DEV_ADMIN_ID, check.id)
        t.status = "done"  # an old run: it holds no place of the running tasks
        if read:
            check.status = "done"
        row = await db.get(ProjectNode, node.id)
        setattr(row, field, t.id)

    _call(client, work)


def test_a_project_with_a_result_of_a_marked_run_is_marked(client: TestClient) -> None:
    from topcoat_hub.agent_store import AgentStore

    request = _project(client)
    _node_with_task(client, request, "task_id", read=True)
    run = _project(client)
    _node_with_task(client, run, "run_id", read=False, started=True)
    plain = _project(client)
    _node_with_task(client, plain, "task_id", read=False)
    from_page = _project(client)

    async def page_run(db: Any) -> None:
        t = await AgentStore(db, DEV_ADMIN_ID).create_task(
            "p", None, "gui", scope={"project": str(from_page)}
        )
        _desktop_read(db, DEV_ADMIN_ID, t.id)

    _call(client, page_run)

    async def look(db: Any) -> dict[str, bool]:
        async def m(pid: uuid.UUID, user_id: uuid.UUID = DEV_ADMIN_ID) -> bool:
            return await screen_reads.project_marked(db, user_id, pid)

        return {
            "request": await m(request),
            "run": await m(run),
            "plain": await m(plain),
            "from_page": await m(from_page),
            "other_person": await m(request, OTHER),
            "unknown": await m(uuid.uuid4()),
        }

    assert _call(client, look) == {
        "request": True,
        "run": True,
        "plain": False,
        "from_page": True,
        "other_person": False,
        "unknown": False,
    }


def test_a_run_of_a_marked_project_asks_the_web_nothing(client: TestClient, connect) -> None:
    _, node = a_screen_node(client, connect)
    marked = _project(client)
    _node_with_task(client, marked, "task_id", read=True)
    use(
        client,
        tool("tools-alpha", "web.search", query="Bank statement viewer"),
        finish("Answered from what I have."),
    )
    t = wait_for(client, _start(client, project_id=marked), "done")
    assert node.capability_calls == []
    assert len(_refused(t)) == 1
    # a project without a marked result keeps the web
    plain = _project(client)
    _node_with_task(client, plain, "task_id", read=False)
    use(
        client,
        tool("tools-alpha", "web.search", query="container oom restart"),
        finish("Raise the memory limit."),
    )
    t = wait_for(client, _start(client, project_id=plain), "done")
    assert [c["capability"] for c in node.capability_calls] == ["web.search"]
    assert _refused(t) == []
