"""Every Verlauf line names its conversation and message (D138 step 2).

Needs the test database (see ``conftest.py``). What is tested: new lines are hash version 2 and
their hash covers the conversation and the message; older version-1 lines in the same chain verify
as before; a changed message id or a version set back breaks the chain; the ids come from the actor
only when they are the person's own, else from the agent task's chat message; the hand-on of the
secretary names its conversation and message; the linked conversations are the person's own.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.project_events import HASH_VERSION, Actor, core_of, event_hash
from topcoat_hub.project_store import ProjectStore


@pytest.fixture
def store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.sessionmaker)


async def _chat(
    client: TestClient, user_id: uuid.UUID = DEV_ADMIN_ID, task: bool = False
) -> tuple[uuid.UUID, int, uuid.UUID | None]:
    """A conversation with one assistant message; with ``task`` the message belongs to an agent
    task, as a chat turn's run does."""
    async with client.app.state.sessionmaker() as db:
        chats = ChatStore(db, user_id)
        conv = await chats.create_conversation("Backups", "small", application="chat")
        task_id = None
        if task:
            made = await AgentStore(db, user_id).create_task("check", None, "gui")
            task_id = made.id
        message = await chats.add_message(conv.id, "assistant", "Here is a card.")
        if task_id is not None:
            message.agent_task_id = task_id
        await db.commit()
        return conv.id, message.id, task_id


def _sql(statement: str, **params: object) -> None:
    engine = create_engine(TEST_DB_URL)
    with engine.begin() as conn:
        conn.execute(text(statement), params)
    engine.dispose()


async def test_a_line_names_the_conversation_and_message_of_its_actor(
    store: ProjectStore, client: TestClient
) -> None:
    conv, message, _ = await _chat(client)
    actor = Actor("person", conversation_id=conv, message_id=message)
    project = await store.with_actor(actor).create_project(DEV_ADMIN_ID, title="Named")
    [line] = await store.timeline(DEV_ADMIN_ID, project.id)
    assert (line.conversation_id, line.message_id) == (conv, message)
    assert line.hash_version == HASH_VERSION == 2
    assert await store.verify_chain(DEV_ADMIN_ID, project.id) == []


async def test_a_changed_message_id_or_version_breaks_the_chain(
    store: ProjectStore, client: TestClient
) -> None:
    conv, message, _ = await _chat(client)
    actor = Actor("person", conversation_id=conv, message_id=message)
    project = await store.with_actor(actor).create_project(DEV_ADMIN_ID, title="Tamper")
    _sql(
        "UPDATE project_events SET message_id = message_id + 1 WHERE project_id = :p",
        p=str(project.id),
    )
    assert await store.verify_chain(DEV_ADMIN_ID, project.id) != []
    _sql(
        "UPDATE project_events SET message_id = message_id - 1, hash_version = 1"
        " WHERE project_id = :p",
        p=str(project.id),
    )
    assert await store.verify_chain(DEV_ADMIN_ID, project.id) != []
    _sql("UPDATE project_events SET hash_version = 2 WHERE project_id = :p", p=str(project.id))
    assert await store.verify_chain(DEV_ADMIN_ID, project.id) == []


async def test_older_version_one_lines_verify_beside_new_ones(store: ProjectStore) -> None:
    project = await store.create_project(DEV_ADMIN_ID, title="Old and new")
    [first] = await store.timeline(DEV_ADMIN_ID, project.id)
    # the line as it was written before D138 step 2: version 1, hashed without the two ids
    first.hash_version = 1
    first.conversation_id, first.message_id = None, None
    old_hash = event_hash(core_of(first), first.prev_hash)
    _sql(
        "UPDATE project_events SET hash_version = 1, hash = :h WHERE id = :id",
        h=old_hash,
        id=str(first.id),
    )
    # the next line chains on the old line's hash
    p = await store.get_project(DEV_ADMIN_ID, project.id)
    await store.update_project(DEV_ADMIN_ID, p.id, revision=p.revision, description="later")
    lines = await store.timeline(DEV_ADMIN_ID, project.id)
    assert [x.hash_version for x in lines] == [1, 2]
    assert lines[1].prev_hash == old_hash
    assert await store.verify_chain(DEV_ADMIN_ID, project.id) == []


async def test_ids_of_another_person_are_not_written(
    store: ProjectStore, client: TestClient
) -> None:
    stranger, _ = make_user(TEST_DB_URL, "event stranger")
    conv, message, _ = await _chat(client, stranger)
    mine, _, _ = await _chat(client)
    for actor in (
        Actor("person", conversation_id=conv, message_id=message),
        Actor("person", conversation_id=conv),
        Actor("person", message_id=message),
        # a message of another conversation than the one named
        Actor("person", conversation_id=mine, message_id=message),
    ):
        project = await store.with_actor(actor).create_project(
            DEV_ADMIN_ID, title=f"Foreign {uuid.uuid4().hex[:6]}"
        )
        [line] = await store.timeline(DEV_ADMIN_ID, project.id)
        assert line.message_id is None
        assert line.conversation_id in (None, mine)
        assert line.conversation_id != conv


async def test_an_agent_tasks_line_names_its_chat_message(
    store: ProjectStore, client: TestClient
) -> None:
    conv, message, task_id = await _chat(client, task=True)
    project = await store.with_actor(Actor("agent", agent_task_id=task_id)).create_project(
        DEV_ADMIN_ID, title="From a chat turn"
    )
    [line] = await store.timeline(DEV_ADMIN_ID, project.id)
    assert (line.conversation_id, line.message_id) == (conv, message)


async def test_the_project_lists_its_linked_conversations(
    store: ProjectStore, client: TestClient
) -> None:
    conv, message, _ = await _chat(client)
    actor = Actor("person", conversation_id=conv, message_id=message)
    project = await store.with_actor(actor).create_project(DEV_ADMIN_ID, title="Linked")
    p = await store.get_project(DEV_ADMIN_ID, project.id)
    await store.with_actor(actor).update_project(
        DEV_ADMIN_ID, p.id, revision=p.revision, description="x"
    )
    got = client.get(f"/api/project/projects/{project.id}/conversations", headers=AUTH)
    assert got.status_code == 200, got.text
    [linked] = got.json()["conversations"]
    assert linked["id"] == str(conv) and linked["lines"] == 2 and linked["title"] == "Backups"
    timeline = client.get(f"/api/project/projects/{project.id}/timeline", headers=AUTH).json()
    assert timeline["events"][0]["message_id"] == message
    _, who = make_user(TEST_DB_URL, "linked stranger")
    assert (
        client.get(f"/api/project/projects/{project.id}/conversations", headers=who).status_code
        == 404
    )


async def test_the_secretarys_hand_on_names_its_message(client: TestClient) -> None:
    from tests.test_project_queue import QueueFake
    from topcoat_hub import secretary
    from topcoat_hub.message_service import MessageService
    from topcoat_hub.project_events import SYSTEM

    conv, message, _ = await _chat(client)
    fake = QueueFake(client.app.state.sessionmaker)
    service = MessageService(ProjectStore(client.app.state.sessionmaker, SYSTEM), fake)
    decision = secretary.Route("hand_on", "research", "Compare two backup tools", (), False)
    handed = await secretary.hand_on(
        service, DEV_ADMIN_ID, True, conv, decision, chat_message_id=message
    )
    lines = await service.store.timeline(DEV_ADMIN_ID, handed.message.project_id, limit=200)
    sent = [x for x in lines if x.node_id == handed.message.id and x.kind == "message.received"]
    assert sent and all((x.conversation_id, x.message_id) == (conv, message) for x in sent)
