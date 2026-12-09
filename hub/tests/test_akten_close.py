"""Closing, reopening and merging Akten (D138 step 3).

Needs the test database (see ``conftest.py``). What is tested: no agent call makes, moves, closes,
reopens or merges an Akte without the person's click (it is prepared as a card, in a chat and in a
run from the page alike); the click runs it; a closed Akte refuses every change until it is
reopened; closing, reopening and merging need a reason that lands in the Verlauf; a merge closes
the merged Akte and links it to the other one.
"""

import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.project_events import EventLog
from topcoat_hub.project_store import Invalid, ProjectStore
from topcoat_hub.project_tools import STRUCTURE, ProjectTools
from topcoat_hub.tools import Caller, ToolError


def agent() -> Caller:
    return Caller(DEV_ADMIN_ID, False, "agent", application="project", task_id=uuid.uuid4())


def person() -> Caller:
    return Caller(DEV_ADMIN_ID, False, "gui", application="project")


@pytest.fixture
def tools(client: TestClient) -> ProjectTools:
    return ProjectTools(client.app.state.sessionmaker, "Europe/Berlin")


@pytest.fixture
def store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.sessionmaker)


async def call(tools: ProjectTools, name: str, args: dict, caller: Caller | None = None) -> dict:
    return (await tools.run_tool(caller or agent(), name, args))["output"]


async def test_no_agent_call_changes_the_structure_without_a_click(
    tools: ProjectTools, store: ProjectStore
) -> None:
    ablage = await store.create_project(DEV_ADMIN_ID, title="Homelab C")
    akte = await store.create_project(DEV_ADMIN_ID, title="Backup", parent_id=ablage.id)
    other = await store.create_project(DEV_ADMIN_ID, title="Backup old", parent_id=ablage.id)
    calls = {
        "project.create": {"title": "New one"},
        "project.duplicate": {"project_id": str(akte.id), "title": "Backup copy"},
        "project.move": {"project_id": str(akte.id), "revision": akte.revision, "parent_id": None},
        "project.close": {"project_id": str(akte.id), "revision": akte.revision, "reason": "done"},
        "project.merge": {
            "project_id": str(other.id),
            "into_id": str(akte.id),
            "revision": other.revision,
            "reason": "same case",
        },
    }
    assert set(calls) | {"project.reopen"} == STRUCTURE
    for caller in (agent(), replace(agent(), stage_writes=True)):
        for name, args in calls.items():
            out = await call(tools, name, args, caller)
            assert out["staged"] is True and out["applied"] is False, name
    # nothing happened
    projects = {p.title: p for p in await store.list_projects(DEV_ADMIN_ID)}
    assert set(projects) == {"Homelab C", "Backup", "Backup old"}
    assert projects["Backup"].status == "active" and projects["Backup"].parent_id == ablage.id
    assert projects["Backup old"].status == "active"


