"""How a task is run lives in its ``run`` column (X2 step 1): since #348 the old German lines of a
body are no longer read, a value the hub does not take is refused with its key named, and the
migration still reads the lines of tasks that exist."""

import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL, alembic_config
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.task_run import RunError, check, run_of

OLD_BODY = (
    "Zielanwendung: dev\nModus: schreiben\nProgramm: frei\nErgebnisform: Datei | Befund\n"
    "Modelle: judge=small@node-amd\nBereich: hub/src\nDateien: a.py, `b/`\nSeite: Hub~x.md\n\n"
    "Prüfe die Dateien.\n- [ ] a.py lesen\n"
)
OLD_RUN = {
    "application": "dev",
    "mode": "write",
    "program": "free",
    "result": ["Datei", "Befund"],
    "models": {"judge": "small@node-amd"},
    "area": "hub/src",
    "files": ["a.py", "b/"],
    "page": "Hub~x.md",
}


def _migration() -> Any:
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "tr01_task_run.py"
    spec = importlib.util.spec_from_file_location("tr01_task_run", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _node(body: str, run: dict[str, Any] | None = None) -> Any:
    return SimpleNamespace(body=body, run=run)


def test_the_run_comes_from_the_column_only() -> None:
    run = run_of(_node(OLD_BODY, {"application": "research", "result": ["Bericht"]}))
    assert run.application == "research" and run.result == ["Bericht"]
    assert run.program is None  # the body's line is not read any more (#348)
    assert run_of(_node(OLD_BODY)).application is None
    run = run_of(_node("", OLD_RUN))
    assert run.writes and run.paths() == ["hub/src/a.py", "hub/src/b/"]
    assert run_of(_node("")).mode == "read" and run_of(_node("")).application is None


def test_the_frozen_reader_of_the_migration_reads_the_old_lines() -> None:
    from_lines = _migration().from_lines
    assert from_lines(OLD_BODY) == OLD_RUN
    # a line the hub cannot read gives nothing: an unknown application, a name with spaces
    assert from_lines("Zielanwendung: Verwaltung\nProgramm: Wiki Check\n") == {}


@pytest.mark.parametrize(
    ("run", "key"),
    [
        ({"application": "chat"}, "run.application"),
        ({"mode": "schreiben"}, "run.mode"),
        ({"program": "rm -rf"}, "run.program"),
        ({"models": {"judge": "a b"}}, "run.models"),
        ({"area": "../etc"}, "run.area"),
        ({"result": "a | b"}, "run.result"),
        ({"files": ["x" * 300]}, "run.files"),
        ({"colour": "red"}, "no key 'colour'"),
    ],
)
def test_a_value_the_hub_does_not_take_is_refused_with_its_key(run: Any, key: str) -> None:
    with pytest.raises(RunError, match=key.replace(".", r"\.")):
        check(run)


def _project(client: TestClient) -> str:
    r = client.post(
        "/api/project/projects", json={"title": f"Run {uuid.uuid4().hex[:8]}"}, headers=AUTH
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_a_task_keeps_its_body_as_written_and_its_run_in_the_column(client: TestClient) -> None:
    project = _project(client)
    r = client.post(
        f"/api/project/projects/{project}/nodes",
        json={"kind": "task", "title": "Prüfen", "body": OLD_BODY},
        headers=AUTH,
    )
    assert r.status_code == 201, r.text
    node = r.json()
    assert node["body"] == OLD_BODY  # the old lines are text now (#348): not read, not moved
    assert node["application"] is None and node["mode"] == "read"

    # the form sends the whole run; a later body leaves it as it is
    r = client.patch(
        f"/api/project/nodes/{node['id']}",
        json={"revision": node["revision"], "run": {"application": "research", "result": ["A"]}},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    r = client.patch(
        f"/api/project/nodes/{node['id']}",
        json={"revision": r.json()["revision"], "body": "Zielanwendung: dev\nNeuer Text"},
        headers=AUTH,
    )
    assert r.json()["run"] == {"application": "research", "mode": "read", "result": ["A"]}

    bad = client.patch(
        f"/api/project/nodes/{node['id']}",
        json={"revision": r.json()["revision"], "run": {"application": "chat"}},
        headers=AUTH,
    )
    assert bad.status_code == 422 and "run.application" in bad.json()["detail"]["message"]


def test_a_topic_has_no_run(client: TestClient) -> None:
    project = _project(client)
    r = client.post(
        f"/api/project/projects/{project}/nodes",
        json={"kind": "topic", "title": "Thema", "run": {"application": "dev"}},
        headers=AUTH,
    )
    assert r.status_code == 422


def test_the_migration_reads_the_lines_of_tasks_that_exist(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    project_id, task_id, topic_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    command.downgrade(cfg, "rr01_run_record")
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO projects (id, user_id, application, title, scope, status)"
                    " VALUES (:id, :u, 'project', :t, '{}', 'active')"
                ),
                {"id": project_id, "u": DEV_ADMIN_ID, "t": f"Mig {project_id.hex[:8]}"},
            )
            for nid, number, kind in ((task_id, "1", "task"), (topic_id, "2", "topic")):
                conn.execute(
                    text(
                        "INSERT INTO project_nodes (id, project_id, user_id, application, number,"
                        " kind, title, body, status, revision)"
                        " VALUES (:id, :p, :u, 'project', :n, :k, 'x', :body, :status, 1)"
                    ),
                    {
                        "id": nid, "p": project_id, "u": DEV_ADMIN_ID, "n": number, "k": kind,
                        "body": OLD_BODY, "status": "todo" if kind == "task" else None,
                    },
                )  # fmt: skip
        command.upgrade(cfg, "tr01_task_run")
        with engine.connect() as conn:
            rows = dict(
                conn.execute(
                    text("SELECT id, run FROM project_nodes WHERE project_id = :p"),
                    {"p": project_id},
                ).all()
            )
            body = conn.scalar(text("SELECT body FROM project_nodes WHERE id = :i"), {"i": task_id})
        assert rows[task_id] == OLD_RUN and rows[topic_id] is None
        assert body == OLD_BODY  # the lines leave the body only when it is written again
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM projects WHERE id = :p"), {"p": project_id})
        command.upgrade(cfg, "head")
        engine.dispose()


def test_a_template_and_the_project_made_from_it_keep_the_run(client: TestClient) -> None:
    project = _project(client)
    r = client.post(
        f"/api/project/projects/{project}/nodes",
        json={"kind": "task", "title": "Prüfen", "body": "Text", "run": OLD_RUN},
        headers=AUTH,
    )
    assert r.status_code == 201, r.text
    saved = client.post(
        "/api/project/templates",
        json={"project_id": project, "name": f"Run kit {uuid.uuid4().hex[:8]}"},
        headers=AUTH,
    )
    assert saved.status_code == 201, saved.text
    made = client.post(
        f"/api/project/templates/{saved.json()['id']}/projects",
        json={"title": f"From kit {uuid.uuid4().hex[:8]}"},
        headers=AUTH,
    )
    assert made.status_code == 201, made.text
    tree = client.get(f"/api/project/projects/{made.json()['id']}", headers=AUTH)
    assert tree.status_code == 200, tree.text
    (task,) = [n for n in tree.json()["nodes"] if n["kind"] == "task"]
    assert task["run"] == r.json()["run"]
