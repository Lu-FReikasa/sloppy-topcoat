"""The Akten scope of an Ablage (D146): one click lets a chat's agent edit the entries of the
Ablage's open Akten without a card, each change with a reason in the Akte's Verlauf; everything else
stays a card."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from tests.conftest import AUTH
from topcoat_hub.models import (
    DEV_ADMIN_ID,
    AgentTask,
    Project,
    ProjectChangeSet,
    ProjectEvent,
    ProjectMandate,
    ProjectNode,
)
from topcoat_hub.project_changesets import SCHEMAS, ChangeSetStore, call_of
from topcoat_hub.project_mandates import ScopeRefused
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.project_tools import CARD_OPS, ProjectTools
from topcoat_hub.scope_dates import names_a_date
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


async def _run_said(client: TestClient, said: str) -> Caller:
    """A chat run whose person wrote ``said`` (AgentTask.person_text, issue 2.73)."""
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=task_id, user_id=DEV_ADMIN_ID, prompt=said, title="chat",
                         person_text=said))  # fmt: skip
        await db.commit()
    return Caller(
        DEV_ADMIN_ID, False, "agent", application="project", stage_writes=True, task_id=task_id
    )


@pytest.mark.parametrize(
    "said",
    [
        "bis Freitag bitte",
        "Frist 24.12.",
        "am 2026-12-24 erledigen",
        "morgen früh",
        "nächste Woche reicht",
        "in zwei Wochen",
        "Ende Dezember",
        "by May 3, deadline",
        "um 14:30",
    ],
)
def test_a_named_date_is_recognised(said: str) -> None:
    assert names_a_date(said)


@pytest.mark.parametrize(
    "said",
    ["Füge die Aufgabe „Karten schreiben“ hinzu, weil Weihnachten naht.", "you may add it", ""],
)
def test_a_reason_or_a_verb_is_no_date(said: str) -> None:
    assert not names_a_date(said)


async def test_under_the_scope_a_due_date_nobody_named_is_left_out(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    said = "Füge die Aufgabe „Karten schreiben“ hinzu, weil Weihnachten naht."
    run = await _run_said(client, said)
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        run,
        "project.node.create",
        {"project_id": str(akte), "kind": "task", "title": "Karten schreiben",
         "due_at": "2026-12-20T14:31:00Z", "reason": "Weihnachten naht"},
    )  # fmt: skip
    output = out["output"]
    assert output["applied"] is True and output["left_out"]["fields"] == ["due_at"]
    async with client.app.state.sessionmaker() as db:
        made = await db.scalar(
            select(ProjectNode).where(
                ProjectNode.project_id == akte, ProjectNode.title == "Karten schreiben"
            )
        )
    assert made is not None and made.due_at is None


async def test_under_the_scope_a_named_deadline_is_kept(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    run = await _run_said(client, "Neue Aufgabe Karten schreiben, bis 22.12.")
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        run,
        "project.node.create",
        {"project_id": str(akte), "kind": "task", "title": "Karten schreiben",
         "due_at": "2026-12-22T17:00:00+01:00", "reason": "Lu will Karten bis 22.12."},
    )  # fmt: skip
    assert out["output"]["applied"] is True and "left_out" not in out["output"]
    async with client.app.state.sessionmaker() as db:
        made = await db.scalar(
            select(ProjectNode).where(
                ProjectNode.project_id == akte, ProjectNode.title == "Karten schreiben"
            )
        )
    assert made is not None and made.due_at is not None


async def test_under_the_scope_an_unnamed_reschedule_and_a_dated_set_wait(
    client: TestClient,
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    tools = ProjectTools(client.app.state.sessionmaker)
    made = (await _create_task(client, akte, reason="anlegen"))["result"]
    run = await _run_said(client, "Schieb die Aufgabe Kabel bestellen, sie eilt nicht.")
    out = await tools.run_tool(
        run,
        "project.node.reschedule",
        {"node_id": made["id"], "revision": 1, "shift_days": 7, "reason": "eilt nicht"},
    )
    assert out["output"]["staged"] is True
    out = await tools.run_tool(
        run,
        "project.changeset.propose",
        {"project_id": str(akte), "summary": "Aufgabe aus dem Gespräch",
         "operations": [{"op": "create_node", "kind": "task", "title": "C",
                         "due_at": "2026-12-20T12:00:00Z"}]},
    )  # fmt: skip
    assert out["output"]["proposed"] is True and out["output"]["applied"] is False


async def test_the_one_chat_gets_the_planning_tools_through_more_the_akten_app_directly() -> None:
    """Census 2026-12-19: the planning tools were about 1,700 of the 6,600 tokens of the Akten in
    the one chat; there they wait behind project.more.*, the Akten application keeps them."""
    from topcoat_hub import project_tools

    chat = Caller(DEV_ADMIN_ID, False, "agent", application="chat", stage_writes=True)
    akten = Caller(DEV_ADMIN_ID, False, "agent", application="project")
    tools = ProjectTools(None)  # type: ignore[arg-type]
    in_chat = {t["capability"] for t in await tools.offer(chat)}
    in_app = {t["capability"] for t in await tools.offer(akten)}
    assert "project.plan.propose" not in in_chat and "project.plan.propose" in in_app
    assert "project.node.create" in in_chat and "project.more.run" in in_chat
    more = project_tools.META_SPECS["project.more.run"]["schema"]["properties"]["name"]["enum"]
    assert "project.plan.propose" in more


async def _task(client: TestClient, akte: uuid.UUID, title: str, **kwargs: Any) -> ProjectNode:
    store = ProjectStore(client.app.state.sessionmaker)
    return await store.create_node(DEV_ADMIN_ID, akte, kind="task", title=title, **kwargs)


async def _propose(client: TestClient, akte: uuid.UUID, *operations: dict[str, Any]) -> dict:
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        chat_run(),
        "project.changeset.propose",
        {"project_id": str(akte), "summary": "aus dem Gespräch", "operations": list(operations)},
    )
    return out["output"]


async def _call(client: TestClient, capability: str, **args: Any) -> dict:
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        chat_run(), capability, {**args, "reason": "aus dem Gespräch"}
    )
    return out["output"]


async def _title(client: TestClient, node: ProjectNode) -> str:
    return (await ProjectStore(client.app.state.sessionmaker).get_node(DEV_ADMIN_ID, node.id)).title


async def test_a_write_that_reaches_into_another_akte_waits_for_the_click(
    client: TestClient,
) -> None:
    """D146: other Ablagen are never covered. The set names the covered Akte as its project, its
    operations or a task's blockers a node somewhere else."""
    ablage, akte = await _ablage_with_akte(client)
    _, foreign_akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    own = await _task(client, akte, "Hier")
    foreign = await _task(client, foreign_akte, "Dort")
    lines = len(await _events(client, foreign_akte, "node.updated"))

    out = await _propose(client, akte, {"op": "update_node", "node": str(foreign.id),
                                        "title": "Geändert"})  # fmt: skip
    assert out["proposed"] is True and out["applied"] is False
    async with client.app.state.sessionmaker() as db:
        row = await db.get(ProjectChangeSet, uuid.UUID(out["change_set_id"]))
    assert row is not None and row.status == "pending"  # the person can still click it
    assert await _title(client, foreign) == "Dort"
    out = await _propose(client, akte, {"op": "update_node", "node": str(own.id),
                                        "depends_on": [str(foreign.id)]})  # fmt: skip
    assert out["applied"] is False
    out = await _call(client, "project.node.update", node_id=str(own.id), revision=own.revision,
                      depends_on=[str(foreign.id)])  # fmt: skip
    assert out["staged"] is True
    out = await _call(client, "project.node.create", project_id=str(akte), kind="task",
                      title="Neu", depends_on=[str(foreign.id)])  # fmt: skip
    assert out["staged"] is True
    assert len(await _events(client, foreign_akte, "node.updated")) == lines
    assert not await _events(client, foreign_akte, "relation.added")
    assert not await _events(client, akte, "mandate.used")