async def test_a_card_click_closes_and_the_closed_akte_is_read_only(
    client: TestClient, tools: ProjectTools, store: ProjectStore
) -> None:
    akte = await store.create_project(DEV_ADMIN_ID, title="Printer")
    node = await store.create_node(DEV_ADMIN_ID, akte.id, kind="task", title="Toner")
    staged = await call(
        tools,
        "project.close",
        {"project_id": str(akte.id), "revision": akte.revision, "reason": "printer sold"},
    )
    assert staged["preview"]["target"] == "Printer"
    done = client.post(
        f"/api/project/changesets/{staged['change_id']}/apply", headers=AUTH, json={}
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "applied"
    closed = await store.get_project(DEV_ADMIN_ID, akte.id)
    assert closed.status == "closed"
    [line] = [e for e in await store.timeline(DEV_ADMIN_ID, akte.id) if e.kind == "project.closed"]
    assert line.reason == "printer sold"
    # every write is refused now, by the store and by the tools
    with pytest.raises(Invalid, match="closed"):
        await store.create_node(DEV_ADMIN_ID, akte.id, kind="task", title="More toner")
    with pytest.raises(Invalid, match="closed"):
        await store.update_node(DEV_ADMIN_ID, node.id, revision=node.revision, title="x")
    with pytest.raises(Invalid, match="closed"):
        await store.update_project(DEV_ADMIN_ID, akte.id, revision=closed.revision, title="y")
    with pytest.raises(ToolError) as exc:
        await call(
            tools,
            "project.node.claim",
            {"node_id": str(node.id), "revision": node.revision},
            person(),
        )
    assert exc.value.status == 422 and "closed" in exc.value.message
    # reading stays allowed, and the chain stays intact
    found = await call(tools, "project.get", {"project_id": str(akte.id)})
    assert found["project"]["status"] == "closed"
    assert await store.verify_chain(DEV_ADMIN_ID, akte.id) == []


async def test_reopen_needs_a_reason_and_makes_it_writable_again(
    tools: ProjectTools, store: ProjectStore
) -> None:
    akte = await store.create_project(DEV_ADMIN_ID, title="Router")
    with pytest.raises(Invalid, match="reason"):
        await store.close_project(DEV_ADMIN_ID, akte.id, revision=akte.revision, reason="  ")
    closed = await store.close_project(DEV_ADMIN_ID, akte.id, revision=akte.revision, reason="ok")
    with pytest.raises(ToolError) as exc:  # the schema asks for a reason too
        await call(tools, "project.reopen", {"project_id": str(akte.id), "revision": 2})
    assert exc.value.status == 422
    args = {"project_id": str(akte.id), "revision": closed.revision, "reason": "it broke again"}
    assert (await call(tools, "project.reopen", args))["staged"] is True
    reopened = await call(tools, "project.reopen", args, person())
    assert reopened["status"] == "active"
    reasons = {e.kind: e.reason for e in await store.timeline(DEV_ADMIN_ID, akte.id)}
    assert reasons["project.closed"] == "ok"
    assert reasons["project.reopened"] == "it broke again"
    await store.create_node(DEV_ADMIN_ID, akte.id, kind="task", title="Check the fan")
    with pytest.raises(Invalid, match="only a closed"):
        await store.reopen_project(
            DEV_ADMIN_ID, akte.id, revision=reopened["revision"], reason="again"
        )


async def test_a_merge_closes_the_one_and_links_it_to_the_other(store: ProjectStore) -> None:
    keep = await store.create_project(DEV_ADMIN_ID, title="NAS disks")
    gone = await store.create_project(DEV_ADMIN_ID, title="NAS drives")
    await store.create_node(DEV_ADMIN_ID, gone.id, kind="task", title="Order a disk")
    merged = await store.merge_project(
        DEV_ADMIN_ID, gone.id, keep.id, revision=gone.revision, reason="the same case"
    )
    assert merged.status == "closed"
    # the content stays where it was and readable
    assert [n.title for n in await store.tree(DEV_ADMIN_ID, gone.id)] == ["Order a disk"]
    [(link, other)] = await store.links_of(DEV_ADMIN_ID, gone.id)
    assert link.kind == "refers_to" and link.from_id == gone.id and other.id == keep.id
    lines = {
        side: [e for e in await store.timeline(DEV_ADMIN_ID, side) if e.kind == "project.merged"]
        for side in (keep.id, gone.id)
    }
    assert lines[keep.id][0].reason == lines[gone.id][0].reason == "the same case"
    assert lines[keep.id][0].group_id == lines[gone.id][0].group_id
    # the one it went into stays open; merging into a closed one or into itself is refused
    await store.create_node(DEV_ADMIN_ID, keep.id, kind="task", title="Swap the disk")
    third = await store.create_project(DEV_ADMIN_ID, title="NAS fans")
    with pytest.raises(Invalid, match="closed"):
        await store.merge_project(
            DEV_ADMIN_ID, third.id, gone.id, revision=third.revision, reason="x"
        )
    with pytest.raises(Invalid, match="itself"):
        await store.merge_project(
            DEV_ADMIN_ID, third.id, third.id, revision=third.revision, reason="x"
        )


async def test_closed_is_set_only_by_closing(store: ProjectStore) -> None:
    akte = await store.create_project(DEV_ADMIN_ID, title="Lamp")
    with pytest.raises(Invalid):
        await store.update_project(DEV_ADMIN_ID, akte.id, revision=akte.revision, status="closed")


async def test_the_person_closes_and_reopens_on_the_page(
    client: TestClient, store: ProjectStore
) -> None:
    akte = await store.create_project(DEV_ADMIN_ID, title="Car")
    url = f"/api/project/projects/{akte.id}"
    empty = client.post(f"{url}/close", headers=AUTH, json={"revision": 1, "reason": ""})
    assert empty.status_code == 422
    closed = client.post(f"{url}/close", headers=AUTH, json={"revision": 1, "reason": "sold"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    rev = closed.json()["revision"]
    patched = client.patch(url, headers=AUTH, json={"revision": rev, "title": "Bike"})
    assert patched.status_code == 422 and "closed" in patched.text
    reopened = client.post(f"{url}/reopen", headers=AUTH, json={"revision": rev, "reason": "kept"})
    assert reopened.status_code == 200 and reopened.json()["status"] == "active"
    other, _ = make_user(TEST_DB_URL, "Other")
    theirs = await store.create_project(other, title="Theirs")
    foreign = client.post(
        f"/api/project/projects/{theirs.id}/close",
        headers=AUTH,
        json={"revision": 1, "reason": "x"},
    )
    assert foreign.status_code == 404


async def test_a_status_change_does_not_reopen_a_closed_akte(
    tools: ProjectTools, store: ProjectStore
) -> None:
    """Review finding: update_project set the status before its Verlauf line was written, so the
    event log saw "active" and let a closed Akte reopen without a reason, also from a page run's
    direct ``project.update``."""
    akte = await store.create_project(DEV_ADMIN_ID, title="Heater")
    closed = await store.close_project(DEV_ADMIN_ID, akte.id, revision=akte.revision, reason="ok")
    for status in ("active", "paused", "done", "dropped"):
        with pytest.raises(Invalid, match="closed"):
            await store.update_project(
                DEV_ADMIN_ID, akte.id, revision=closed.revision, status=status
            )
    page_run = replace(agent(), project_scope=akte.id)
    with pytest.raises(ToolError) as exc:
        await call(
            tools,
            "project.update",
            {"project_id": str(akte.id), "revision": closed.revision, "status": "active"},
            page_run,
        )
    assert exc.value.status == 422 and "closed" in exc.value.message
    assert (await store.get_project(DEV_ADMIN_ID, akte.id)).status == "closed"


async def test_a_stale_project_row_does_not_write_into_a_closed_akte(
    client: TestClient, store: ProjectStore
) -> None:
    """The event log reads the status again under the row lock: a writer that loaded the project
    before a close committed is refused too."""
    akte = await store.create_project(DEV_ADMIN_ID, title="Boiler")
    stale = await store.get_project(DEV_ADMIN_ID, akte.id)
    await store.close_project(DEV_ADMIN_ID, akte.id, revision=akte.revision, reason="ok")
    assert stale.status == "active"
    async with client.app.state.sessionmaker() as db:
        with pytest.raises(Invalid, match="closed"):
            await EventLog.record(db, DEV_ADMIN_ID, stale, "project.updated", payload={})
        await db.rollback()


def test_an_api_key_cannot_close_or_reopen(client: TestClient) -> None:
    """Closing and reopening on the page stand for the person's click (D138): a key, which an
    agent or a program could hold, is refused like on every other click route."""
    made = client.post("/api/project/projects", headers=AUTH, json={"title": "Bike"})
    assert made.status_code in (200, 201), made.text
    url = f"/api/project/projects/{made.json()['id']}"
    key = client.post("/api/keys", headers=AUTH, json={"name": "script"}).json()["key"]
    for action in ("close", "reopen"):
        r = client.post(
            f"{url}/{action}",
            headers={"Authorization": f"Bearer {key}"},
            json={"revision": 1, "reason": "x"},
        )
        assert r.status_code == 403 and r.json()["detail"]["code"] == "person_only", action
