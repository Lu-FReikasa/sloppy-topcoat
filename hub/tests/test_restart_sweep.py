"""What a restart cut off (restart_sweep.py): no row stays "in progress" with nobody working on it,
and an action that may have reached a machine never runs again by itself."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select
from sqlalchemy.types import String

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_issue_fixes import GOOD, FakeTools, _issue, _service, settled
from tests.test_project_changesets import TREE
from topcoat_hub import restart_sweep
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.models import (
    AgentProposal,
    AgentStep,
    AgentTask,
    Base,
    KnowledgeSource,
    ProjectChangeSet,
    ReleaseBuild,
)
from topcoat_hub.project_changesets import ChangeSetStore
from topcoat_hub.project_store import ProjectStore

# Every state column of the database: its in-progress states and who ends them after a restart
# ("" = none of its states says that somebody works on the row now). A new column fails the test
# below until its line is here.
SWEEP = "restart_sweep.sweep"
STATE_COLUMNS: dict[str, tuple[str, str]] = {
    "agent_proposals.status": ("running", SWEEP),
    "agent_tasks.status": ("queued, running", "AgentService.recover, RunService.settle_cut_runs"),
    "chat_digests.status": ("", ""),
    "check_runs.status": ("planning, running", "check_run._stale and PLANNING_LOST, by age"),
    "check_runs.verdict_state": ("wording", "check_run.WORDING_LOST, by age"),
    "handovers.status": ("sent", "HandoverService: follows its agent task"),
    "inventory_items.state": ("", ""),
    "inventory_nodes.status": ("", ""),
    "issue_fix_films.state": ("filming", "FilmService.view reads it as failed without its task"),
    "issue_fixes.state": ("applying, testing, queued", f"{SWEEP}; resume; follow_rollouts"),
    "knowledge_sources.status": ("indexing", SWEEP),
    "memory_items.status": ("", ""),
    "memory_proposals.status": ("", ""),
    "memory_questions.status": ("", ""),
    "memory_reports.status": ("", ""),
    "memory_runs.status": ("running", "memory_store.sweep_orphaned_runs"),
    "memory_versions.status": ("", ""),
    "messages.status": ("running", "chat_runs.sweep_interrupted"),
    "model_transfers.status": ("pending, running", "TransferCoordinator.sweep_interrupted"),
    "nodes.state": ("online", "NodeService.mark_all_offline"),
    "orders.status": ("queued, running", "MessageService: follows its agent task; settle_unheard"),
    "personas.status": ("", ""),
    "project_batches.status": ("active", "RunService.kick_all"),
    "project_chains.status": ("", ""),
    "project_change_sets.status": ("running", SWEEP),
    "project_nodes.msg_state": (
        "queued, running",
        "MessageService: follows its agent task; settle_unheard",
    ),
    "project_nodes.status": ("in_progress", "RunService: follows its agent task"),
    "projects.status": ("", ""),
    "release_builds.state": ("requested, building", SWEEP),
    "reports.status": ("", ""),
    "turn_filings.state": ("", ""),
}


def test_every_state_column_names_who_ends_its_in_progress_states() -> None:
    found = {
        f"{table.name}.{column.name}"
        for table in Base.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, String)
        and (column.name in ("status", "state") or column.name.endswith(("_state", "_status")))
    }
    assert found == set(STATE_COLUMNS)


async def _sweep(client: TestClient) -> dict[str, int]:
    state = client.app.state
    return await restart_sweep.sweep(state.sessionmaker, state.releases)


def _card(**kw: Any) -> AgentProposal:
    return AgentProposal(
        id=uuid.uuid4(), user_id=USER, node_name="node-amd", capability="docker.restart",
        input={"container": "web"}, reason="r", effect="e", who_notices="w", way_back="b",
        evidence=[], content_hash="x", expires_at=datetime.now(UTC) + timedelta(hours=1), **kw,
    )  # fmt: skip


@pytest.mark.asyncio
async def test_a_cut_off_card_ends_as_unknown_and_cannot_be_clicked_again(
    client: TestClient,
) -> None:
    client.app.state.settings.proposals_enabled = True
    task = AgentTask(id=uuid.uuid4(), user_id=USER, prompt="p", title="t", status="done")
    async with client.app.state.sessionmaker() as db:
        db.add(task)
        await db.flush()
        cut, waiting = _card(status="running", task_id=task.id), _card(status="pending")
        db.add_all([cut, waiting])
        await db.commit()
    await _sweep(client)
    async with client.app.state.sessionmaker() as db:
        row = await db.get(AgentProposal, cut.id)
        assert row.status == "failed" and row.result["error"]["code"] == "unknown"
        assert "please check" in row.result["error"]["message"]
        assert (await db.get(AgentProposal, waiting.id)).status == "pending"
        steps = list(await db.scalars(select(AgentStep).where(AgentStep.task_id == task.id)))
    assert len(steps) == 1 and "outcome unknown" in str(steps[0].data)
    again = client.post(f"/api/agent/proposals/{cut.id}/execute", headers=AUTH)
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_a_cut_off_set_waits_again_and_a_single_change_ends_as_unknown(
    client: TestClient,
) -> None:
    """A set is applied and marked in one transaction, so "running" means nothing was written. A
    single change runs through its tool, which may have written."""
    sm = client.app.state.sessionmaker
    store, sets = ProjectStore(sm), ChangeSetStore(sm)
    project = await store.create_project(USER, title=f"Cut {uuid.uuid4().hex[:6]}")
    whole = await sets.propose(USER, project.id, TREE)
    single = await sets.stage_call(USER, None, project.id, "project.node.create", {"a": 1}, {})
    async with sm() as db:
        for row in (whole, single):
            (await db.get(ProjectChangeSet, row.id)).status = "running"
        await db.commit()
    await _sweep(client)
    single = await sets.get(USER, single.id)
    assert single.status == "failed" and single.result["error"] == "unknown"
    assert single.decided_at is not None
    assert (await sets.get(USER, whole.id)).status == "pending"
    assert (await sets.apply(USER, whole.id)).status == "applied"


@pytest.mark.asyncio
async def test_a_cut_off_fix_ends_as_unknown_and_nothing_applies_it_again(
    client: TestClient,
) -> None:
    issue = await _issue(client)
    tools = FakeTools()
    service = _service(client, tools)
    fixes = {}
    for name, state, tests in (
        ("applying", "applying", None),
        ("no job", "testing", {"job_id": "", "state": "running"}),
        ("followed", "testing", {"job_id": "j1", "state": "running"}),
    ):
        fix = await service.create(USER, issue.id, None, name, GOOD["edits"], GOOD["files"])
        fixes[name] = (await service._set(fix.id, state=state, tests=tests)).id
    await _sweep(client)
    for name in ("applying", "no job"):
        row = await service.get(USER, fixes[name])
        assert row.state == "failed" and "unknown" in (row.error or ""), name
    assert (await service.get(USER, fixes["followed"])).state == "testing"  # resume() follows it
    await service.self_test(retry_infra=True)
    await settled(service)
    assert tools.calls == [] and service.runs.started == []


@pytest.mark.asyncio
async def test_a_cut_off_release_build_no_longer_refuses_new_ones(client: TestClient) -> None:
    build = ReleaseBuild(
        id=uuid.uuid4(), user_id=USER, application="admin", kind="hub_image", ref="main",
        state="building",
    )  # fmt: skip
    async with client.app.state.sessionmaker() as db:
        db.add(build)
        await db.commit()
    await _sweep(client)
    async with client.app.state.sessionmaker() as db:
        row = await db.get(ReleaseBuild, build.id)
    assert row.state == "failed" and "restarted" in row.error and row.finished_at is not None


def test_the_start_of_the_hub_runs_the_sweep(app: FastAPI) -> None:
    """A source left "indexing" refused every new index with 409."""
    source = uuid.uuid4()
    engine = create_engine(TEST_DB_URL)
    with engine.begin() as conn:
        conn.execute(
            insert(KnowledgeSource).values(
                id=source, user_id=USER, name="Notes", kind="upload", node_name="", root="",
                status="indexing",
            )
        )  # fmt: skip
    engine.dispose()
    with TestClient(app) as client:
        shown = client.get(f"/api/knowledge/sources/{source}", headers=AUTH).json()
        assert shown["status"] == "error" and "interrupted" in shown["error"]
        again = client.post(f"/api/knowledge/sources/{source}/reindex", headers=AUTH)
        assert again.status_code == 200, again.text
