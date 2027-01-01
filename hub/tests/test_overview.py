"""The Overview's read model (#946): everything that is open for the person, in three groups.

One test per kind, always the same story: the thing is made without a chat, it stands in its group
under a title a person understands, it is decided at the route of its card, and it is gone. Every
look also checks that the navigation's number and dot are the lengths of their groups."""

import asyncio
import json
import re
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_inbox import add_item
from tests.test_issue_fixes import ADMIN, GOOD, FakeTools, _issue, _service
from tests.test_project_changesets import TREE
from tests.test_project_mandates import order_args, planner
from tests.test_project_review import Queue
from tests.test_sheet_proposals import _add, _sheet, _text, propose
from tests.users import make_user
from topcoat_hub import (
    clock,
    handover,
    inbox,
    issue_fixes,
    overview,
    overview_titles,
    project_refs,
)
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.akten import TurnFilings
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.memory_store import MemoryStore
from topcoat_hub.message_service import MessageService, request_prompt
from topcoat_hub.models import (
    DEV_ADMIN_ID,
    AgentProposal,
    AgentTask,
    Handover,
    InboxItem,
    IssueFix,
    Message,
    Order,
    Project,
    ProjectNode,
)
from topcoat_hub.project_changesets import ChangeSetStore
from topcoat_hub.project_events import SYSTEM, Actor
from topcoat_hub.project_runs import RunStore
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.project_tools import PROPOSE, READ_ONLY, SPECS, ProjectTools
from topcoat_hub.proposals import MANUAL_CAPABILITIES
from topcoat_hub.review_store import ReviewStore

SONG = "{title: Hold the Line}\n[Am]one\ntwo\nthree\nfour\n"
# where a kind stands when it is not under "waiting"
GROUP = {"memory_question": "suggestions", "memory_proposal": "suggestions", "notice": "notices"}
# an internal name in a title: "sheets.edit", "docker.restart @ vm", "confirm", "[request from …"
INTERNAL = re.compile(r"\b[a-z]+\.[a-z_]+\b ?(?:@|$)|\bconfirm\b|^\[|awaiting_click")


def look(client: TestClient, language: str = "en", who: dict[str, str] = AUTH) -> dict[str, Any]:
    r = client.get("/api/overview", params={"language": language}, headers=who)
    assert r.status_code == 200, r.text
    data = r.json()
    n = client.get("/api/overview/count", headers=who).json()
    assert n == {"waiting": len(data["waiting"]), "notices": len(data["notices"])}
    for entry in every(data):
        assert not INTERNAL.search(entry["title"]), entry["title"]
    return data


