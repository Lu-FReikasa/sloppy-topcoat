"""Writing tasks without the agent loop (project_write.py, 2026-11-14).

Live: the loop wrote good task texts three times and failed on the JSON each time; the set that got
through held only titles. Now the hub reads, the chat model writes plain sections, the hub
builds the set."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import online_node
from tests.test_chat import new_conv, use_model
from tests.test_chat_tools import ask_with
from topcoat_hub import project_write as pw
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.project_changesets import ChangeSetStore
from topcoat_hub.project_store import ProjectStore


def node(
    number: str,
    title: str,
    body: str = "",
    kind: str = "task",
    parent: Any = None,
    run: dict[str, Any] | None = None,
) -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(), number=number, title=title, body=body, kind=kind, parent_id=parent,
        status="todo", run=run,
    )  # fmt: skip


def test_a_write_request_and_its_tasks_are_recognised() -> None:
    assert pw.wants_writing("Bitte arbeite die 3 offenen Aufgaben in Topcoat genauer aus")
    assert pw.wants_writing("Überarbeite das nochmal und formuliere klare Aufgaben")
    assert pw.wants_writing("Bitte arbeite 1.1 und 1.2 in Topcoat genauer aus")  # dots inside
    assert not pw.wants_writing("Kannst du die erste Aufgabe anstoßen?")
    assert not pw.wants_writing("Welche Aufgaben sind offen?")
    assert pw.numbers_in("1.5 soll lesen, 1.6 recherchieren, dann 1.7") == ["1.5", "1.6", "1.7"]
    assert pw.numbers_in("die Aufgaben 1.5 bis 1.7") == ["1.5", "1.6", "1.7"]
    assert pw.numbers_in("Version 2 von 3") == []
    projects = [SimpleNamespace(title="Topcoat"), SimpleNamespace(title="Topcoat-Doku")]
    assert pw.pick_project(projects, ["in Topcoat-Doku bitte"]).title == "Topcoat-Doku"
    assert pw.pick_project(projects, ["nichts", "die Aufgaben in Topcoat"]).title == "Topcoat"
    assert pw.pick_project(projects, ["nichts hier"]) is None


def test_the_sections_become_a_change_set() -> None:
    parent = uuid.uuid4()
    run = {"application": "dev", "result": ["Ergebnis", "Beleg"]}
    a = node("1.5", "Recherche", "- [ ] alt", parent=parent, run=run)
    b = node("1.6", "Design", "- [ ] alt", parent=parent, run={"application": "research"})
    c = node("1.7", "Bauen", "- [ ] alt", parent=parent, run=run)
    written = (
        "### 1.5 Recherche: Theme-Format\n- [ ] Code lesen\n- [ ] Format notieren\n\n"
        "Schritt für Schritt.\n\n"
        "### 1.7 Bauen\nResult: Datei | Beleg\n- [ ] alt\n\n"
        "### 1.9 Gibt es nicht\nText\n\n"
        "### neu Abnahme\nApplication: project\n- [ ] prüfen\n"
    )
    plan = pw.build(pw.parse_sections(written), [a, b, c], ["1.5", "1.6", "1.7"])
    update, changed, create = plan.operations
    assert update["node"] == str(a.id) and update["title"] == "Recherche: Theme-Format"
    # the run stays when the model left the settings out; the body is only the text
    assert update["body"].startswith("- [ ] Code lesen") and "run" not in update
    # a setting the section gives goes into the run, over the task's
    assert changed == {
        "op": "update_node", "node": str(c.id),
        "run": {"application": "dev", "result": ["Datei", "Beleg"]},
    }  # fmt: skip
    assert create == {
        "op": "create_node", "kind": "task", "title": "Abnahme",
        "body": "- [ ] prüfen", "run": {"application": "project"}, "parent": str(parent),
    }  # fmt: skip
    assert plan.touched == ["1.5", "1.7", "new: Abnahme"]
    assert plan.notes == ["1.9: no such task, left out", "1.6: not written"]


def test_a_rewrite_in_projekte_goes_through_one_call_and_waits_as_a_set(
    client: TestClient, connect
) -> None:
    fake = online_node(client, connect, "node-a", loaded=["small"])
    use_model(client)
    store = ProjectStore(client.app.state.sessionmaker)

    async def setup() -> tuple[Any, Any, Any]:
        project = await store.create_project(DEV_ADMIN_ID, title="Topcoat")
        topic = await store.create_node(DEV_ADMIN_ID, project.id, kind="topic", title="Themes")
        body = "- [ ] alt"
        run = {"run": {"application": "dev", "result": ["Ergebnis", "Beleg"]}}
        one = await store.create_node(
            DEV_ADMIN_ID, project.id, kind="task", title="Recherche", body=body,
            parent_id=topic.id, fields=run,
        )  # fmt: skip
        two = await store.create_node(
            DEV_ADMIN_ID, project.id, kind="task", title="Bauen", body=body,
            parent_id=topic.id, fields=run,
        )  # fmt: skip
        return project, one, two

    _, one, _ = client.portal.call(setup)
    asked: list[dict[str, Any]] = []

    def answer(req: dict) -> str | None:
        if req["messages"][0]["content"].startswith("You write tasks"):
            asked.append(req)
            return (
                "### 1.1 Recherche: Theme-Format\n- [ ] Code lesen\n\nLies web/src/look.ts.\n\n"
                "### 1.2 Bauen: XP-Theme\n- [ ] Theme anlegen\n\nBaue das Theme."
            )
        return None

    fake.answer_fn = answer
    from topcoat_hub.chat_engine.answer import _write_target

    question = "Bitte arbeite 1.1 und 1.2 in Topcoat genauer aus"
    probe = SimpleNamespace(last_user_text=question, task_history=[("user", question)])
    target = client.portal.call(
        lambda: _write_target(
            SimpleNamespace(app=client.app), SimpleNamespace(uuid=DEV_ADMIN_ID), probe
        )
    )
    assert target is not None and target[2] == ["1.1", "1.2"]
    conv = new_conv(client, application="project")
    status, events, _ = ask_with(client, conv, "Bitte arbeite 1.1 und 1.2 in Topcoat genauer aus")
    kinds = [e for e, _ in events]
    assert status == 200 and kinds[-1] == "done", kinds
    assert "tools_start" not in kinds  # no agent loop
    assert len(asked) == 1 and "Bitte arbeite 1.1 und 1.2" in asked[0]["messages"][1]["content"]
    report = next(d for e, d in events if e == "report")["message"]
    draft = uuid.UUID(report["report"]["changes_for"])
    [row] = client.portal.call(
        lambda: ChangeSetStore(client.app.state.sessionmaker).for_task(DEV_ADMIN_ID, draft)
    )
    assert row.status == "pending" and len(row.operations) == 2
    assert row.title == "Aufgaben neu geschrieben: 1.1, 1.2"  # the language of the message
    assert pw.set_title("en", pw.Plan(touched=["1.1"])) == "Tasks rewritten: 1.1"
    assert all("body" in (p["change"] or {}) for p in row.preview)
    done = next(d for e, d in events if e == "done")["message"]["content"]
    assert "1.1, 1.2" in done and "wartet auf deinen Klick" in done
    # nothing changed before the click
    assert client.portal.call(lambda: store.get_node(DEV_ADMIN_ID, one.id)).title == "Recherche"
    assert client.get(f"/api/project/changesets?task_id={draft}", headers=AUTH).status_code == 200


def test_asking_to_apply_a_waiting_set_points_to_its_button_and_starts_no_run(
    client: TestClient, connect
) -> None:
    """Live 2026-11-18: "wende die Änderungen gern an" started a new run, which replaced the
    waiting set with another one and claimed the tasks were created. Only the click applies."""
    from topcoat_hub import chat_tools

    assert chat_tools.asks_to_apply("wende die Änderungen gern an")
    assert chat_tools.asks_to_apply("Bitte übernehmen")
    assert chat_tools.asks_to_apply("apply it please")
    assert not chat_tools.asks_to_apply("übernimm das, aber nenne die Aufgabe Modellabfrage")
    assert not chat_tools.asks_to_apply("Erstelle dafür bitte eine neue Aufgabe")

    fake = online_node(client, connect, "node-a", loaded=["small"])
    use_model(client)
    store = ProjectStore(client.app.state.sessionmaker)

    async def setup() -> None:
        project = await store.create_project(DEV_ADMIN_ID, title="Topcoat")
        topic = await store.create_node(DEV_ADMIN_ID, project.id, kind="topic", title="Themes")
        body = "- [ ] alt"
        run = {"run": {"application": "dev", "result": ["Ergebnis", "Beleg"]}}
        for title in ("Recherche", "Bauen"):
            await store.create_node(
                DEV_ADMIN_ID, project.id, kind="task", title=title, body=body,
                parent_id=topic.id, fields=run,
            )  # fmt: skip

    client.portal.call(setup)
    hints: list[str] = []

    def answer(req: dict) -> str | None:
        if req["messages"][0]["content"].startswith("You write tasks"):
            return "### 1.1 Recherche: Format\n- [ ] Code lesen\n\nLies den Code."
        text = str(req["messages"][-1]["content"])
        if "apply the prepared changes" in text:
            hints.append(text)
            return "Der Satz wartet; klick auf «Angehakte anwenden»."
        return None

    fake.answer_fn = answer
    conv = new_conv(client, application="project")
    _, first, _ = ask_with(client, conv, "Bitte arbeite 1.1 in Topcoat genauer aus")
    assert "report" in [e for e, _ in first]  # the set waits
    status, events, _ = ask_with(client, conv, "wende die Änderungen gern an")
    kinds = [e for e, _ in events]
    assert status == 200 and kinds[-1] == "done", kinds
    assert "tools_start" not in kinds and "report" not in kinds  # no new run
    assert hints and "Angehakte anwenden" in hints[0] and "1.1: body, title «" in hints[0]


@pytest.mark.parametrize("when", ["writing", "dropping"])
def test_a_stop_while_the_tasks_are_written_takes_the_progress_line_away(
    client: TestClient, connect, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    """A stop during the writer's model call left 'Writing the tasks …' running in the chat for
    good (no cleanup ran on a cancel; #586). A stop that cuts the drop of the line short after
    the model answered must not leave it either."""
    import asyncio
    import threading

    from tests.fakenode import eventually
    from topcoat_hub.chat_engine import answer as steps

    fake = online_node(client, connect, "node-a", loaded=["small"])
    use_model(client)
    store = ProjectStore(client.app.state.sessionmaker)

    async def setup() -> None:
        project = await store.create_project(DEV_ADMIN_ID, title="Topcoat")
        topic = await store.create_node(DEV_ADMIN_ID, project.id, kind="topic", title="Themes")
        await store.create_node(
            DEV_ADMIN_ID, project.id, kind="task", title="Recherche", parent_id=topic.id
        )

    client.portal.call(setup)
    writing = threading.Event()  # the moment the stop comes
    release = threading.Event()
    if when == "dropping":
        drop = steps._drop_message
        first = [True]

        async def slow_drop(*args: Any) -> None:
            if first[0]:  # the stop lands while the line is being dropped
                first[0] = False
                writing.set()
                await asyncio.sleep(1.0)
            await drop(*args)

        monkeypatch.setattr(steps, "_drop_message", slow_drop)

    def answer(req: dict) -> str | None:
        if req["messages"][0]["content"].startswith("You write tasks"):
            if when == "writing":
                writing.set()
                release.wait(15)  # the stop comes while the model writes
            return "### 1.1 Recherche\n- [ ] lesen"
        return None

    fake.answer_fn = answer
    conv = new_conv(client, application="project")
    t = threading.Thread(
        target=lambda: ask_with(client, conv, "Bitte arbeite 1.1 in Topcoat genauer aus"),
        daemon=True,
    )
    t.start()
    assert writing.wait(10)

    def kinds() -> list[str]:
        messages = client.get(f"/api/conversations/{conv}", headers=AUTH).json()["messages"]
        return [m["kind"] for m in messages]

    assert "progress" in kinds()
    stopped = client.post(f"/api/conversations/{conv}/stop", headers=AUTH)
    release.set()
    t.join(timeout=15)
    assert stopped.status_code == 200
    eventually(lambda: "progress" not in kinds())
    assert "progress" not in kinds()
