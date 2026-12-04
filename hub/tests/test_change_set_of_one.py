"""A single change is a change set of one call (X4, D83 over D43): one stored object, one hash, one
claim; the old ``/api/project/changes`` view went with #348."""

import importlib.util
import json
import pathlib
import uuid
from datetime import UTC, datetime, timedelta
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.project_changesets import (
    ChangeSetStore,
    call_of,
    call_preview,
    content_hash,
    is_call,
)
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.project_tools import ProjectTools
from topcoat_hub.tools import Caller

MIGRATION = (
    pathlib.Path(__file__).parent.parent / "migrations" / "versions" / "xs01_change_set_of_one.py"
)


def chat_run(task_id: uuid.UUID) -> Caller:
    return Caller(
        DEV_ADMIN_ID, False, "agent", application="project", stage_writes=True, task_id=task_id
    )


async def _prepare(client: TestClient, task: uuid.UUID) -> tuple[uuid.UUID, str]:
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(DEV_ADMIN_ID, title=f"One {uuid.uuid4().hex[:8]}")
    out = await ProjectTools(client.app.state.sessionmaker).run_tool(
        chat_run(task),
        "project.update",
        {"project_id": str(project.id), "revision": 1, "status": "paused"},
    )
    return project.id, str(out["output"]["change_id"])