def every(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [*data["waiting"], *data["notices"], *data["suggestions"]]


def waits(
    client: TestClient, kind: str, ref_id: Any, language: str = "en", group: str | None = None
) -> dict[str, Any]:
    """The one entry of this thing; it stands in its kind's group and in no other."""
    data = look(client, language)
    found = [e for e in every(data) if e["ref_id"] == str(ref_id)]
    assert [e["kind"] for e in found] == [kind]
    assert found[0] in data[group or GROUP.get(kind, "waiting")]
    return found[0]


def gone(client: TestClient, ref_id: Any) -> bool:
    return all(e["ref_id"] != str(ref_id) for e in every(look(client)))


def post(client: TestClient, path: str, body: Any = None) -> Any:
    r = client.post(path, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.sessionmaker)


async def akte(store: ProjectStore, title: str = "Heat pump") -> Any:
    return await store.create_project(DEV_ADMIN_ID, title=title)


# --- one test per kind ---------------------------------------------------------------------------


def test_a_sheet_change_waits_and_is_saved_from_here(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sheet = client.portal.call(_sheet, client, SONG)
    p, why = propose(client, sheet, [{"kind": "replace", "old": "two\nthree\nfour\n", "new": ""}])
    assert p is not None, why
    client.portal.call(_add, client, p)
    entry = waits(client, "proposal", p.id)
    assert entry["title"] == "Hold the Line: remove 3 lines"
    assert entry["application"] == "sheets" and entry["proposal"]["id"] == str(p.id)
    assert waits(client, "proposal", p.id, "de")["title"] == "Hold the Line: 3 Zeilen entfernen"
    post(client, f"/api/agent/proposals/{p.id}/execute")
    assert "three" not in client.portal.call(_text, client, sheet)
    assert gone(client, p.id)


async def _restart(client: TestClient, task_id: uuid.UUID | None = None) -> uuid.UUID:
    now = clock.hub_now()
    async with client.app.state.sessionmaker() as db:
        row = AgentProposal(
            id=uuid.uuid4(), user_id=DEV_ADMIN_ID, kind="capability", node_name="vm-docker",
            capability="docker.restart", input={"container": "web"}, content_hash="h",
            reason="web ran out of memory", effect="restarts web", who_notices="", way_back="",
            evidence=[], status="pending", created_at=now, task_id=task_id,
            expires_at=now + timedelta(minutes=30),
        )  # fmt: skip
        db.add(row)
        await db.commit()
        return row.id


def test_an_action_on_a_machine_waits_and_can_be_refused(client: TestClient) -> None:
    pid = client.portal.call(_restart, client)
    entry = waits(client, "proposal", pid)
    assert entry["title"] == "vm-docker: restart the container web"
    assert entry["expires_at"] and entry["summary"] == "web ran out of memory"
    post(client, f"/api/agent/proposals/{pid}/refuse")
    assert gone(client, pid)


async def test_an_order_waits_for_its_release(client: TestClient, store: ProjectStore) -> None:
    project = await akte(store)
    tools = ProjectTools(client.app.state.sessionmaker)
    tools.agents = Queue(client.app.state.sessionmaker)
    out = await tools.run_tool(planner(), "project.order.draft", order_args(project.id))
    order = out["output"]["id"]
    entry = waits(client, "release", order)
    assert entry["title"] == "Release the order “A paging prototype” for app"
    assert entry["akte"]["title"] == "Heat pump" and entry["node"]["id"] == order
    post(client, f"/api/project/nodes/{order}/mandate", {"text": "go"})
    assert gone(client, order)


async def test_a_request_waits_for_its_release(client: TestClient, store: ProjectStore) -> None:
    project = await akte(store)
    await store.set_scope(
        DEV_ADMIN_ID, project.id, revision=1, scope={"dev": {"request_report": "confirm"}}
    )
    request, _ = await MessageService(store, None).send_request(
        DEV_ADMIN_ID, True, project.id, target="dev", payload={"topic": "Branch for the trace"}
    )
    entry = waits(client, "release", request.id)
    assert entry["title"] == "Let Development work on “Branch for the trace”"
    post(client, f"/api/project/nodes/{request.id}/decide", {"confirm": False})
    assert gone(client, request.id)


async def test_a_suggestion_nobody_asked_for_waits(client: TestClient, store: ProjectStore) -> None:
    node = await MessageService(store, None).receive_unsolicited(
        DEV_ADMIN_ID, sender="research", kind="proposal",
        payload={"title": "Compare the tariffs", "why": "They changed", "steps": ["Read them"]},
    )  # fmt: skip
    entry = waits(client, "release", node.id)
    assert entry["title"] == "New task from Research: “Compare the tariffs”"
    assert entry["summary"] == "They changed"
    post(client, f"/api/project/nodes/{node.id}/proposal", {"accept": True})
    assert gone(client, node.id)


async def test_a_change_set_waits_and_is_applied_from_here(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    row = await ChangeSetStore(client.app.state.sessionmaker).propose(
        DEV_ADMIN_ID, project.id, TREE, title="A tree"
    )
    entry = waits(client, "change_set", row.id)
    assert entry["title"] == "Heat pump: 3 new entries, 1 change"
    assert entry["change_set"]["id"] == str(row.id)
    post(
        client,
        f"/api/project/changesets/{row.id}/apply",
        {"selection": None},
    )
    assert gone(client, row.id)


async def test_the_inbox_project_is_called_what_the_akten_page_calls_it(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store, "Inbox")
    row = await ChangeSetStore(client.app.state.sessionmaker).propose(
        DEV_ADMIN_ID, project.id, TREE, title="A tree"
    )
    order = _in_akte(project, kind="order_failed", title="Inbox")
    result = _in_akte(project, kind="task_done", title="Blood test compared", summary="Fine")
    for lang, name in (("en", "Not assigned"), ("de", "Nicht zugeordnet")):
        entry = waits(client, "change_set", row.id, lang)
        assert entry["title"].startswith(f"{name}: ")
        assert entry["akte"]["title"] == name
        notice = waits(client, "notice", order, lang)
        assert notice["title"].endswith(f": {name}")
        assert notice["akte"]["title"] == name
    [told] = [i for i in look(client)["done"] if i["id"] == result]
    assert told["title"] == "Blood test compared"  # an item's own name stays
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(
            text("UPDATE projects SET confidential = true WHERE id = :i"), {"i": project.id}
        )
    [told] = [i for i in look(client)["done"] if i["id"] == result]
    assert (told["title"], told["summary"]) == ("Not assigned", "")


async def test_the_offer_of_a_new_akte_is_a_suggestion(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    sets = ChangeSetStore(client.app.state.sessionmaker)

    async def card(capability: str, args: dict[str, Any], akte_id: uuid.UUID | None) -> uuid.UUID:
        shown = {"target": None, "fields": args}
        row = await sets.stage_call(DEV_ADMIN_ID, None, akte_id, capability, args, shown)
        return row.id

    offer = await card("project.create", {"title": "Tariffs"}, None)
    close = await card("project.close", {"project_id": str(project.id)}, project.id)
    entry = waits(client, "change_set", offer, group="suggestions")
    assert entry["title"] == "New case “Tariffs”" and entry["change_set"]["id"] == str(offer)
    waits(client, "change_set", close)  # any other prepared change is a card that waits
    post(client, f"/api/project/changesets/{offer}/apply", {"selection": None})
    assert gone(client, offer)
    assert "Tariffs" in {p.title for p in await store.list_projects(DEV_ADMIN_ID)}


async def test_a_passed_fix_waits_for_the_roll_out(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue = await _issue(client)
    (tmp_path / "request").mkdir()
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(DEV_ADMIN_ID, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*service._tasks)
    monkeypatch.setattr(client.app.state, "fixes", service)
    monkeypatch.setattr(issue_fixes.build_info, "BUILD", "9f00aa1-overlay")
    assert gone(client, fix.id)  # made on other code: the click could not roll it out
    monkeypatch.setattr(issue_fixes.build_info, "BUILD", "643dde6-overlay")
    entry = waits(client, "fix", fix.id)
    assert entry["title"] == f"Roll out the fix for {issue.number} Fenster springt"
    async with client.app.state.sessionmaker() as db:  # the roll-out refuses the security core
        row = await db.get(IssueFix, fix.id)
        whole = row.diff
        core = "hub/src/topcoat_hub/auth.py"
        assert issue_fixes.core_paths(f"--- a/{core}\n")
        row.diff = whole + f"\ndiff --git a/{core} b/{core}\n--- a/{core}\n+++ b/{core}\n"
        await db.commit()
        assert gone(client, fix.id)
        row.diff = whole
        await db.commit()
    _, member = make_user(TEST_DB_URL, f"m{uuid.uuid4().hex[:6]}")
    assert every(look(client, who=member)) == []  # only an admin rolls out
    post(
        client,
        f"/api/project/fixes/{fix.id}/rollout",
        {"diff_sha256": entry["fix"]["diff_sha256"]},
    )
    assert gone(client, fix.id)


async def test_a_question_of_an_employee_waits_for_its_answer(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    asked = await store.with_actor(Actor("app", app="research")).create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="question", title="Which two tools?"
    )
    own = await store.with_actor(Actor("person")).create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="question", title="My own note?"
    )
    entry = waits(client, "question", asked.id)
    assert entry["title"] == "Which two tools?" and entry["akte"]["id"] == str(project.id)
    assert gone(client, own.id)  # the person wrote it down, nobody waits
    post(client, f"/api/project/nodes/{asked.id}/answer", {"answer": "The first two"})
    assert gone(client, asked.id)


def test_a_doubt_of_the_memory_waits_for_its_answer(client: TestClient) -> None:
    async def make() -> uuid.UUID:
        async with client.app.state.sessionmaker() as db:
            q = await MemoryStore(db, DEV_ADMIN_ID).add_question(
                [uuid.uuid4()],
                "car",
                "unconfirmed",
                {"candidates": [{"id": str(uuid.uuid4()), "text": "The car is red"}]},
            )
            await db.commit()
            return q.id

    qid = client.portal.call(make)
    assert waits(client, "memory_question", qid)["title"] == "Is this still true: “The car is red”"
    post(client, f"/api/memory/questions/{qid}/dismiss")
    assert gone(client, qid)


def test_a_proposed_instruction_waits(client: TestClient) -> None:
    async def make() -> uuid.UUID:
        async with client.app.state.sessionmaker() as db:
            p, why = await MemoryStore(db, DEV_ADMIN_ID).propose(
                action="add", kind="style", text_="Answer in short sentences",
                reason="You shortened three answers", evidence={}, origin="chat",
                source_type="user",
            )  # fmt: skip
            assert p is not None, why
            await db.commit()
            return p.id

    pid = client.portal.call(make)
    entry = waits(client, "memory_proposal", pid)
    assert entry["title"] == "Remember this: “Answer in short sentences”"
    post(client, f"/api/core/proposals/{pid}/reject", {})
    assert gone(client, pid)


async def _failed_task(client: TestClient, prompt: str, **task: Any) -> uuid.UUID:
    given = {"status": "failed", "finished_at": clock.hub_now(), **task}
    async with client.app.state.sessionmaker() as db:
        row = await AgentStore(db, DEV_ADMIN_ID).create_task(
            prompt, None, "gui", application="research"
        )
        for key, value in given.items():
            setattr(row, key, value)
        await db.commit()
        return row.id


async def test_a_failure_waits_until_it_was_seen_and_stays_away(client: TestClient) -> None:
    await _failed_task(client, "[request from assistant to research] Compare two heat pumps")
    [entry] = look(client)["notices"]
    assert entry["title"] == "Failed: Compare two heat pumps"
    post(client, f"/api/inbox/{entry['ref_id']}/resolve")
    assert gone(client, entry["ref_id"])
    assert gone(client, entry["ref_id"])  # the failed task still stands; it was seen


async def test_the_end_of_a_task_the_person_started_is_told_once(client: TestClient) -> None:
    """#1009: no caller sets a deadline any more, and the end of a task was told nowhere."""
    failed = await _failed_task(client, "Compare two heat pumps")
    done = await _failed_task(client, "Read the manual", status="done", summary="It is short.")
    for _ in range(2):
        look(client)
        items = client.get("/api/inbox", headers=AUTH).json()["items"]
        assert {(i["kind"], i["ref"]["props"]["id"]) for i in items} == {
            ("task_failed", str(failed)),
            ("task_done", str(done)),
        }
        assert len(items) == 2
    titles = [e["title"] for e in look(client)["notices"]]
    assert titles == ["Failed: Compare two heat pumps"]


@pytest.mark.parametrize(
    "task",
    [
        {"origin": origin}
        for origin in ("chat", "child", "block", "review", "planner", "report", "care")
    ]
    + [
        {"status": "canceled"},
        {"status": "running", "finished_at": None},
        {"finished_at": inbox.TASKS_TOLD_SINCE - timedelta(minutes=1)},
    ],
    ids=str,
)
async def test_a_task_that_is_not_the_persons_own_or_older_is_not_told(
    client: TestClient, task: dict[str, Any]
) -> None:
    await _failed_task(client, "Compare two heat pumps", **task)
    assert every(look(client)) == []
    assert client.get("/api/inbox", headers=AUTH).json()["items"] == []


async def test_a_task_that_is_told_where_it_belongs_is_not_told_twice(
    client: TestClient, store: ProjectStore
) -> None:
    now, first, auto, manual, handed = [
        await _failed_task(client, f"Compare two heat pumps {n}") for n in range(5)
    ]
    project = await akte(store)
    node = await store.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Compare")
    # a run that was started again: the node names the last try, the Akte's lines both
    runs = RunStore(client.app.state.sessionmaker, actor=SYSTEM)
    await runs.set_run(DEV_ADMIN_ID, node.id, status="blocked", task_id=first)
    await runs.set_run(DEV_ADMIN_ID, node.id, status="blocked", task_id=now)
    async with client.app.state.sessionmaker() as db:
        row = await db.get(ProjectNode, node.id)
        # an order that was started again keeps its earlier tries in its own record
        row.stats = {"retried": {"auto": str(auto), "manual": [str(manual), None]}}
        db.add(
            Handover(
                user_id=DEV_ADMIN_ID, from_application="chat", to_application="research",
                task_id=handed, dossier={}, dossier_hash="x", status="failed",
            )
        )  # fmt: skip
        await db.commit()
    items = client.get("/api/inbox", headers=AUTH).json()["items"]
    assert [i["title"] for i in items if i["kind"] in ("task_failed", "task_done")] == []


@pytest.mark.parametrize("confidential", [False, True])
async def test_a_run_on_the_page_of_an_akte_is_told_with_its_akte(
    client: TestClient, store: ProjectStore, confidential: bool
) -> None:
    project = await akte(store)
    if confidential:
        async with client.app.state.sessionmaker() as db:
            (await db.get(Project, project.id)).confidential = True
            await db.commit()
    run = {
        "prompt": f"[project {project.id}: {project.title}]\ndigest\n\nSum it up",
        "scope": {"project": str(project.id)},
        "application": "project",
    }
    await _failed_task(client, **run, error="it broke on page 4")
    await _failed_task(client, **run, status="done", summary="it is on page 4")
    answer = look(client)
    (notice,) = answer["notices"]
    assert notice["akte"] == {"id": str(project.id), "title": "Heat pump"}
    assert notice["open"]["module"] == "page.tasks"
    texts = json.dumps([answer, client.get("/api/inbox", headers=AUTH).json()])
    assert "Heat pump" in texts and ("page 4" in texts) is not confidential

    await store.trash_project(DEV_ADMIN_ID, project.id)
    assert every(look(client)) == [] and look(client)["done"] == []
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")
    assert every(look(client)) == [] and look(client)["done"] == []


async def _handed_on(client: TestClient, **task: Any) -> tuple[uuid.UUID, int]:
    """A chat and its turn that handed a request to the queue, whose task has ended."""
    async with client.app.state.sessionmaker() as db:
        chats = ChatStore(db, DEV_ADMIN_ID)
        chat = (await chats.create_conversation("Pumps", application="chat")).id
        await db.commit()
    task_id = await _failed_task(
        client, "Write a report on page 4", conversation_id=chat, error="broke on page 4", **task
    )
    async with client.app.state.sessionmaker() as db:
        turn = await ChatStore(db, DEV_ADMIN_ID).add_message(
            chat, "assistant", "I'm handing this over", kind="handoff", agent_task_id=task_id
        )
        await db.commit()
        return chat, turn.id


async def _task_of(client: TestClient, turn: int) -> uuid.UUID:
    async with client.app.state.sessionmaker() as db:
        task_id = (await db.get(Message, turn)).agent_task_id
    assert task_id is not None
    return task_id


async def _confide(client: TestClient, project_id: uuid.UUID) -> None:
    async with client.app.state.sessionmaker() as db:
        (await db.get(Project, project_id)).confidential = True
        await db.commit()


def _told(client: TestClient) -> str:
    return json.dumps([look(client), client.get("/api/inbox", headers=AUTH).json()])


@pytest.mark.parametrize("looked_before", [False, True])
@pytest.mark.parametrize("status", ["failed", "done"])
async def test_a_task_of_a_filed_turn_is_told_with_its_akte(
    client: TestClient, store: ProjectStore, looked_before: bool, status: str
) -> None:
    """The turn is filed before the task ends or, by the person or the sorter, long after."""
    project = await akte(store)
    await _confide(client, project.id)
    chat, turn = await _handed_on(client, status=status, summary="it is on page 4")
    if looked_before:
        assert "page 4" in _told(client)
    filings = TurnFilings(client.app.state.sessionmaker)
    await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
    told = _told(client)
    assert "Heat pump" in told and "page 4" not in told
    # nothing is left to change, or every look would tell the open pages to look again
    assert not await inbox.sync(client.app.state.sessionmaker, DEV_ADMIN_ID)

    await filings.file(DEV_ADMIN_ID, chat, turn, None)  # taken out again: a task like any other
    assert "page 4" in _told(client) and "Heat pump" not in _told(client)
    await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
    assert "page 4" not in _told(client)

    # the filing goes with the chat, what the entry belongs to does not
    assert client.delete(f"/api/conversations/{chat}", headers=AUTH).status_code == 204
    told = _told(client)
    assert "Heat pump" in told and "page 4" not in told
    assert not await inbox.sync(client.app.state.sessionmaker, DEV_ADMIN_ID)


async def test_a_task_of_a_filed_turn_goes_with_its_akte(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    chat, turn = await _handed_on(client)
    done_chat, done_turn = await _handed_on(client, status="done", summary="it is on page 4")
    filings = TurnFilings(client.app.state.sessionmaker)
    await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
    await filings.file(DEV_ADMIN_ID, done_chat, done_turn, project.id)
    assert len(look(client)["notices"]) == len(look(client)["done"]) == 1
    await store.trash_project(DEV_ADMIN_ID, project.id)
    assert every(look(client)) == [] and look(client)["done"] == []
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")
    for _ in range(2):
        assert every(look(client)) == [] and look(client)["done"] == []
        assert client.get("/api/inbox", headers=AUTH).json()["items"] == []


async def test_an_akte_made_confidential_later_closes_what_its_run_said(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    run = {"scope": {"project": str(project.id)}, "application": "project"}
    await _failed_task(client, "Sum it up", **run, error="it broke on page 4")
    (notice,) = look(client)["notices"]
    assert "page 4" in notice["summary"]
    # read, but a failure stays until it is settled, and a read item is not renewed
    post(client, f"/api/inbox/{notice['ref_id']}/open")
    await _confide(client, project.id)
    told = _told(client)
    assert "Heat pump" in told and "page 4" not in told and "Sum it up" not in told


async def test_a_failure_does_not_drop_out_behind_newer_results(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inbox, "TASKS_SHOWN", 2)
    await _failed_task(client, "Compare two heat pumps")
    for n in range(3):
        await _failed_task(client, f"Read manual {n}", status="done")
    for _ in range(2):
        assert [e["title"] for e in look(client)["notices"]] == ["Failed: Compare two heat pumps"]


async def test_the_task_of_an_order_does_not_come_back_when_its_akte_is_deleted(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    node = await store.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Compare")
    node.source_app, node.target_app, node.body = "assistant", "research", "Compare them"
    task = await _failed_task(client, request_prompt(project.title, node))
    async with client.app.state.sessionmaker() as db:
        (await db.get(ProjectNode, node.id)).task_id = task
        await db.commit()
    assert every(look(client)) == []
    await store.trash_project(DEV_ADMIN_ID, project.id)
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")
    assert every(look(client)) == []
    assert client.get("/api/inbox", headers=AUTH).json()["items"] == []


def test_what_was_settled_before_settled_meant_read_does_not_wait(client: TestClient) -> None:
    item = add_item(kind="handover_failed", title="Hand-over failed: tariffs", urgent=True)
    assert not gone(client, item)
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(text("UPDATE inbox_items SET resolved_at = now() WHERE id = :i"), {"i": item})
    assert gone(client, item)


def test_the_inbox_cannot_put_an_undecided_proposal_away(client: TestClient) -> None:
    client.portal.call(_restart, client)
    [item] = client.get("/api/inbox", headers=AUTH).json()["items"]
    post(client, f"/api/inbox/{item['id']}/resolve")
    [again] = client.get("/api/inbox", headers=AUTH).json()["items"]
    assert again["id"] == item["id"] and again["unresolved"]


async def test_two_looks_at_once_make_one_item(client: TestClient) -> None:
    await _failed_task(client, "Compare two heat pumps")
    sm = client.app.state.sessionmaker
    changed = await asyncio.gather(*(inbox.sync(sm, DEV_ADMIN_ID) for _ in range(6)))
    assert sorted(changed) == [False] * 5 + [True]


# --- the list as a whole --------------------------------------------------------------------------


async def test_only_what_holds_work_up_is_counted(client: TestClient, store: ProjectStore) -> None:
    project = await akte(store)
    await store.with_actor(SYSTEM).create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="question", title="Which one?"
    )
    failed = add_item(kind="order_failed", title="Look at the disk", urgent=True)
    ready = add_item(kind="order_done", title="Tariffs compared")
    lab = add_item(kind="lab_finding", title="disk 91% full", urgent=True)
    async with client.app.state.sessionmaker() as db:
        db.add(
            Order(
                user_id=DEV_ADMIN_ID, target="research", topic="Tariffs",
                status="waiting", project_id=project.id,
            )
        )  # fmt: skip
        await db.commit()
    data = look(client)
    # an order's question back waits like an employee's; a failure is told, not counted
    assert [e["title"] for e in data["waiting"]] == [
        "An order has a question back: Tariffs",
        "Which one?",
    ]
    assert [e["ref_id"] for e in data["notices"]] == [failed]
    assert [i["id"] for i in data["done"]] == [ready]
    [topic] = data["reports"]
    assert topic["items"] == [lab]


async def test_everything_is_the_persons_own(client: TestClient, store: ProjectStore) -> None:
    project = await akte(store)
    await store.with_actor(SYSTEM).create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="question", title="Which one?"
    )
    await ChangeSetStore(client.app.state.sessionmaker).propose(DEV_ADMIN_ID, project.id, TREE)
    add_item(kind="order_failed", title="Look at the disk", urgent=True)
    _, other = make_user(TEST_DB_URL, f"o{uuid.uuid4().hex[:6]}", role="admin")
    assert look(client, who=other) == {
        "waiting": [], "notices": [], "suggestions": [], "done": [], "reports": [],
    }  # fmt: skip
    assert client.get("/api/overview").status_code == 401


async def test_a_confidential_akte_is_named_and_nothing_of_it(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store, "Doctor")
    asked = await store.with_actor(SYSTEM).create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="question", title="Which blood test?"
    )
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(
            text("UPDATE projects SET confidential = true WHERE id = :i"), {"i": project.id}
        )
    entry = waits(client, "question", asked.id)
    assert entry["title"] == "Doctor: something waits for you in this confidential case"
    assert entry["summary"] == ""


def _in_akte(project: Any, **kw: Any) -> str:
    """An item of the inbox's table that leads into an Akte."""
    item = add_item(**kw)
    ref = json.dumps({"module": "page.project", "props": {"project": str(project.id)}})
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(
            text("UPDATE inbox_items SET ref = CAST(:r AS jsonb) WHERE id = :i"),
            {"r": ref, "i": item},
        )
    return item


async def test_reminders_results_and_actions_of_a_confidential_akte_say_nothing_of_it(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store, "Doctor")
    reminder = _in_akte(project, kind="project_reminder", title="Blood test", summary="Doctor 1")
    result = _in_akte(project, kind="task_done", title="Blood test compared", summary="All fine")
    order = _in_akte(project, kind="order_failed", title="Doctor")
    task = await _failed_task(client, "Blood test")
    node = await store.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Blood test")
    async with client.app.state.sessionmaker() as db:
        (await db.get(ProjectNode, node.id)).task_id = task
        await db.commit()
    action = await _restart(client, task)
    assert waits(client, "notice", reminder)["title"] == "Reminder: Blood test"
    assert waits(client, "proposal", action)["akte"]["title"] == "Doctor"
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(
            text("UPDATE projects SET confidential = true WHERE id = :i"), {"i": project.id}
        )
    for kind, ref in (("notice", reminder), ("proposal", action)):
        entry = waits(client, kind, ref)
        assert entry["title"] == "Doctor: something waits for you in this confidential case"
        assert entry["summary"] == ""
    assert waits(client, "notice", order)["title"] == "An order failed: Doctor"
    [told] = [i for i in look(client)["done"] if i["id"] == result]
    assert (told["title"], told["summary"]) == ("Doctor", "")


@pytest.mark.parametrize("by_a_check", [False, True])
async def test_an_action_of_a_filed_turn_is_told_with_its_akte(
    client: TestClient, store: ProjectStore, by_a_check: bool
) -> None:
    project = await akte(store)
    chat, turn = await _handed_on(client)
    task = await _task_of(client, turn)
    if by_a_check:  # a coordinator's check asks, the turn names the coordinator
        task = await _failed_task(client, "a check", origin="child", parent_id=task)
    action = await _restart(client, task)
    assert waits(client, "proposal", action)["akte"] is None
    await TurnFilings(client.app.state.sessionmaker).file(DEV_ADMIN_ID, chat, turn, project.id)
    entry = waits(client, "proposal", action)
    assert entry["akte"] == {"id": str(project.id), "title": "Heat pump"}
    assert entry["summary"] == "web ran out of memory"
    await _confide(client, project.id)
    entry = waits(client, "proposal", action)
    assert entry["title"] == "Heat pump: something waits for you in this confidential case"
    assert entry["summary"] == ""


async def test_a_mistake_in_a_filed_answer_is_told_with_its_akte(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    sm = client.app.state.sessionmaker
    async with sm() as db:
        chats = ChatStore(db, DEV_ADMIN_ID)
        chat = (await chats.create_conversation("Pumps", application="chat")).id
        answer = (await chats.add_message(chat, "assistant", "It needs 9 kW")).id
        await ReviewStore(db, DEV_ADMIN_ID).add(
            chat, answer, "error", [{"claim": "It needs 9 kW"}], (None, None), (None, None)
        )
        await db.commit()

    def summary() -> str:
        [notice] = look(client)["notices"]
        assert notice["title"] == "A second look found a mistake in an answer"
        return notice["summary"]

    await TurnFilings(sm).file(DEV_ADMIN_ID, chat, answer, project.id)
    assert summary() == "It needs 9 kW"
    await _confide(client, project.id)
    assert summary() == "Heat pump"
    await store.trash_project(DEV_ADMIN_ID, project.id)
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")
    assert summary() == ""


async def test_a_late_spoken_answer_is_told_with_the_akte_its_turn_is_filed_in(
    client: TestClient, store: ProjectStore
) -> None:
    sm = client.app.state.sessionmaker
    project = await akte(store)
    chat, turn = await _handed_on(client, status="canceled")
    late = {"content": "It is on page 4.", "message_id": turn}
    await client.app.state.voice.tell_later(DEV_ADMIN_ID, chat, "Which page?", late, "en")
    assert "page 4" in _told(client)
    filings = TurnFilings(sm)
    await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
    [item] = look(client)["done"]
    assert item["ref"]["akte"]["title"] == "Heat pump" and "page 4" in item["summary"]
    assert not await inbox.sync(sm, DEV_ADMIN_ID)

    await _confide(client, project.id)
    told = _told(client)
    assert "Heat pump" in told and "page 4" not in told and "Which page" not in told
    await filings.file(DEV_ADMIN_ID, chat, turn, None)  # taken out again
    assert "page 4" in _told(client) and "Heat pump" not in _told(client)
    await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
    assert "page 4" not in _told(client)

    # the filing goes with the chat, what the entry belongs to does not
    assert client.delete(f"/api/conversations/{chat}", headers=AUTH).status_code == 204
    told = _told(client)
    assert "Heat pump" in told and "page 4" not in told
    assert not await inbox.sync(sm, DEV_ADMIN_ID)

    # nor does it come back once that Akte is deleted as well
    await store.trash_project(DEV_ADMIN_ID, project.id)
    assert "page 4" not in _told(client)
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")
    assert "page 4" not in _told(client)


async def test_a_late_spoken_answer_goes_with_its_akte(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    chat, turn = await _handed_on(client, status="canceled")
    late = {"content": "It is on page 4.", "message_id": turn}
    await client.app.state.voice.tell_later(DEV_ADMIN_ID, chat, "Which page?", late, "en")
    await TurnFilings(client.app.state.sessionmaker).file(DEV_ADMIN_ID, chat, turn, project.id)
    assert len(look(client)["done"]) == 1
    await store.trash_project(DEV_ADMIN_ID, project.id)
    assert look(client)["done"] == []
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")
    for _ in range(2):
        assert look(client)["done"] == []
        assert client.get("/api/inbox", headers=AUTH).json()["items"] == []


async def test_the_list_of_the_inbox_names_a_confidential_akte_and_nothing_of_it(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store, "Doctor")
    for kind in ("project_reminder", "fix_blocked"):
        _in_akte(project, kind=kind, title="Blood test", summary="Which one?")
    add_item(kind="project_reminder", title="Call the installer")
    await _confide(client, project.id)
    items = client.get("/api/inbox", headers=AUTH).json()["items"]
    assert sorted((i["title"], i["summary"]) for i in items) == [
        ("Call the installer", ""), ("Doctor", ""), ("Doctor", ""),
    ]  # fmt: skip


async def test_an_action_in_the_list_of_the_inbox_is_told_with_its_akte(
    client: TestClient, store: ProjectStore
) -> None:
    sm = client.app.state.sessionmaker
    project = await akte(store)
    chat, turn = await _handed_on(client, status="canceled")
    action = await _restart(client, await _task_of(client, turn))

    def listed() -> dict[str, Any]:
        [item] = client.get("/api/inbox", headers=AUTH).json()["items"]
        assert item["kind"] == "proposal" and item["unresolved"]
        return item

    first = listed()
    assert first["summary"] == "restarts web" and "akte" not in first["ref"]
    post(client, f"/api/inbox/{first['id']}/open")  # read, but it still waits
    await TurnFilings(sm).file(DEV_ADMIN_ID, chat, turn, project.id)
    assert listed()["ref"]["akte"] == {"id": str(project.id), "title": "Heat pump"}
    assert listed()["summary"] == "restarts web"
    await _confide(client, project.id)
    assert (listed()["title"], listed()["summary"]) == ("Heat pump", "")
    assert not await inbox.sync(sm, DEV_ADMIN_ID, client.app.state.proposals)
    # the filing goes with the chat, what the entry belongs to does not
    assert client.delete(f"/api/conversations/{chat}", headers=AUTH).status_code == 204
    assert (listed()["title"], listed()["summary"]) == ("Heat pump", "")
    entry = waits(client, "proposal", action)  # the Overview says the same
    assert entry["akte"]["id"] == str(project.id) and entry["summary"] == ""
    # it can still be decided, whatever happens to the Akte
    await store.trash_project(DEV_ADMIN_ID, project.id)
    assert (listed()["title"], listed()["summary"]) == ("Heat pump", "")
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")
    assert listed()["summary"] == "" == waits(client, "proposal", action)["summary"]
    assert not await inbox.sync(sm, DEV_ADMIN_ID, client.app.state.proposals)
    post(client, f"/api/agent/proposals/{action}/refuse")
    assert client.get("/api/inbox", headers=AUTH).json()["items"] == []


@pytest.mark.parametrize("deleted", ["message", "node"])
async def test_an_action_keeps_its_akte_when_what_tied_them_is_deleted(
    client: TestClient, store: ProjectStore, deleted: str
) -> None:
    """The chat is still there, and so is the Akte."""
    sm = client.app.state.sessionmaker
    project = await akte(store)
    chat, turn = await _handed_on(client, status="canceled")
    task_id = await _task_of(client, turn)
    action = await _restart(client, task_id)
    if deleted == "message":
        await TurnFilings(sm).file(DEV_ADMIN_ID, chat, turn, project.id)
    else:
        node = await store.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Restart")
        async with sm() as db:
            (await db.get(ProjectNode, node.id)).task_id = task_id
            await db.commit()
    await _confide(client, project.id)

    def told() -> tuple[str, str, str]:
        [item] = client.get("/api/inbox", headers=AUTH).json()["items"]
        return item["title"], item["summary"], waits(client, "proposal", action)["summary"]

    assert told() == ("Heat pump", "", "")
    if deleted == "message":
        async with sm() as db:
            assert await ChatStore(db, DEV_ADMIN_ID).delete_message(chat, turn)
            await db.commit()
    else:
        await store.trash_node(DEV_ADMIN_ID, node.id)
        await store.purge_node(DEV_ADMIN_ID, node.id, confirm_title="Restart")
    assert told() == ("Heat pump", "", "")
    assert not await inbox.sync(sm, DEV_ADMIN_ID, client.app.state.proposals)


async def test_an_action_follows_its_akte_and_the_turn_taken_out_of_it(
    client: TestClient, store: ProjectStore
) -> None:
    sm = client.app.state.sessionmaker
    project = await akte(store)
    chat, turn = await _handed_on(client, status="canceled")
    action = await _restart(client, await _task_of(client, turn))
    await TurnFilings(sm).file(DEV_ADMIN_ID, chat, turn, project.id)

    async def told(confidential: bool) -> tuple[str, str]:
        async with sm() as db:
            (await db.get(Project, project.id)).confidential = confidential
            await db.commit()
        [item] = client.get("/api/inbox", headers=AUTH).json()["items"]
        assert not await inbox.sync(sm, DEV_ADMIN_ID, client.app.state.proposals)
        return item["summary"], waits(client, "proposal", action)["summary"]

    words = ("restarts web", "web ran out of memory")
    assert await told(True) == ("", "")
    assert await told(False) == words  # open again
    assert await told(True) == ("", "")
    await TurnFilings(sm).file(DEV_ADMIN_ID, chat, turn, None)  # like any other from then on
    assert await told(True) == words


def _open_words(client: TestClient) -> str:
    """What stands open: the card of an entry opens on a click only."""
    data = look(client)
    shown = [(e["title"], e["summary"]) for e in [*every(data), *data["done"]]]
    return json.dumps([shown, client.get("/api/inbox", headers=AUTH).json()])


async def _said(client: TestClient, chat: uuid.UUID, *words: str) -> list[int]:
    """Turns of a chat, question and answer; the ids of the answers."""
    turns = []
    async with client.app.state.sessionmaker() as db:
        chats = ChatStore(db, DEV_ADMIN_ID)
        for word in words:
            await chats.add_message(chat, "user", f"What about the {word}?")
            answer = f"The {word} is fine."
            turns.append((await chats.add_message(chat, "assistant", answer, duration_ms=1)).id)
            await db.commit()  # each at a time of its own
    return turns


async def _handed_over(
    client: TestClient,
    chat: uuid.UUID,
    status: str = "done",
    meanwhile: Any = None,
    before_the_end: Any = None,
) -> uuid.UUID:
    """A hand-over from the chat to another application, whose work has ended; the task that did
    it. ``meanwhile``: while the model drafts, ``before_the_end``: while the work goes on."""
    service = client.app.state.handovers

    async def ask(system: str, _text: str, max_tokens: int = 700) -> str | None:
        if system != handover.DOSSIER_SYSTEM:
            return "The valve is worn."
        if meanwhile is not None:
            await meanwhile()
        return None

    service._ask = ask
    body = {"to_application": "admin", "conversation_id": str(chat), "note": "Check the valve"}
    r = client.post("/api/handovers", headers=AUTH, json=body)
    assert r.status_code == 201, r.text
    made = r.json()["id"]
    task_id = await _failed_task(
        client, "Hand-over", status=status, summary="It is worn: the valve."
    )
    async with client.app.state.sessionmaker() as db:
        row = await db.get(Handover, uuid.UUID(made))
        row.status, row.task_id = "sent", task_id
        task = await db.get(AgentTask, task_id)
        await db.commit()
    if before_the_end is not None:
        await before_the_end(task_id)
    await service._finish(uuid.UUID(made), task, ([], []))
    return task_id


async def _new_chat(client: TestClient) -> uuid.UUID:
    async with client.app.state.sessionmaker() as db:
        chat = await ChatStore(db, DEV_ADMIN_ID).create_conversation("Pumps", application="chat")
        await db.commit()
        return chat.id


@pytest.mark.parametrize("status", ["done", "failed"])
async def test_a_hand_over_is_told_with_the_akte_of_the_turns_it_was_written_from(
    client: TestClient, store: ProjectStore, status: str
) -> None:
    sm = client.app.state.sessionmaker
    pump, garden = await akte(store), await akte(store, "Garden")
    chat = await _new_chat(client)
    first, second = await _said(client, chat, "pump", "hedge")
    await _handed_over(client, chat, status)

    def named() -> str | None:
        [item] = client.get("/api/inbox", headers=AUTH).json()["items"]
        return item["ref"].get("akte", {}).get("title")

    assert "valve" in _open_words(client) and named() is None
    filings = TurnFilings(sm)
    await filings.file(DEV_ADMIN_ID, chat, first, pump.id)
    assert named() == "Heat pump"
    await filings.file(DEV_ADMIN_ID, chat, second, garden.id)
    assert named() == "Garden" and "valve" in _open_words(client)  # the last one
    assert not await inbox.sync(sm, DEV_ADMIN_ID)

    await _confide(client, pump.id)  # a confidential one counts, wherever it stands
    assert named() == "Heat pump" and "valve" not in _open_words(client)
    assert not await inbox.sync(sm, DEV_ADMIN_ID)
    await filings.file(DEV_ADMIN_ID, chat, first, None)  # taken out again
    assert named() == "Garden" and "valve" in _open_words(client)
    await filings.file(DEV_ADMIN_ID, chat, first, pump.id)
    assert named() == "Heat pump"

    # the filing goes with its answer and with the chat, what the entry belongs to does not
    async with sm() as db:
        assert await ChatStore(db, DEV_ADMIN_ID).delete_message(chat, first)
        await db.commit()
    assert named() == "Heat pump" and "valve" not in _open_words(client)
    assert client.delete(f"/api/conversations/{chat}", headers=AUTH).status_code == 204
    assert named() == "Heat pump" and "valve" not in _open_words(client)
    assert not await inbox.sync(sm, DEV_ADMIN_ID)

    await store.trash_project(DEV_ADMIN_ID, pump.id)
    assert client.get("/api/inbox", headers=AUTH).json()["items"] == []
    await store.purge_project(DEV_ADMIN_ID, pump.id, confirm_title="Heat pump")
    for _ in range(2):
        assert "valve" not in _open_words(client)
        assert client.get("/api/inbox", headers=AUTH).json()["items"] == []


async def test_only_the_turns_a_hand_over_was_written_from_count(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    await _confide(client, project.id)
    chat = await _new_chat(client)
    early, *read = await _said(client, chat, "roof", "pump", "hedge", "gate", "lamp")
    assert 2 * len(read) == handover.CONTEXT_MESSAGES
    later: list[int] = []

    async def meanwhile() -> None:  # the person writes on while the model drafts
        later.extend(await _said(client, chat, "door"))

    await _handed_over(client, chat, meanwhile=meanwhile)
    filings = TurnFilings(client.app.state.sessionmaker)
    for turn, counts in ((early, False), (later[0], False), (read[0], True), (read[-1], True)):
        await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
        assert ("valve" not in _open_words(client)) is counts, turn
        await filings.file(DEV_ADMIN_ID, chat, turn, None)


@pytest.mark.parametrize("took", [600_000, None])
async def test_the_answer_to_the_last_question_counts_for_a_hand_over(
    client: TestClient, store: ProjectStore, took: int | None
) -> None:
    """It was still being written: the turn is read by its question. One the hub worded itself, or
    that was stopped, does not say how long it took."""
    project = await akte(store)
    await _confide(client, project.id)
    chat = await _new_chat(client)
    sm = client.app.state.sessionmaker
    turns = await _said(client, chat, "roof", "pump", "hedge", "gate")
    async with sm() as db:
        chats = ChatStore(db, DEV_ADMIN_ID)
        await chats.add_message(chat, "user", "And the lamp?")
        await db.commit()
        answer = (await chats.add_message(chat, "assistant", "", status="running")).id
        await db.commit()
    await _handed_over(client, chat)
    async with sm() as db:
        row = await db.get(Message, answer)
        row.content, row.status, row.duration_ms = "The lamp is fine.", "complete", took
        await db.commit()
    filings = TurnFilings(sm)
    for turn in (turns[0], answer):
        await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
        assert "valve" not in _open_words(client), turn
        await filings.file(DEV_ADMIN_ID, chat, turn, None)
        assert "valve" in _open_words(client)


async def test_a_hand_over_keeps_the_akten_of_a_deleted_chat(
    client: TestClient, store: ProjectStore
) -> None:
    pump, garden = await akte(store), await akte(store, "Garden")
    chat = await _new_chat(client)
    filings = TurnFilings(client.app.state.sessionmaker)
    turns = await _said(client, chat, "pump", "hedge")
    for turn, place in zip(turns, (pump, garden), strict=True):
        await filings.file(DEV_ADMIN_ID, chat, turn, place.id)

    async def the_chat_goes(_task: uuid.UUID) -> None:
        r = client.delete(f"/api/conversations/{chat}", headers=AUTH)
        assert r.status_code == 204

    filed: list[str] = []

    async def put_upload(*args: Any) -> None:
        filed.append(args[-1])

    client.app.state.handovers.knowledge = SimpleNamespace(put_upload=put_upload)
    await _handed_over(client, chat, before_the_end=the_chat_goes)

    def named() -> str:
        [item] = client.get("/api/inbox", headers=AUTH).json()["items"]
        return item["ref"]["akte"]["title"]

    assert named() == "Garden" and "valve" in _open_words(client)  # the last one
    await _confide(client, pump.id)  # every turn that was read still counts
    assert named() == "Heat pump" and "valve" not in _open_words(client)
    assert not await inbox.sync(client.app.state.sessionmaker, DEV_ADMIN_ID)
    # the file goes where every finished hand-over's goes
    assert len(filed) == 1 and "valve" in filed[0]


async def test_a_message_deleted_while_the_draft_is_written_still_counts(
    client: TestClient, store: ProjectStore
) -> None:
    sm = client.app.state.sessionmaker
    project = await akte(store)
    await _confide(client, project.id)
    chat = await _new_chat(client)
    turn, _other = await _said(client, chat, "pump", "hedge")
    await TurnFilings(sm).file(DEV_ADMIN_ID, chat, turn, project.id)

    async def meanwhile() -> None:
        async with sm() as db:
            assert await ChatStore(db, DEV_ADMIN_ID).delete_message(chat, turn)
            await db.commit()

    await _handed_over(client, chat, meanwhile=meanwhile)
    assert "valve" not in _open_words(client)


@pytest.mark.parametrize("confidential", [True, False])
async def test_an_akte_deleted_for_good_before_a_hand_over_ends(
    client: TestClient, store: ProjectStore, confidential: bool
) -> None:
    """A confidential one is not forgotten because another turn lies in an open one."""
    pump, garden = await akte(store), await akte(store, "Garden")
    chat = await _new_chat(client)
    filings = TurnFilings(client.app.state.sessionmaker)
    turns = await _said(client, chat, "pump", "hedge")
    for turn, place in zip(turns, (pump, garden), strict=True):
        await filings.file(DEV_ADMIN_ID, chat, turn, place.id)
    if confidential:
        await _confide(client, pump.id)

    async def the_akte_goes(_task: uuid.UUID) -> None:
        await store.trash_project(DEV_ADMIN_ID, pump.id)
        await store.purge_project(DEV_ADMIN_ID, pump.id, confirm_title="Heat pump")

    await _handed_over(client, chat, before_the_end=the_akte_goes)
    assert ("valve" in _open_words(client)) is not confidential


@pytest.mark.parametrize("last", ["chat", "akte"])
async def test_what_came_after_the_draft_of_a_hand_over_is_kept(
    client: TestClient, store: ProjectStore, last: str
) -> None:
    """The turn is filed, and its Akte made confidential, once the hand-over is written: both
    count when the chat and the Akte are gone, whichever goes first."""
    project = await akte(store)
    chat = await _new_chat(client)
    turn, _other = await _said(client, chat, "pump", "hedge")

    async def the_chat_goes() -> None:
        r = client.delete(f"/api/conversations/{chat}", headers=AUTH)
        assert r.status_code == 204

    async def the_akte_goes() -> None:
        await store.trash_project(DEV_ADMIN_ID, project.id)
        await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title="Heat pump")

    async def before_the_end(_task: uuid.UUID) -> None:
        filings = TurnFilings(client.app.state.sessionmaker)
        await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
        if last == "akte":
            await the_chat_goes()
        await _confide(client, project.id)
        await the_akte_goes()
        if last == "chat":
            await the_chat_goes()

    await _handed_over(client, chat, before_the_end=before_the_end)
    assert "valve" not in _open_words(client)
    async with client.app.state.sessionmaker() as db:
        [kept] = (await db.scalars(select(Handover.akten))).all()
    assert [(k["message"], k["confidential"]) for k in kept] == [(turn, True)]


async def test_the_work_of_a_hand_over_is_told_with_its_akte(
    client: TestClient, store: ProjectStore
) -> None:
    sm = client.app.state.sessionmaker
    project = await akte(store)
    chat = await _new_chat(client)
    [turn] = await _said(client, chat, "pump")
    filings = TurnFilings(sm)
    await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
    seen: list[bool] = []

    async def works(task_id: uuid.UUID) -> None:
        async with sm() as db:
            row = await db.get(AgentTask, task_id)
            row.status, row.finished_at, row.title = "running", None, "Check the valve"
            await db.commit()
        action = await _restart(client, task_id)

        def told() -> tuple[str | None, bool, str, str]:
            running = client.get("/api/overview/running", headers=AUTH).json()["running"]
            [run] = [r for r in running if r["ref_id"] == str(task_id)]
            [item] = client.get("/api/inbox", headers=AUTH).json()["items"]
            where = (run.get("akte") or {}).get("title")
            asked = waits(client, "proposal", action)["summary"]
            return where, "valve" in run["title"], item["summary"], asked

        words = ("restarts web", "web ran out of memory")
        assert told() == ("Heat pump", True, *words)
        await _confide(client, project.id)
        assert told() == ("Heat pump", False, "", "")
        await filings.file(DEV_ADMIN_ID, chat, turn, None)  # taken out again
        assert told() == (None, True, *words)
        await filings.file(DEV_ADMIN_ID, chat, turn, project.id)
        assert client.delete(f"/api/conversations/{chat}", headers=AUTH).status_code == 204
        assert told() == ("Heat pump", False, "", "")
        assert not await inbox.sync(sm, DEV_ADMIN_ID, client.app.state.proposals)
        seen.append(True)

    await _handed_over(client, chat, before_the_end=works)
    assert seen


async def test_an_item_that_is_opened_or_settled_is_told_as_in_the_list(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    reminder = _in_akte(project, kind="project_reminder", title="Call the installer")

    def answers() -> list[tuple[str, str]]:
        out = [post(client, f"/api/inbox/{reminder}/{step}") for step in ("open", "resolve")]
        return [(a["title"], a["summary"]) for a in out]

    [(title, summary), _] = first = answers()
    assert title == "Call the installer" and first[1] == (title, summary)
    await _confide(client, project.id)
    assert answers() == [("Heat pump", "")] * 2
    await store.trash_project(DEV_ADMIN_ID, project.id)
    assert answers() == [("", "")] * 2
    await store.purge_project(DEV_ADMIN_ID, project.id, confirm_title=project.title)
    assert answers() == [("", "")] * 2


async def test_nothing_of_a_deleted_akte_waits(client: TestClient, store: ProjectStore) -> None:
    project = await akte(store)
    reminder = _in_akte(project, kind="project_reminder", title="Call the installer")
    assert not gone(client, reminder)
    asked = await store.with_actor(SYSTEM).create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="question", title="Which one?"
    )
    row = await ChangeSetStore(client.app.state.sessionmaker).propose(
        DEV_ADMIN_ID, project.id, TREE
    )
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(
            text("UPDATE projects SET trashed_at = now() WHERE id = :i"), {"i": project.id}
        )
    assert gone(client, asked.id) and gone(client, row.id) and gone(client, reminder)


def _lab(*findings: dict[str, Any]) -> InboxItem:
    return InboxItem(id=uuid.uuid4(), kind="lab_finding", title="t", ref={"findings": [*findings]})


def test_reports_are_one_entry_per_topic_and_count_repeats() -> None:
    disk = {"kind": "disk", "node": "node-amd", "text": "91% full", "fingerprint": "a"}
    other = {"kind": "disk", "node": "node-nvidia", "text": "95% full", "fingerprint": "b"}
    unit = {"kind": "unit", "node": "node-amd", "text": "cron failed", "fingerprint": "c"}
    first, second = _lab(disk, unit), _lab(disk, other)
    topics = {t["topic"]: t for t in overview.reports([first, second])}
    assert set(topics) == {"disk", "unit"}
    assert topics["disk"]["nodes"] == ["node-amd", "node-nvidia"]
    assert [f["times"] for f in topics["disk"]["findings"]] == [2, 1]
    assert topics["disk"]["items"] == [str(first.id), str(second.id)]


# --- titles ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["en", "de"])
def test_every_change_that_can_be_prepared_has_a_sentence(lang: str) -> None:
    writes = {n for n in SPECS if n not in READ_ONLY and n not in PROPOSE}
    assert writes <= overview_titles.CALLS, writes - overview_titles.CALLS
    for name in writes:
        row = SimpleNamespace(operations=[{"op": "call", "capability": name}], preview=[{}])
        title = overview_titles.change_set(row, "Heat pump", lang)
        assert title and not INTERNAL.search(title) and "{" not in title


@pytest.mark.parametrize("lang", ["en", "de"])
def test_no_proposal_is_called_by_its_internal_name(lang: str) -> None:
    for cap in [*MANUAL_CAPABILITIES, *overview_titles._PROPOSAL[lang], "some.new_action"]:
        for effect in ("does a thing", f"runs {cap}", ""):
            given = {"kind": "x", "capability": cap, "node": "node-amd", "input": {}}
            title = overview_titles.proposal({**given, "effect": effect}, lang)
            assert title.startswith("node-amd: ") and cap not in title


def test_an_entry_of_the_inbox_project_is_called_by_the_shown_name() -> None:
    def title(target: str, akte: str) -> str:
        done = [{"op": "call", "capability": "project.node.complete"}]
        row = SimpleNamespace(operations=done, preview=[{"call": {"target": target}}])
        return overview_titles.change_set(row, akte, "en")

    assert title("Inbox 3", "Not assigned").startswith("Not assigned 3: ")
    # a case a person named so keeps its name
    assert title("Inbox zero 3", "Inbox zero").startswith("Inbox zero 3: ")


def test_a_place_to_open_is_called_a_suggestion() -> None:
    """D139 item 4: the click opens a place, so the line never says that a file is changed."""
    card = {"kind": "open_place", "capability": "files.show", "node": "node-amd", "effect": "x"}
    at = {**card, "input": {"place": "file", "path": "/srv/web/config.yml", "old": "a", "new": "b"}}
    setting = {**card, "input": {"place": "node_settings", "new": "b"}}
    said = [overview_titles.proposal(p, lang) for p in (at, setting) for lang in ("en", "de")]
    assert said == [
        "node-amd: open /srv/web/config.yml at a suggested change",
        "node-amd: /srv/web/config.yml an der Stelle einer vorgeschlagenen Änderung öffnen",
        "node-amd: open its settings page for a suggested change",
        "node-amd: die Einstellungsseite für eine vorgeschlagene Änderung öffnen",
    ]


def test_a_prompt_of_the_hub_is_never_a_title() -> None:
    clean = overview_titles.without_prompt
    assert clean("[request from assistant to dev]\nFix  the bug") == "Fix the bug"
    assert clean("Ziel: [Message from the hub] Weiter") == "Weiter"
    assert clean("[request from assistant to dev, cut off befo") == ""
    for lead in ("Sub-task blocked", "Teilaufgabe blockiert"):  # the line says it already
        title = overview_titles.inbox_item("fix_blocked", f"{lead}: 1.2 Store", "project", "en")
        assert title == "The drafts of a fix keep failing: 1.2 Store"
    title = overview_titles.inbox_item("task_failed", "[request from ass", "research", "en")
    assert title == "A task of Research failed"


# --- whose turn it is, for the board of an Akte ---------------------------------------------------


def turns_of(client: TestClient, project: Any, who: dict[str, str] = AUTH) -> Any:
    return client.get(f"/api/overview/turns/{project.id}", headers=who)


async def test_each_task_says_whose_turn_it_is(client: TestClient, store: ProjectStore) -> None:
    project = await akte(store)
    mine = store.with_actor(Actor("person"))

    async def task(title: str, status: str | None = None, **more: Any) -> Any:
        made = await mine.create_node(DEV_ADMIN_ID, project.id, kind="task", title=title, **more)
        if status:
            made = await mine.update_node(
                DEV_ADMIN_ID, made.id, revision=made.revision, status=status
            )
        return made

    idle = await task("Not started")
    look_at = await task("Finished by the agent", "in_review")
    stuck = await task("Failed its check", "blocked")
    running = await task("At work", "in_progress")
    done = await task("Old", "done")
    waits = await task("Comes later", "blocked")
    await mine.add_relation(DEV_ADMIN_ID, waits.id, idle.id, "blocked_by")
    asked = await task("Has a question", "in_review")
    question = await store.with_actor(Actor("app", app="research")).create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="question",
        title="Which two tools?", parent_id=asked.id,
    )  # fmt: skip
    await store.set_scope(
        DEV_ADMIN_ID, project.id, revision=1, scope={"dev": {"request_report": "confirm"}}
    )
    released = await task("Wants a go")
    await MessageService(store, None).send_request(
        DEV_ADMIN_ID, True, project.id, target="dev", payload={"topic": "Branch"},
        parent_id=released.id,
    )  # fmt: skip
    await MessageService(store, None).send_request(
        DEV_ADMIN_ID, True, project.id, target="dev", payload={"topic": "For the whole Akte"}
    )

    r = turns_of(client, project)
    assert r.status_code == 200, r.text
    told = {k: v["turn"] for k, v in r.json()["turns"].items()}
    assert {
        t: told[str(n.id)]
        for t, n in [
            ("idle", idle), ("look", look_at), ("stuck", stuck), ("running", running),
            ("done", done), ("waits", waits), ("asked", asked), ("released", released),
        ]
    } == {
        "idle": "idle", "look": "look", "stuck": "stuck", "running": "running",
        "done": "done", "waits": "idle", "asked": "answer", "released": "click",
    }  # fmt: skip
    assert r.json()["turns"][str(waits.id)]["waits_for"] == idle.number
    # the card of a task leads to the entry that asks, not to the task
    assert r.json()["turns"][str(asked.id)]["entry"] == str(question.id)
    place = await store.get_node(
        DEV_ADMIN_ID, uuid.UUID(r.json()["turns"][str(released.id)]["entry"])
    )
    assert place.msg_state == "awaiting_click"
    assert r.json()["turns"][str(look_at.id)]["entry"] is None
    assert r.json()["elsewhere"] == 1  # the order for the whole Akte
    _, member = make_user(TEST_DB_URL, f"m{uuid.uuid4().hex[:6]}")
    assert turns_of(client, project, member).status_code == 404


async def test_a_fix_that_waits_its_turn_runs_and_one_that_passed_waits_for_the_click(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue = await _issue(client)
    (tmp_path / "request").mkdir()
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(DEV_ADMIN_ID, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    monkeypatch.setattr(client.app.state, "fixes", service)
    monkeypatch.setattr(issue_fixes.build_info, "BUILD", "643dde6-overlay")

    def turn() -> str:
        return str(
            turns_of(client, SimpleNamespace(id=issue.project_id)).json()["turns"][str(issue.id)][
                "turn"
            ]
        )

    for state in ("waiting", "queued", "applying", "testing"):
        async with client.app.state.sessionmaker() as db:
            row = await db.get(IssueFix, fix.id)
            row.state = state
            await db.commit()
        assert turn() == "running", state
    async with client.app.state.sessionmaker() as db:
        (await db.get(IssueFix, fix.id)).state = "draft"
        await db.commit()
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*service._tasks)
    assert turn() == "click"


async def test_finished_work_waits_for_the_persons_look(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store)
    mine = store.with_actor(Actor("person"))
    task = await mine.create_node(DEV_ADMIN_ID, project.id, kind="task", title="Store the pages")
    assert gone(client, task.id)
    task = await mine.update_node(DEV_ADMIN_ID, task.id, revision=task.revision, status="in_review")
    entry = waits(client, "review", task.id)
    assert entry["title"] == f"{task.number} Store the pages"
    assert entry["open"]["props"]["node"] == str(task.id)
    # the board takes the task's own status, it is not a click
    assert turns_of(client, project).json()["turns"][str(task.id)]["turn"] == "look"
    await mine.update_node(DEV_ADMIN_ID, task.id, revision=task.revision, status="done")
    assert gone(client, task.id)


async def test_an_akte_gets_a_short_name_that_names_its_entries(
    client: TestClient, store: ProjectStore
) -> None:
    first = await akte(store, "Topcoat Charlie")
    second = await akte(store, "Tee und Cola")
    assert (first.identifier, second.identifier) == ("TC", "TUC")
    assert (await akte(store, "Wärmepumpe")).identifier == "WAR"
    assert (await akte(store, "Warten")).identifier == "WAR2"
    task = await store.with_actor(Actor("person")).create_node(
        DEV_ADMIN_ID, first.id, kind="task", title="Store"
    )
    r = client.get(f"/api/project/projects/{first.id}", headers=AUTH)
    assert r.json()["nodes"][0]["ref"] == f"TC {task.number}"

    async def nodes_of(_pid: str) -> list[Any]:
        return [task]

    found = await project_refs.resolve(
        {"node_id": f"tc {task.number}", "project_id": str(second.id)},
        [first, second],
        nodes_of,
    )
    assert found["node_id"] == str(task.id)


async def test_new_ablagen_get_a_short_name_and_search_names_entries_with_it(
    client: TestClient, store: ProjectStore
) -> None:
    project = await akte(store, "Topcoat Delta")
    await store.with_actor(Actor("person")).create_node(
        DEV_ADMIN_ID, project.id, kind="task", title="Store"
    )
    r = client.get("/api/project/nodes", params={"filter": "done = false"}, headers=AUTH)
    assert "TD 1" in [n["ref"] for n in r.json()["nodes"]]
    _, member = make_user(TEST_DB_URL, f"m{uuid.uuid4().hex[:6]}")
    made = client.get("/api/project/projects", headers=member).json()["projects"]
    assert all(p["identifier"] for p in made if not p["inbox"])
