"""The screen-read mark travels with stored results (D131, #440): an answer written by a run that
read the person's screen keeps the mark, and a later run whose prompt carries it (the next turn of
the conversation, a section that continues it, a hand-over from it) sends nothing to the
internet."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_agent import finish, tool, use, wait_for
from tests.test_screen_reads import _refused, _start, a_screen_node
from topcoat_hub import screen_reads


def _desktop_read(db: Any, user_id: uuid.UUID, task_id: uuid.UUID, ok: bool = True) -> None:
    from topcoat_hub.models import ToolCall

    db.add(
        ToolCall(
            user_id=user_id,
            node_name="n",
            input={},
            via="agent",
            capability="desktop.windows",
            task_id=task_id,
            ok=ok,
        )
    )


def test_an_answer_of_a_run_that_read_the_screen_is_stored_with_the_mark(
    client: TestClient,
) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.chat_store import ChatStore
    from topcoat_hub.models import DEV_ADMIN_ID

    sm = client.app.state.sessionmaker

    async def go() -> dict[str, Any]:
        async with sm() as db:
            tasks = AgentStore(db, DEV_ADMIN_ID)
            reader = await tasks.create_task("p", None, "gui", origin="chat")
            plain = await tasks.create_task("p", None, "gui", origin="chat")
            failed = await tasks.create_task("p", None, "gui", origin="chat")
            started_marked = await tasks.create_task(
                "p", None, "gui", origin="chat", scope={screen_reads.SCOPE_KEY: True}
            )
            _desktop_read(db, DEV_ADMIN_ID, reader.id)
            _desktop_read(db, DEV_ADMIN_ID, failed.id, ok=False)
            await db.flush()
            chats = ChatStore(db, DEV_ADMIN_ID)
            conv = await chats.create_conversation("c")
            out: dict[str, Any] = {}
            for name, t in (
                ("reader", reader),
                ("plain", plain),
                ("failed", failed),
                ("started_marked", started_marked),
            ):
                m = await chats.add_message(conv.id, "assistant", name, agent_task_id=t.id)
                out[name] = m.screen_read
            # a placeholder gets its task later (a report card, a closing answer)
            m = await chats.add_message(conv.id, "assistant", "", status="running")
            out["placeholder"] = m.screen_read
            m = await chats.update_message(conv.id, m.id, content="x", agent_task_id=reader.id)
            out["filled"] = m.screen_read
            # an update without the task never takes the mark back
            m = await chats.update_message(conv.id, m.id, content="y", agent_task_id=plain.id)
            out["kept"] = m.screen_read
            await db.commit()
            return out

    assert client.portal.call(go) == {
        "reader": True,
        "plain": False,
        "failed": False,
        "started_marked": True,
        "placeholder": False,
        "filled": True,
        "kept": True,
    }


def test_the_mark_holds_for_the_conversation_its_sections_and_its_person_only(
    client: TestClient,
) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.chat_store import ChatStore
    from topcoat_hub.models import DEV_ADMIN_ID

    sm = client.app.state.sessionmaker
    other = uuid.uuid4()

    async def go() -> dict[str, bool]:
        async with sm() as db:
            chats = ChatStore(db, DEV_ADMIN_ID)
            marked = await chats.create_conversation("read the screen")
            reader = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui")
            _desktop_read(db, DEV_ADMIN_ID, reader.id)
            await db.flush()
            await chats.add_message(marked.id, "user", "what is on my screen?")
            await chats.add_message(
                marked.id, "assistant", "a bank statement", agent_task_id=reader.id
            )
            section = await chats.continue_conversation(marked)
            later = await chats.continue_conversation(section)
            clean = await chats.create_conversation("weather")
            await chats.add_message(clean.id, "assistant", "sunny")
            # a hand-off's result reaches its conversation without the answer's task: the
            # audit of the conversation's own tasks counts too
            handed = await chats.create_conversation("hand-off")
            long_task = await AgentStore(db, DEV_ADMIN_ID).create_task(
                "p", None, "gui", conversation_id=handed.id
            )
            check = await AgentStore(db, DEV_ADMIN_ID).create_task(
                "p", None, "gui", origin="child", parent_id=long_task.id
            )
            _desktop_read(db, DEV_ADMIN_ID, check.id)
            await db.commit()

            async def m(conv_id: uuid.UUID, user_id: uuid.UUID = DEV_ADMIN_ID) -> bool:
                return await screen_reads.conversation_marked(db, user_id, conv_id)

            return {
                "marked": await m(marked.id),
                "section": await m(section.id),
                "later": await m(later.id),
                "clean": await m(clean.id),
                "handed": await m(handed.id),
                "other_person": await m(marked.id, other),
                "unknown": await m(uuid.uuid4()),
            }

    assert client.portal.call(go) == {
        "marked": True,
        "section": True,
        "later": True,
        "clean": False,
        "handed": True,
        "other_person": False,
        "unknown": False,
    }


def _marked_conversation(client: TestClient, marked: bool = True) -> str:
    from topcoat_hub.chat_store import ChatStore
    from topcoat_hub.models import DEV_ADMIN_ID

    sm = client.app.state.sessionmaker

    async def go() -> str:
        async with sm() as db:
            chats = ChatStore(db, DEV_ADMIN_ID)
            conv = await chats.create_conversation("c")
            await chats.add_message(conv.id, "assistant", "a bank statement", screen_read=marked)
            await db.commit()
            return str(conv.id)

    return client.portal.call(go)


def test_a_later_run_of_a_marked_conversation_asks_the_web_nothing(
    client: TestClient, connect
) -> None:
    _, node = a_screen_node(client, connect)
    conv = _marked_conversation(client)
    use(
        client,
        tool("tools-alpha", "web.search", query="Bank statement viewer"),
        finish("Answered from what I have."),
    )
    t = wait_for(client, _start(client, conversation_id=uuid.UUID(conv)), "done")
    assert node.capability_calls == []
    refused = _refused(t)
    assert len(refused) == 1 and "new conversation" in refused[0]["text"]
    # the stored message says so to the client
    got = client.get(f"/api/conversations/{conv}", headers=AUTH).json()
    assert [m["screen_read"] for m in got["messages"]] == [True]


def test_an_unmarked_conversation_keeps_the_web(client: TestClient, connect) -> None:
    _, node = a_screen_node(client, connect)
    conv = _marked_conversation(client, marked=False)
    use(
        client,
        tool("tools-alpha", "web.search", query="container oom restart"),
        finish("Raise the memory limit."),
    )
    t = wait_for(client, _start(client, conversation_id=uuid.UUID(conv)), "done")
    assert [c["capability"] for c in node.capability_calls] == ["web.search"]
    assert _refused(t) == []


def test_a_check_of_a_coordinator_that_started_marked_starts_marked(client: TestClient) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.models import DEV_ADMIN_ID

    sm = client.app.state.sessionmaker

    async def go() -> tuple[bool, bool]:
        async with sm() as db:
            store = AgentStore(db, DEV_ADMIN_ID)
            coordinator = await store.create_task(
                "p", None, "gui", kind="coordinator", scope={screen_reads.SCOPE_KEY: True}
            )
            child = await store.create_task("p", None, "gui", parent_id=coordinator.id)
            alone = await store.create_task("p", None, "gui")
            await db.commit()
            return (
                await screen_reads.task_marked(db, DEV_ADMIN_ID, child.id),
                await screen_reads.task_marked(db, DEV_ADMIN_ID, alone.id),
            )

    assert client.portal.call(go) == (True, False)
