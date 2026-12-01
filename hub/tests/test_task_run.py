"""How a task is run lives in its ``run`` column (X2 step 1): the old German lines of a body are
still read for a key the column does not hold, a body written with such lines has them lifted
into the column, a value the hub does not take is refused with its key named, and the migration
reads the lines of tasks that exist."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL, alembic_config
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.task_run import RunError, check, from_lines, lift, run_of

OLD_BODY = (
    "Zielanwendung: dev\nModus: schreiben\nProgramm: frei\nErgebnisform: Datei | Befund\n"
    "Modelle: judge=small@node-amd\nBereich: hub/src\nDateien: a.py, `b/`\nSeite: Hub~x.md\n\n"
    "Prüfe die Dateien.\n- [ ] a.py lesen\n"
)


def _node(body: str, run: dict[str, Any] | None = None) -> Any:
    return SimpleNamespace(body=body, run=run)


def test_the_old_lines_are_read_into_english_keys() -> None:
    assert from_lines(OLD_BODY) == {
        "application": "dev",
        "mode": "write",
        "program": "free",
        "result": ["Datei", "Befund"],
        "models": {"judge": "small@node-amd"},
        "area": "hub/src",
        "files": ["a.py", "b/"],
        "page": "Hub~x.md",
    }
    run = run_of(_node(OLD_BODY))
    assert run.writes and run.paths() == ["hub/src/a.py", "hub/src/b/"]
    # a line the hub cannot read gives nothing: an unknown application, a name with spaces
    assert from_lines("Zielanwendung: Verwaltung\nProgramm: Wiki Check\n") == {}


def test_the_column_wins_over_a_line_and_the_line_fills_what_the_column_lacks() -> None:
    run = run_of(_node(OLD_BODY, {"application": "research", "result": ["Bericht"]}))
    assert run.application == "research" and run.result == ["Bericht"]
    assert run.program == "free"  # from the line
    assert run_of(_node("")).mode == "read" and run_of(_node("")).application is None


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


def test_lifting_moves_the_readable_lines_out_of_the_body_and_keeps_the_rest() -> None:
    body, run = lift(OLD_BODY + "Zielanwendung: Verwaltung\n", {"application": "admin"})
    assert run is not None and run["application"] == "dev"  # the body's line is the newer word
    assert body.startswith("Prüfe die Dateien.") and "Modus" not in body
    assert "Zielanwendung: Verwaltung" in body  # an unreadable line stays where the person sees it
    assert lift("only text", None) == ("only text", None)


def _project(client: TestClient) -> str:
    r = client.post(
        "/api/project/projects", json={"title": f"Run {uuid.uuid4().hex[:8]}"}, headers=AUTH
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_a_task_written_with_lines_keeps_its_text_and_shows_its_run(client: TestClient) -> None:
    project = _project(client)
    r = client.post(
        f"/api/project/projects/{project}/nodes",
        json={"kind": "task", "title": "Prüfen", "body": OLD_BODY},
        headers=AUTH,
    )
    assert r.status_code == 201, r.text
    node = r.json()
    assert node["body"].startswith("Prüfe die Dateien.")
    assert node["application"] == "dev" and node["mode"] == "write"
    assert node["run"]["result"] == ["Datei", "Befund"] and node["run"]["program"] == "free"

    # the form sends the whole run; a later body without lines leaves it as it is
    r = client.patch(
        f"/api/project/nodes/{node['id']}",
        json={"revision": node["revision"], "run": {"application": "research", "result": ["A"]}},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    r = client.patch(
        f"/api/project/nodes/{node['id']}",
        json={"revision": r.json()["revision"], "body": "Neuer Text"},
        headers=AUTH,
    )
    assert r.json()["run"] == {"application": "research", "mode": "read", "result": ["A"]}

    bad = client.patch(
        f"/api/project/nodes/{node['id']}",
        json={"revision": r.json()["revision"], "run": {"application": "chat"}},
        headers=AUTH,
    )
    assert bad.status_code == 422 and "run.application" in bad.json()["detail"]["message"]


def test_the_run_a_person_sends_wins_over_the_old_lines_of_the_same_write(
    client: TestClient,
) -> None:
    # a task from before the column still has its lines in the body; the form shows them as its
    # run, and a save that changes the run and the text together must keep the form's run
    project = _project(client)
    r = client.post(
        f"/api/project/projects/{project}/nodes",
        json={"kind": "task", "title": "Prüfen"},
        headers=AUTH,
    )
    node = r.json()
    r = client.patch(
        f"/api/project/nodes/{node['id']}",
        json={
            "revision": node["revision"],
            "body": "Zielanwendung: research\nErgebnisform: A | B\n\nText",
            "run": {"application": "dev", "mode": "write", "result": ["A", "B"]},
        },
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    assert r.json()["body"] == "Text"
    assert r.json()["run"] == {"application": "dev", "mode": "write", "result": ["A", "B"]}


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
        assert rows[task_id] == from_lines(OLD_BODY) and rows[topic_id] is None
        assert body == OLD_BODY  # the lines leave the body only when it is written again
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM projects WHERE id = :p"), {"p": project_id})
        command.upgrade(cfg, "head")
        engine.dispose()


def test_a_template_and_the_project_made_from_it_keep_the_run(client: TestClient) -> None:
    # the lines left the body when the task was written, so the template must carry the column
    project = _project(client)
    r = client.post(
        f"/api/project/projects/{project}/nodes",
        json={"kind": "task", "title": "Prüfen", "body": OLD_BODY},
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