async def test_the_change_set_api_applies_a_single_change_through_its_tool(
    client: TestClient,
) -> None:
    task = uuid.uuid4()
    project_id, change = await _prepare(client, task)
    # /changesets lists the single change as a set of one, with its card's data (step 2)
    [listed] = client.get(f"/api/project/changesets?task_id={task}", headers=AUTH).json()[
        "change_sets"
    ]
    assert listed["id"] == change and listed["operations"][0]["capability"] == "project.update"
    assert listed["preview"][0]["call"]["fields"] == {"status": "paused"}
    assert listed["preview"][0]["lines"] == []
    read = client.get(f"/api/project/changesets/{change}", headers=AUTH).json()
    assert read["operations"][0]["op"] == "call" and read["project_id"] == str(project_id)

    done = client.post(
        f"/api/project/changesets/{change}/apply", headers=AUTH, json={"selection": [0]}
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "applied" and done.json()["applied"] == [0]
    project = await ProjectStore(client.app.state.sessionmaker).get_project(
        DEV_ADMIN_ID, project_id
    )
    assert project.status == "paused"
    # decided once: a second click finds it applied
    again = client.post(
        f"/api/project/changesets/{change}/apply", headers=AUTH, json={"selection": [0]}
    )
    assert again.status_code == 409


async def test_a_changed_call_fails_its_hash_and_is_not_run(client: TestClient) -> None:
    task = uuid.uuid4()
    project_id, change = await _prepare(client, task)
    async with client.app.state.sessionmaker() as db:
        await db.execute(
            text(
                "UPDATE project_change_sets SET operations = jsonb_set(operations, "
                "'{0,input,status}', '\"dropped\"') WHERE id = :id"
            ),
            {"id": uuid.UUID(change)},
        )
        await db.commit()
    tampered = client.post(
        f"/api/project/changesets/{change}/apply", headers=AUTH, json={"selection": [0]}
    )
    assert tampered.status_code == 409 and tampered.json()["detail"]["error"] == "tampered"
    project = await ProjectStore(client.app.state.sessionmaker).get_project(
        DEV_ADMIN_ID, project_id
    )
    assert project.status == "active"


async def test_a_set_of_operations_is_no_single_change(client: TestClient) -> None:
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(DEV_ADMIN_ID, title=f"Set {uuid.uuid4().hex[:8]}")
    task = uuid.uuid4()
    row = await ChangeSetStore(client.app.state.sessionmaker).propose(
        DEV_ADMIN_ID,
        project.id,
        [{"op": "create_node", "kind": "topic", "title": "Topic"}],
        task_id=task,
    )
    assert not is_call(row)


async def test_a_call_outside_a_project_is_refused_without_a_line_in_any_akte(
    client: TestClient,
) -> None:
    sets = ChangeSetStore(client.app.state.sessionmaker)
    task = uuid.uuid4()
    row = await sets.stage_call(
        DEV_ADMIN_ID, task, None, "project.create", {"title": "Elsewhere"}, {"fields": {}}
    )
    assert row.project_id is None and row.content_hash == content_hash("None", row.operations)
    refused = client.post(f"/api/project/changesets/{row.id}/refuse", headers=AUTH)
    assert refused.status_code == 200 and refused.json()["status"] == "refused"


async def test_the_migration_copies_waiting_and_recent_single_changes(client: TestClient) -> None:
    spec = importlib.util.spec_from_file_location("xs01_change_set_of_one", MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.down_revision == "cn01_card_nonces"

    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(DEV_ADMIN_ID, title=f"Old {uuid.uuid4().hex[:8]}")
    node = await store.create_node(DEV_ADMIN_ID, project.id, kind="topic", title="T")
    now = datetime.now(UTC)
    rows = {
        "waiting": (
            "project.update",
            {"project_id": str(project.id), "revision": 1},
            "pending",
            90,
        ),
        "node": ("project.node.update", {"node_id": str(node.id), "revision": 1}, "refused", 2),
        "old": ("project.update", {"project_id": str(project.id), "revision": 1}, "applied", 90),
    }
    ids = {name: uuid.uuid4() for name in rows}
    engine = create_engine(TEST_DB_URL)
    with engine.begin() as conn:
        # the old table went with #348 (xc01): made again here for the copy, then dropped
        conn.execute(
            text(
                "CREATE TABLE project_changes (id uuid PRIMARY KEY, user_id uuid, task_id uuid, "
                "capability varchar(60) NOT NULL, input jsonb NOT NULL, preview jsonb NOT NULL, "
                "content_hash varchar(64) NOT NULL, status varchar(10) NOT NULL, result jsonb, "
                "created_at timestamptz NOT NULL DEFAULT now(), decided_at timestamptz)"
            )
        )
        for name, (capability, args, status, age) in rows.items():
            at = now - timedelta(days=age)
            conn.execute(
                text(
                    "INSERT INTO project_changes (id, user_id, task_id, capability, input, "
                    "preview, content_hash, status, result, created_at, decided_at) VALUES "
                    "(:id, :u, :t, :c, CAST(:i AS jsonb), CAST(:p AS jsonb), 'x', :s, NULL, "
                    ":at, :d)"
                ),
                {
                    "id": ids[name], "u": DEV_ADMIN_ID, "t": uuid.uuid4(), "c": capability,
                    "i": json.dumps(args), "p": json.dumps({"target": name}), "s": status,
                    "at": at, "d": None if status == "pending" else at,
                },
            )  # fmt: skip
        with (
            mock.patch.object(module.op, "alter_column", lambda *a, **k: None),
            mock.patch.object(module.op, "get_bind", lambda: conn),
        ):
            module.upgrade()
        conn.execute(text("DROP TABLE project_changes"))
    engine.dispose()

    sets = ChangeSetStore(client.app.state.sessionmaker)
    waiting = await sets.get(DEV_ADMIN_ID, ids["waiting"])  # the same id: a card keeps working
    assert is_call(waiting) and waiting.status == "pending" and waiting.project_id == project.id
    assert call_of(waiting)[0] == "project.update"
    assert call_preview(waiting) == {"target": "waiting"}
    # the hash is a set's hash: a click on the copied change passes the check
    assert waiting.content_hash == content_hash(str(project.id), waiting.operations)
    moved = await sets.get(DEV_ADMIN_ID, ids["node"])
    assert moved.status == "refused" and moved.project_id == project.id  # by its node
    async with client.app.state.sessionmaker() as db:
        old = await db.scalar(
            text("SELECT count(*) FROM project_change_sets WHERE id = :id"), {"id": ids["old"]}
        )
    assert old == 0  # decided more than 30 days ago: history, not copied


async def test_the_answer_counts_single_changes_and_sets_once_each(client: TestClient) -> None:
    """The chat's answer after a check holds a claimed change against what waits for a click;
    the split into two kinds once made it miss one (chat_engine/answer.py)."""
    from topcoat_hub.chat_engine.answer import _prepared_changes

    task = uuid.uuid4()
    project_id, change = await _prepare(client, task)
    sets = ChangeSetStore(client.app.state.sessionmaker)
    whole = await sets.propose(
        DEV_ADMIN_ID, project_id, [{"op": "create_node", "kind": "topic", "title": "T"}],
        task_id=task,
    )  # fmt: skip
    singles, waiting = await _prepared_changes(
        client.app.state.sessionmaker, "UTC", DEV_ADMIN_ID, task
    )
    assert [str(s.id) for s in singles] == [change]  # the card's buttons: the single change
    assert sorted(str(w.id) for w in waiting) == sorted([change, str(whole.id)])


async def test_only_the_owners_click_decides_a_single_change_on_the_set_routes(
    client: TestClient,
) -> None:
    task = uuid.uuid4()
    project_id, change = await _prepare(client, task)
    _, other = make_user(TEST_DB_URL, "trudy")
    # a key never applies (D15), and another person's set is not found for her
    applied = client.post(f"/api/project/changesets/{change}/apply", headers=other, json={})
    assert applied.status_code == 403
    assert client.post(f"/api/project/changesets/{change}/refuse", headers=other).status_code in (
        403,
        404,
    )
    assert client.get(f"/api/project/changesets/{change}", headers=other).status_code == 404
    still = await ChangeSetStore(client.app.state.sessionmaker).get(DEV_ADMIN_ID, uuid.UUID(change))
    assert still.status == "pending"
    project = await ProjectStore(client.app.state.sessionmaker).get_project(
        DEV_ADMIN_ID, project_id
    )
    assert project.status == "active"


async def test_a_call_that_breaks_is_marked_failed_not_left_running(client: TestClient) -> None:
    task = uuid.uuid4()
    _, change = await _prepare(client, task)
    sets = ChangeSetStore(client.app.state.sessionmaker)

    async def broken(*_: object) -> dict[str, object]:
        raise RuntimeError("boom")

    try:
        await sets.apply_call(DEV_ADMIN_ID, uuid.UUID(change), broken)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the error must reach the caller")
    row = await sets.get(DEV_ADMIN_ID, uuid.UUID(change))
    assert row.status == "failed" and row.result == {"error": "failed"} and row.applied == []


def test_an_agent_cannot_propose_a_call_operation() -> None:
    """A ``call`` comes only from staging a tool call (``stage_call``); a proposed set with one
    would skip the trial run and the per-item preview of a set (D83)."""
    from topcoat_hub.project_changesets import SetError, check_operations, normalize_operations

    try:
        check_operations(
            normalize_operations([{"op": "call", "capability": "project.update", "input": {}}])
        )
    except SetError:
        return
    raise AssertionError("a proposed call operation must be refused")