async def test_ending_a_blocker_of_another_akte_waits_for_the_click(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _, foreign_akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    foreign = await _task(client, foreign_akte, "Dort")
    own = await _task(client, akte, "Hier", depends_on=[foreign.id])
    out = await _call(client, "project.node.update", node_id=str(own.id), revision=own.revision,
                      depends_on=[])  # fmt: skip
    assert out["staged"] is True
    # inside the Akte the same field is covered
    near = await _task(client, akte, "Daneben")
    last = await _task(client, akte, "Danach")
    out = await _call(client, "project.node.update", node_id=str(last.id), revision=last.revision,
                      depends_on=[str(near.id)])  # fmt: skip
    assert out["applied"] is True


async def test_dropping_a_task_and_relating_two_stay_a_card(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    a, b = await _task(client, akte, "A"), await _task(client, akte, "B")
    out = await _call(client, "project.node.update", node_id=str(a.id), revision=a.revision,
                      status="dropped")  # fmt: skip
    assert out["staged"] is True
    for op in (
        {"op": "set_status", "node": str(a.id), "status": "dropped"},
        {"op": "relate", "node": str(a.id), "other": str(b.id), "kind": "related"},
    ):
        assert (await _propose(client, akte, op))["applied"] is False
    done = await _propose(client, akte, {"op": "set_status", "node": str(a.id), "status": "done"})
    assert done["applied"] is True


async def test_an_ablage_has_one_scope_and_taking_it_back_leaves_none(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    first, second = _give_scope(client, ablage), _give_scope(client, ablage)
    listed = client.get(f"/api/project/projects/{ablage}/mandates", headers=AUTH).json()
    assert {m["id"]: m["state"] for m in listed["mandates"]} == {
        first["id"]: "revoked",
        second["id"]: "active",
    }
    async with client.app.state.sessionmaker() as db:  # two in force, from before this rule
        row = await db.get(ProjectMandate, uuid.UUID(first["id"]))
        assert row is not None
        row.revoked_at = None
        await db.commit()
    client.post(f"/api/project/mandates/{second['id']}/revoke", headers=AUTH)
    store = ProjectStore(client.app.state.sessionmaker)
    assert await store.akten_scope_for(DEV_ADMIN_ID, akte) is None


async def test_a_scope_taken_back_during_the_write_leaves_a_card_and_no_write(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    mandate = _give_scope(client, ablage)
    found = await ProjectStore(client.app.state.sessionmaker).akten_scope_for(DEV_ADMIN_ID, akte)
    assert found is not None
    client.post(f"/api/project/mandates/{mandate['id']}/revoke", headers=AUTH)

    async def stale(*_: Any) -> Any:
        return found  # read just before the person took it back

    monkeypatch.setattr(ProjectStore, "akten_scope_for", stale)
    assert (await _create_task(client, akte, reason="x"))["staged"] is True
    out = await _propose(client, akte, {"op": "create_node", "kind": "task", "title": "S"})
    assert out["applied"] is False
    assert not await _events(client, akte, "node.created")
    assert not await _events(client, akte, "changeset.applied")


async def test_a_closed_ablage_or_an_akte_moved_away_ends_the_use(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    other, _ = await _ablage_with_akte(client)
    mandate = _give_scope(client, ablage)
    store = ProjectStore(client.app.state.sessionmaker)
    row = await store.get_project(DEV_ADMIN_ID, akte)
    await store.update_project(DEV_ADMIN_ID, akte, revision=row.revision, parent_id=other)
    with pytest.raises(ScopeRefused):
        await store.use_akten_scope(
            DEV_ADMIN_ID, uuid.UUID(mandate["id"]), akte, what="x", reason="y"
        )
    _give_scope(client, other)
    assert await store.akten_scope_for(DEV_ADMIN_ID, akte) is not None
    async with client.app.state.sessionmaker() as db:
        await db.execute(update(Project).where(Project.id == other).values(status="closed"))
        await db.commit()
    assert await store.akten_scope_for(DEV_ADMIN_ID, akte) is None


async def test_a_reminder_at_an_unnamed_time_waits_and_a_failed_set_is_the_agent_s(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    a = await _task(client, akte, "A")
    reminder = {"op": "reminder", "node": str(a.id), "at": "2027-01-04T09:00:00Z"}
    assert (await _propose(client, akte, reminder))["applied"] is False
    real = ChangeSetStore._claim

    async def changed_meanwhile(self: ChangeSetStore, user_id: uuid.UUID, row: Any) -> None:
        await real(self, user_id, row)
        await ProjectStore(self.sm).update_node(
            DEV_ADMIN_ID, a.id, revision=a.revision, title="Von Hand"
        )

    monkeypatch.setattr(ChangeSetStore, "_claim", changed_meanwhile)
    with pytest.raises(ToolError):
        await _propose(client, akte, {"op": "update_node", "node": str(a.id),
                                      "revision": a.revision, "title": "Vom Agenten"})  # fmt: skip
    [failed] = await _events(client, akte, "changeset.refused")
    assert failed.actor_kind == "agent"
    assert await _title(client, a) == "Von Hand"


async def test_a_new_task_under_the_scope_passes_the_checks_of_a_plan(client: TestClient) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    out = await _create_task(client, akte, reason="fehlt")
    assert "- [ ] Kabel bestellen" in out["result"]["body"]


async def test_a_chat_run_without_the_stage_mark_still_only_prepares(client: TestClient) -> None:
    _, akte = await _ablage_with_akte(client)
    unmarked = Caller(DEV_ADMIN_ID, False, "agent", application="chat", task_id=uuid.uuid4())
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        unmarked,
        "project.node.create",
        {"project_id": str(akte), "kind": "task", "title": "Kabel bestellen"},
    )
    assert out["output"]["staged"] is True
    assert not await _events(client, akte, "node.created")


async def test_no_operation_of_a_set_reaches_a_node_of_another_akte(client: TestClient) -> None:
    """The scope sees a foreign write by the line it adds to the other Verlauf. An operation that
    wrote without a line would pass unseen, so every one that the scope covers is tried here; a
    new operation needs its own entry."""
    ablage, akte = await _ablage_with_akte(client)
    _, foreign_akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)
    store = ProjectStore(client.app.state.sessionmaker)
    topic = await store.create_node(DEV_ADMIN_ID, foreign_akte, kind="topic", title="Thema")
    old, new = [
        await store.create_node(
            DEV_ADMIN_ID, foreign_akte, kind="report", report_kind="note", title=title
        )
        for title in ("Alt", "Neu")
    ]
    task = await _task(client, foreign_akte, "Dort", fields={"due_at": "2027-01-01T00:00:00Z"})
    label = await store.create_label(DEV_ADMIN_ID, title=f"L{uuid.uuid4().hex[:6]}")
    await store.set_node_labels(DEV_ADMIN_ID, task.id, add=[label.id])
    node = str(task.id)
    foreign: dict[str, dict[str, Any]] = {
        "create_node": {"kind": "task", "title": "Neu", "depends_on": [node]},
        "update_node": {"node": node, "body": "Anders"},
        "move_node": {"node": node, "parent": str(topic.id)},
        "set_status": {"node": node, "status": "done"},
        "schedule": {"node": node, "due_at": None},
        "label": {"node": node, "labels": ["dringend"]},
        "unlabel": {"node": node, "labels": [label.title]},
        "reminder": {"node": node, "relative_to": "due", "offset_seconds": -60},
        "supersede_report": {"old": str(old.id), "by": str(new.id)},
    }
    assert set(foreign) == set(SCHEMAS) - CARD_OPS
    for name, args in foreign.items():
        out = await _propose(client, akte, {"op": name, **args})
        assert out["proposed"] is True and out["applied"] is False, name
    assert not await _events(client, akte, "mandate.used")
    assert (await store.get_node(DEV_ADMIN_ID, task.id)).revision == task.revision


async def test_a_database_error_under_the_scope_leaves_the_set_waiting(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ablage, akte = await _ablage_with_akte(client)
    _give_scope(client, ablage)

    async def deadlock(*_: Any, **__: Any) -> None:
        raise OperationalError("select 1", {}, Exception("deadlock detected"))

    monkeypatch.setattr(ProjectStore, "use_akten_scope", deadlock)
    with pytest.raises(OperationalError):
        await _propose(client, akte, {"op": "create_node", "kind": "task", "title": "S"})
    async with client.app.state.sessionmaker() as db:
        states = list(
            await db.scalars(
                select(ProjectChangeSet.status).where(ProjectChangeSet.project_id == akte)
            )
        )
    assert states == ["pending"]
    assert not await _events(client, akte, "node.created")
