"""New issues that run by themselves (auto_issues.py, D165)."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from topcoat_hub import auto_issues, project_issues
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.project_events import PERSON
from topcoat_hub.project_runs import ProgramsBusy
from topcoat_hub.project_store import ProjectStore


async def test_new_issues_go_one_after_the_other_to_a_plan_and_old_ones_stay(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs  # type: ignore[attr-defined]
    store = ProjectStore(client.app.state.sessionmaker, PERSON)  # type: ignore[attr-defined]
    await store.create_project(USER, title=project_issues.DEFAULT_PROJECT)
    first, _ = await project_issues.file_issue(store, USER, "the first thing is broken")
    second, _ = await project_issues.file_issue(store, USER, "another part looks wrong")
    # an issue from before carries no mark
    old, _ = await project_issues.file_issue(
        store, USER, "an old report", run=dict(project_issues.ISSUE_RUN)
    )
    assert (first.run or {})["auto"] == "investigate"
    started: list[tuple[uuid.UUID, str | None]] = []
    busy = [True]
    plans: set[uuid.UUID] = set()

    async def start_node(user_id: uuid.UUID, node_id: uuid.UUID, **kw: Any) -> None:
        if busy.pop() if busy else False:
            raise ProgramsBusy("too many runs are going")
        started.append((node_id, kw.get("program")))
        await runs._store.set_run(
            user_id, node_id, status="in_progress", task_id=None, reason="test"
        )

    async def issue_plan(_user: uuid.UUID, node_id: uuid.UUID) -> dict[str, Any] | None:
        return {"steps": []} if node_id in plans else None

    async def ended(node_id: uuid.UUID) -> None:
        await runs._store.set_run(USER, node_id, status="in_review", task_id=None, reason="test")

    async def stage(node_id: uuid.UUID) -> str | None:
        node, _ = await store_of.load(USER, node_id)
        return (node.run or {}).get("auto")

    runs.start_node, runs.issue_plan = start_node, issue_plan
    store_of = runs._store
    await auto_issues.advance(runs, USER)  # no free place: it stays first in line
    assert started == [] and await stage(first.id) == "investigate"
    await auto_issues.advance(runs, USER)
    await auto_issues.advance(runs, USER)  # its run goes: nothing else starts
    assert started == [(first.id, None)] and await stage(first.id) == "plan"
    await ended(first.id)
    plans.add(first.id)
    await auto_issues.advance(runs, USER)
    assert started[-1] == (first.id, "issue_plan") and await stage(first.id) == "drafting"
    await ended(first.id)
    await auto_issues.advance(runs, USER)  # the first is through: the second starts
    assert await stage(first.id) is None and started[-1] == (second.id, None)
    await ended(second.id)  # it ends without a plan
    await auto_issues.advance(runs, USER)
    assert await stage(second.id) is None and len(started) == 3
    assert old.id not in [n for n, _ in started]
