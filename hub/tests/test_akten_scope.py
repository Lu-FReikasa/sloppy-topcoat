"""The Akten scope of an Ablage (D146): one click lets a chat's agent edit the entries of the
Ablage's open Akten without a card, each change with a reason in the Akte's Verlauf; everything else
stays a card."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.conftest import AUTH
from topcoat_hub.models import DEV_ADMIN_ID, ProjectChangeSet, ProjectEvent, ProjectNode
from topcoat_hub.project_changesets import call_of
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.project_tools import ProjectTools
from topcoat_hub.tools import Caller, ToolError


def chat_run() -> Caller:
    return Caller(
        DEV_ADMIN_ID, False, "agent", application="project", stage_writes=True,
        task_id=uuid.uuid4(),
    )  # fmt: skip


async def _ablage_with_akte(client: TestClient) -> tuple[uuid.UUID, uuid.UUID]:
    store = ProjectStore(client.app.state.sessionmaker)
    tag = uuid.uuid4().hex[:8]
    ablage = await store.create_project(DEV_ADMIN_ID, title=f"Ablage {tag}")
    akte = await store.create_project(DEV_ADMIN_ID, title=f"Akte {tag}", parent_id=ablage.id)
    return ablage.id, akte.id


def _give_scope(client: TestClient, ablage_id: uuid.UUID) -> dict:
    r = client.post(
        f"/api/project/projects/{ablage_id}/akten-scope",
        json={"days": 30, "text": "Akten pflegen"},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    return r.json()["mandate"]


async def _create_task(client: TestClient, akte_id: uuid.UUID, **extra: str) -> dict:
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        chat_run(),
        "project.node.create",
        {"project_id": str(akte_id), "kind": "task", "title": "Kabel bestellen", **extra},
    )
    return out["output"]


async def _events(client: TestClient, akte_id: uuid.UUID, kind: str) -> list[ProjectEvent]:
    async with client.app.state.sessionmaker() as db:
        rows = await db.scalars(
            select(ProjectEvent).where(
                ProjectEvent.project_id == akte_id, ProjectEvent.kind == kind
            )
        )
        return list(rows)


async def test_without_a_scope_a_chat_write_waits_for_the_click(client: TestClient) -> None:
    _, akte = await _ablage_with_akte(client)
    out = await _create_task(client, akte, reason="Lu wants it")
    assert out["staged"] is True and out["applied"] is False


async def test_under_the_scope_a_write_with_a_reason_is_made_and_its_reason_kept(
    client: TestClient,
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    mandate = _give_scope(client, ablage)
    assert mandate["state"] == "active" and mandate["repo"] == ""
    assert "other Ablagen" in mandate["not_covered"]
    out = await _create_task(client, akte, reason="  Der Router braucht ein neues Kabel. ")
    assert out["applied"] is True and out["under_scope"] is True
    async with client.app.state.sessionmaker() as db:
        made = await db.scalar(
            select(ProjectNode).where(
                ProjectNode.project_id == akte, ProjectNode.title == "Kabel bestellen"
            )
        )
    assert made is not None
    [used] = await _events(client, akte, "mandate.used")
    assert used.reason == "Der Router braucht ein neues Kabel."
    assert used.actor_kind == "agent" and used.payload["what"] == "project.node.create"
    [created] = await _events(client, akte, "node.created")
    assert created.actor_kind == "agent"
    listed = client.get(f"/api/project/projects/{ablage}/mandates", headers=AUTH).json()
    assert listed["mandates"][0]["uses"] == 1


async def test_under_the_scope_a_write_without_a_reason_is_refused_with_the_retry(
    client: TestClient,
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    with pytest.raises(ToolError) as refused:
        await _create_task(client, akte)
    assert refused.value.code == "reason_required" and "`reason`" in refused.value.message


async def test_structure_stays_a_card_and_keeps_its_own_reason(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        chat_run(),
        "project.close",
        {"project_id": str(akte), "revision": 1, "reason": "erledigt"},
    )
    assert out["output"]["staged"] is True
    async with client.app.state.sessionmaker() as db:
        row = await db.get(ProjectChangeSet, uuid.UUID(out["output"]["change_id"]))
    assert call_of(row)[1]["reason"] == "erledigt"


async def test_a_closed_akte_another_ablage_and_a_revoked_scope_are_not_covered(
    client: TestClient,
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    other_ablage, other_akte = await _ablage_with_akte(client)
    mandate = _give_scope(client, ablage)
    assert (await _create_task(client, other_akte, reason="x"))["staged"] is True
    store = ProjectStore(client.app.state.sessionmaker)
    closed = await store.create_project(DEV_ADMIN_ID, title=f"Zu {uuid.uuid4().hex[:6]}",
                                        parent_id=ablage)  # fmt: skip
    await store.close_project(DEV_ADMIN_ID, closed.id, revision=1, reason="fertig")
    assert await store.akten_scope_for(DEV_ADMIN_ID, closed.id) is None
    assert await store.akten_scope_for(DEV_ADMIN_ID, ablage) is None  # the Ablage itself
    r = client.post(f"/api/project/mandates/{mandate['id']}/revoke", headers=AUTH)
    assert r.status_code == 200 and r.json()["mandate"]["state"] == "revoked"
    assert (await _create_task(client, akte, reason="x"))["staged"] is True
    assert other_ablage != ablage


async def test_a_scope_belongs_to_an_ablage_not_to_an_akte(client: TestClient) -> None:
    _, akte = await _ablage_with_akte(client)
    r = client.post(f"/api/project/projects/{akte}/akten-scope", json={}, headers=AUTH)
    assert r.status_code == 422


async def test_a_set_with_a_summary_is_applied_and_one_that_archives_waits(
    client: TestClient,
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    tools = ProjectTools(client.app.state.sessionmaker)
    out = await tools.run_tool(
        chat_run(),
        "project.changeset.propose",
        {
            "project_id": str(akte),
            "title": "Aufräumen",
            "summary": "Zwei Aufgaben aus dem Gespräch",
            "operations": [
                {"op": "create_node", "kind": "task", "title": "A"},
                {"op": "create_node", "kind": "task", "title": "B"},
            ],
        },
    )
    assert out["output"]["applied"] is True
    [used] = await _events(client, akte, "mandate.used")
    assert used.reason == "Zwei Aufgaben aus dem Gespräch"
    async with client.app.state.sessionmaker() as db:
        node = await db.scalar(
            select(ProjectNode).where(ProjectNode.project_id == akte, ProjectNode.title == "A")
        )
    out = await tools.run_tool(
        chat_run(),
        "project.changeset.propose",
        {
            "project_id": str(akte),
            "summary": "weg damit",
            "operations": [{"op": "archive", "node": str(node.id)}],
        },
    )
    assert out["output"]["proposed"] is True and out["output"]["applied"] is False


def test_the_loop_hands_a_call_s_reason_to_the_project_tools_only() -> None:
    """The native protocol takes ``reason`` out of the arguments (parse_native); a project call gets
    it back as input (live 2026-12-19: the model gave a reason and the scope never saw it)."""
    from topcoat_hub.agent_loop import _with_reason
    from topcoat_hub.agent_prompts import ToolAction
    from topcoat_hub.project_tools import PROJECT_NODE_ID

    write = ToolAction("project", "project.node.create", {"title": "A"}, "weil Lu es will")
    assert _with_reason(str(PROJECT_NODE_ID), write)["reason"] == "weil Lu es will"
    assert "reason" not in _with_reason(str(uuid.uuid4()), write)
    own = ToolAction("project", "project.close", {"reason": "erledigt"}, "Abschluss")
    assert _with_reason(str(PROJECT_NODE_ID), own)["reason"] == "erledigt"
