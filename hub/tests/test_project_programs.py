"""A project task that names a block program (W3): reading the task, the rows, the sources."""

import asyncio
import json
import re
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.test_project_runs import FakeLook
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.blocks.engine import RunResult
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.models import AgentEvidence, AgentTask, ProjectNode
from topcoat_hub.project_check import SecondLookResult
from topcoat_hub.project_programs import (
    UNKNOWN,
    Source,
    expand_rows,
    gathered_rows,
    number_sources,
    parse_rows,
    render_document,
)
from topcoat_hub.project_revise import UNCONFIRMED, parse_revision, unknown_refs
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.task_run import RunError, TaskRun, check, run_of


@pytest.fixture(autouse=True)
def places(client: TestClient) -> None:
    """No node is connected in the test hub: the batch gets two places."""

    async def two(targets: set[str]) -> int:
        return 2

    client.app.state.project_runs.places = two


BODY = ""
RUN = {
    "application": "dev",
    "program": "wiki_check",
    "page": "Hub Aufbau~abc.md",
    "result": ["Aussage", "Befund", "Beleg"],
}


def _run(run: dict[str, Any]) -> TaskRun:
    """How a task with this ``run`` is run, after the checks a write makes."""
    return run_of(SimpleNamespace(body="", run=check(run)))


def test_a_task_names_its_program_and_its_page() -> None:
    assert _run(RUN).program == "wiki_check" and _run(RUN).page == "Hub Aufbau~abc.md"
    assert _run({"application": "dev"}).program is None and _run({}).page is None
    with pytest.raises(RunError, match=r"run\.program"):
        check({"program": "Wiki Check"})  # not a program name


def test_rows_are_read_as_objects_and_a_round_without_one_is_none() -> None:
    rows = parse_rows(['{"Aussage": "a"}', "", "no object", 'Here: {"Aussage": "b",}'])
    assert rows[0] == {"Aussage": "a"} and rows[1] is None and rows[2] is None
    assert rows[3] == {"Aussage": "b"}  # a trailing comma is repaired


def test_sources_get_one_number_per_run_and_a_beleg_follows_them() -> None:
    tools = [{"ref": "F1", "text": "guide", "node": "hub"}, {"ref": "F2", "text": "list"}]
    rows = [
        {"Aussage": "a", "Befund": "veraltet", "Beleg": "F2, E1 Zeile 3"},
        None,  # a round that wrote nothing
        {"Aussage": "c", "Befund": "aktuell", "Beleg": "E2 and E9"},
    ]
    reads = [
        [{"ref": "E1", "excerpt": "first read", "tag": "live"}],
        [],
        [
            {"ref": "E1", "excerpt": "", "tag": "live"},
            {"ref": "E2", "excerpt": "kept", "tag": "doc"},
        ],
    ]
    table, sources = number_sources(rows, tools, reads)
    assert [s.ref for s in sources] == ["E1", "E2", "E3", "E4"]
    assert [s.excerpt for s in sources] == ["guide", "list", "first read", "kept"]
    assert table[0]["Beleg"] == "E2, E3 Zeile 3"  # F2 is the second tool read, E1 the row's read
    # the row's own E2 is E4; E9 it never read names no source, not another one's number
    assert table[1]["Beleg"] == f"E4 and {UNKNOWN}"
    assert len(table) == 2 and table[0]["Aussage"] == "a"
    # a row that names no source the run has is left out; the others stay
    lone, _ = number_sources(
        [{"Aussage": "x", "Beleg": "-"}, {"Aussage": "y", "Beleg": "F1"}], tools, []
    )
    assert [r["Aussage"] for r in lone] == ["y"]


def test_every_row_list_counts_in_the_order_written_with_its_own_tasks() -> None:
    texts, tasks = gathered_rows(
        {"page": "p", "rows_facts": ['{"a": 1}', '{"a": 2}'], "open": ["o"], "rows": ['{"a": 3}']},
        {"rows": [["t1", "t2"]]},
    )
    assert texts == ['{"a": 1}', '{"a": 2}', '{"a": 3}']
    assert tasks == [[], [], ["t1", "t2"]]  # rows from the facts have no agent task


# --- through the project: a batch runs the program, the project judges its rows ------------------


class FakeRun:
    def __init__(self, result: RunResult) -> None:
        self.result = result
        self.task: asyncio.Future[None] = asyncio.get_event_loop().create_future()
        self.task.set_result(None)


class FakeBlocks:
    def __init__(self, result: RunResult) -> None:
        self.result = result
        self.started: list[dict[str, Any]] = []

    def programs(self) -> dict[str, dict[str, Any]]:
        return {"wiki_check": {"name": "wiki_check", "inputs": {"page": "text", "task": "text",
                                                                "form": "text"}}}  # fmt: skip

    def start(self, user: Any, program: dict[str, Any], inputs: dict[str, Any]) -> FakeRun:
        self.started.append(inputs)
        return FakeRun(self.result)


async def _child_with_read(client: TestClient, excerpt: str) -> str:
    """An agent task of a row (an agent block's run) that kept one read, E1."""
    tid = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=tid, user_id=USER, prompt="claim", title="claim", status="done"))
        await db.flush()
        db.add(AgentEvidence(task_id=tid, user_id=USER, ref="E1", tag="live", source={},
                             excerpt=excerpt, bytes=len(excerpt)))  # fmt: skip
        await db.commit()
    return str(tid)


async def _settle(runs: Any) -> None:
    """Wait until the program watchers are done. It gave up silently after 0.5 s before, and on
    a busy CI runner the test then read a task the watcher had not settled yet (#586)."""
    for _ in range(1000):
        if not runs._watchers:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the program watchers did not end within 10 s")


@pytest.mark.asyncio
async def test_a_program_that_ends_before_a_slow_start_marked_its_node_is_still_judged(
    client: TestClient, monkeypatch: Any
) -> None:
    """The program ends at once; marking the node in progress takes longer than the watcher's
    old 5 s limit. The end used to be ignored and the node stayed in progress (#759)."""
    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    runs.reviser = None
    child = await _child_with_read(client, "config.py:106 review_tick_seconds = 0.0")
    result = RunResult(
        status="ok",
        vars={"rows": ['{"Aussage": "Review 900 s", "Befund": "unzutreffend", "Beleg": "E1"}']},
        collected_tasks={"rows": [[child]]},
    )
    runs.blocks = FakeBlocks(result)

    async def page(user_id: uuid.UUID, path: str) -> str:
        return f"the text of {path}"

    runs._page_text = page
    set_run = runs._store.set_run

    async def slow_set_run(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("status") == "in_progress":
            await asyncio.sleep(5.5)  # longer than the old limit of the watcher (50 x 0.1 s)
        return await set_run(*args, **kwargs)

    monkeypatch.setattr(runs._store, "set_run", slow_set_run)
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Hub Aufbau", body=BODY, fields={"run": RUN}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=1)
    await _settle(runs)
    async with client.app.state.sessionmaker() as db:
        done = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
        task = await db.get(AgentTask, done.task_id)
    assert task.status == "done" and done.status == "in_review"
    assert not runs._starting  # nothing is left waiting


@pytest.mark.asyncio
async def test_a_start_that_fails_to_mark_its_node_still_releases_the_program_watcher(
    client: TestClient, monkeypatch: Any
) -> None:
    """Marking the node in progress fails: the watcher must not wait for it for good, and the
    node is not left in progress (#759 review)."""
    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    runs.reviser = None
    child = await _child_with_read(client, "config.py:106 review_tick_seconds = 0.0")
    result = RunResult(
        status="ok",
        vars={"rows": ['{"Aussage": "Review 900 s", "Befund": "unzutreffend", "Beleg": "E1"}']},
        collected_tasks={"rows": [[child]]},
    )
    runs.blocks = FakeBlocks(result)

    async def page(user_id: uuid.UUID, path: str) -> str:
        return f"the text of {path}"

    runs._page_text = page
    set_run = runs._store.set_run

    async def broken_set_run(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("status") == "in_progress":
            raise RuntimeError("the database is gone")
        return await set_run(*args, **kwargs)

    monkeypatch.setattr(runs._store, "set_run", broken_set_run)
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Hub Aufbau", body=BODY, fields={"run": RUN}
    )
    with pytest.raises(RuntimeError):
        await runs.start_node(USER, node.id)
    await _settle(runs)
    assert not runs._starting  # nothing is left waiting
    async with client.app.state.sessionmaker() as db:
        left = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
    assert left.status != "in_progress"


@pytest.mark.asyncio
async def test_a_program_task_runs_the_program_and_its_rows_are_judged_like_any_result(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs
    look = FakeLook()
    runs.second_look = look
    runs.reviser = None  # the plain path: the project's own second look judges the rows
    child = await _child_with_read(client, "config.py:106 review_tick_seconds = 0.0")
    result = RunResult(
        status="ok",
        vars={"rows": ['{"Aussage": "Review 900 s", "Befund": "unzutreffend", "Beleg": "E1"}',
                       '{"Aussage": "Head 0038", "Befund": "veraltet", "Beleg": "F1"}']},
        sources=[{"ref": "F1", "text": "na01_node_aliases.py", "node": "dev", "call": {}}],
        collected_tasks={"rows": [[child], []]},
    )  # fmt: skip
    runs.blocks = FakeBlocks(result)

    async def page(user_id: uuid.UUID, path: str) -> str:
        return f"the text of {path}"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Hub Aufbau", body=BODY, fields={"run": RUN}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=1)
    await _settle(runs)

    inputs = runs.blocks.started[0]
    assert inputs["page"] == "the text of Hub Aufbau~abc.md"
    assert inputs["form"] == "Aussage | Befund | Beleg"
    assert node.run["program"] == "wiki_check"
    async with client.app.state.sessionmaker() as db:
        done = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
        task = await db.get(AgentTask, done.task_id)
        kept = await AgentStore(db, USER).evidence(task.id)
    assert task.kind == "program" and task.status == "done"
    # the tool read is E1, the row's own read E2: each Beleg points at its own source
    assert [r["Beleg"] for r in task.diagnosis["table"]] == ["E2", "E1"]
    assert [k.excerpt for k in kept] == [
        "na01_node_aliases.py",
        "config.py:106 review_tick_seconds = 0.0",
    ]
    assert look.calls == 1 and done.status == "in_review"


@pytest.mark.asyncio
async def test_a_program_cut_off_by_a_restart_goes_back_into_the_queue(client: TestClient) -> None:
    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    never = SimpleNamespace(result=RunResult(), task=asyncio.get_event_loop().create_future())
    blocks = FakeBlocks(RunResult())
    blocks.start = lambda user, program, inputs: never  # type: ignore[method-assign]
    runs.blocks = blocks

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Seite", body=BODY, fields={"run": RUN}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=3)
    # a new process: it knows nothing of the run that was going
    runs._programs.clear()
    for w in list(runs._watchers):
        w.cancel()
    await runs.kick_all()
    async with client.app.state.sessionmaker() as db:
        first = await db.scalars(
            select(AgentTask).where(AgentTask.kind == "program", AgentTask.user_id == USER)
        )
        ended = [t for t in first.all() if t.stop_reason == "hub_restart"]
    assert ended and ended[0].status == "failed"
    async with client.app.state.sessionmaker() as db:
        again = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
    # back in the queue, and started again on the same kick (the batch had runs left)
    assert again.status == "in_progress" and again.task_id != ended[0].id
    never.task.cancel()


@pytest.mark.asyncio
async def test_a_single_program_run_cut_by_a_restart_is_settled_at_the_next_start(
    client: TestClient,
) -> None:
    """X1: a run outside a batch had no dispatch to see its end; the start settles it, marked
    "cut by a restart", and nothing starts it again by itself."""
    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    never = SimpleNamespace(result=RunResult(), task=asyncio.get_event_loop().create_future())
    blocks = FakeBlocks(RunResult())
    starts: list[int] = []
    blocks.start = lambda user, program, inputs: starts.append(1) or never  # type: ignore[method-assign]
    runs.blocks = blocks

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    from topcoat_hub.models import ProjectEvent

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Seite", body=BODY, fields={"run": RUN}
    )
    task = await runs.start_node(USER, node.id)
    runs._programs.clear()  # a new process
    for w in list(runs._watchers):
        w.cancel()
    assert await runs.settle_cut_runs() >= 1
    async with client.app.state.sessionmaker() as db:
        ended = await db.get(AgentTask, task.id)
        after = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
        moved = await db.scalar(
            select(ProjectEvent)
            .where(ProjectEvent.node_id == node.id, ProjectEvent.kind == "node.status_changed")
            .order_by(ProjectEvent.seq.desc())
            .limit(1)
        )
    assert ended.status == "failed" and ended.stop_reason == "hub_restart"
    assert ended.error == "cut by a restart"
    assert after.status == "todo" and moved is not None
    assert moved.payload["reason"].startswith("cut by a restart")
    assert len(starts) == 1  # not started again
    never.task.cancel()


@pytest.mark.asyncio
async def test_a_program_the_hub_does_not_have_stops_the_batch_with_the_reason(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs
    runs.blocks = FakeBlocks(RunResult())
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    run = {**RUN, "program": "no_such_program"}
    node = await store.create_node(
        USER, project.id, kind="task", title="Seite", body=BODY, fields={"run": run}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=1)
    batch = (await runs.batches(USER, project.id))[0]
    assert batch.status == "stopped" and "no_such_program" in (batch.stop_reason or "")


# --- the author revises what the second look does not confirm (W3b) -------------------------------


def test_a_task_names_a_model_per_role() -> None:
    models = {
        "judge": "Qwen3.5-4B-Q4_K_M@node-amd",
        "author": "gemma-4-26B",
        "reviewer": "x@node-nvidia",
    }
    assert _run({**RUN, "models": models}).models == models
    assert _run(RUN).models == {}
    with pytest.raises(RunError, match=r"run\.models"):
        check({"models": {"judge": "a b"}})


def test_a_revision_keeps_whole_rows_and_its_reasons_and_may_not_invent_a_source() -> None:
    answer = (
        '{"rows": [{"Aussage": "a", "Befund": "veraltet", "Beleg": "E2"}, {"Aussage": "b"}],'
        ' "removed": [{"Aussage": "c", "Grund": "kein Beleg"}]}'
    )
    rows, removed = parse_revision(answer, ["Aussage", "Befund", "Beleg"])
    assert rows == [{"Aussage": "a", "Befund": "veraltet", "Beleg": "E2"}]  # b lacks columns
    assert removed == [{"Aussage": "c", "Grund": "kein Beleg"}]
    assert parse_revision("no object", ["Aussage"]) is None
    table = [{"Aussage": "a", "Beleg": "E2"}, {"Aussage": "b", "Beleg": "E9 and F3"}]
    assert unknown_refs(table, {"E1", "E2"}) == [2]


class ScriptedLook:
    """A reviewer that objects to rows whose Befund is still 'aktuell' for statement 'b'."""

    def __init__(self) -> None:
        self.tables: list[list[dict[str, Any]]] = []

    async def check(self, question, table, excerpts, author, reviewer=None):  # type: ignore[no-untyped-def]
        self.tables.append([dict(r) for r in table])
        bad = {n: "E1 says otherwise" for n, r in enumerate(table, 1)
               if r["Aussage"] in ("b", "stubborn") and r["Befund"] == "aktuell"}  # fmt: skip
        if bad:
            return SecondLookResult(False, "objected", "rev@node", bad)
        return SecondLookResult(True, "ok", "rev@node")


class ScriptedAuthor:
    def __init__(self, fixes: bool) -> None:
        self.fixes = fixes
        self.calls = 0

    async def author(self, model: Any) -> str:
        return model or "author-model"

    async def revise(self, model, task, table, objections, excerpts):  # type: ignore[no-untyped-def]
        self.calls += 1
        rows = [dict(r) for r in table]
        for n in objections:
            if self.fixes and rows[n - 1]["Aussage"] == "b":
                rows[n - 1]["Befund"] = "veraltet"
        return rows, []


@pytest.mark.asyncio
async def test_the_author_fixes_an_objection_and_the_fixed_table_is_confirmed(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs
    runs.second_look, runs.reviser = ScriptedLook(), ScriptedAuthor(fixes=True)
    table = [{"Aussage": "a", "Befund": "aktuell", "Beleg": "E1"},
             {"Aussage": "b", "Befund": "aktuell", "Beleg": "E1"}]  # fmt: skip
    kept, removed, looked = await runs._review("page", table, {"E1": "x"}, {"author": "big"})
    assert [r["Befund"] for r in kept] == ["aktuell", "veraltet"] and removed == []
    assert looked["ok"] and looked["rounds"] == 1 and looked["author"] == "big"
    assert len(runs.second_look.tables) == 2  # looked at again after the revision


@pytest.mark.asyncio
async def test_what_stays_unconfirmed_is_removed_with_the_reviewers_reason(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs
    runs.second_look, runs.reviser = ScriptedLook(), ScriptedAuthor(fixes=False)
    table = [{"Aussage": "a", "Befund": "aktuell", "Beleg": "E1"},
             {"Aussage": "stubborn", "Befund": "aktuell", "Beleg": "E1"}]  # fmt: skip
    kept, removed, looked = await runs._review("page", table, {"E1": "x"}, {})
    assert [r["Aussage"] for r in kept] == ["a"]
    assert removed == [{"Aussage": "stubborn", "Grund": f"{UNCONFIRMED}: E1 says otherwise"}]
    # the author changed nothing: the progress guard ended it after one round
    assert looked["ok"] and looked["rounds"] == 1 and runs.reviser.calls == 1


# --- a part of the code documented (doc_section) --------------------------------------------------


def test_a_task_names_the_part_of_the_repository_it_documents() -> None:
    assert _run({"area": "hub/src/topcoat_hub/blocks/"}).area == "hub/src/topcoat_hub/blocks"
    assert _run({}).area is None
    with pytest.raises(RunError, match=r"run\.area"):
        check({"area": "../etc"})


def test_rows_written_in_one_go_are_backed_by_the_runs_agent_and_share_its_numbers() -> None:
    _texts, tasks = gathered_rows({"rows": ['{"a": 1}', '{"a": 2}']}, {}, ["t1"])
    assert tasks == [["t1"], ["t1"]]
    reads = [{"task": "t1", "ref": "E1", "excerpt": "engine.py 1-40"},
             {"task": "t1", "ref": "E2", "excerpt": "program.py 1-30"}]  # fmt: skip
    rows = [{"Text": "x", "Beleg": "E1"}, {"Text": "y", "Beleg": "E1, E2"}]
    table, sources = number_sources(rows, [], [reads, reads])
    assert [s.ref for s in sources] == ["E1", "E2"]  # one number per read, however many rows
    assert [r["Beleg"] for r in table] == ["E1", "E1, E2"]


def test_the_confirmed_paragraphs_become_a_page_with_sources_and_what_was_removed() -> None:
    table = [
        {"Abschnitt": "Ablauf", "Text": "Die Engine geht den Stapel durch.", "Beleg": "E2"},
        {"Abschnitt": "Zweck", "Text": "Programme sind Daten.", "Beleg": "E1"},
    ]
    sources = [
        Source("E1", "live", "x", {"capability": "repo.read", "input": {"path": "builtin.py"}}),
        Source(
            "E2",
            "live",
            "y",
            {
                "capability": "repo.read",
                "input": {"path": "engine.py", "start_line": 1, "end_line": 40},
            },
        ),
    ]
    gone = [{"Aussage": "", "Text": "z", "Grund": "nicht bestätigt: x"}]
    page = render_document("Block-Programme", table, sources, gone, "abc", "2026-11-11")
    assert page.index("## Zweck") < page.index(
        "## Ablauf"
    )  # the order of the sections, not of the rows
    assert "Programme sind Daten. [E1]" in page
    assert "- **E2** repo.read engine.py, Zeilen 1-40" in page
    assert "## Nicht belegt, entfernt" in page and "nicht bestätigt: x" in page


def test_a_round_that_wrote_a_list_of_paragraphs_gives_each_its_own_row() -> None:
    texts = [
        '[{"Text": "a", "Beleg": "E1"}, {"Text": "b", "Beleg": "E2"}]',
        "",
        '{"Text": "c"}',
        "[]",
    ]
    rows, tasks = expand_rows(texts, [["t1"], ["t2"], ["t3"], ["t4"]])
    assert [r and r["Text"] for r in rows] == ["a", "b", None, "c"]
    assert tasks == [["t1"], ["t1"], ["t2"], ["t3"]]  # each paragraph keeps its file's reading
    # the same E1 in two files' paragraphs points at two different reads
    reads = {"t1": [{"task": "t1", "ref": "E1", "excerpt": "engine"}],
             "t2": [{"task": "t2", "ref": "E1", "excerpt": "program"}]}  # fmt: skip
    table, sources = number_sources(
        [{"Text": "x", "Beleg": "E1"}, {"Text": "y", "Beleg": "E1"}], [], [reads["t1"], reads["t2"]]
    )
    assert [r["Beleg"] for r in table] == ["E1", "E2"]
    assert [s.excerpt for s in sources] == ["engine", "program"]


def test_a_task_names_its_files_relative_to_its_part_and_cannot_leave_the_repository() -> None:
    run = {
        "area": "hub/src/topcoat_hub",
        "files": ["main.py", "`config.py`", "bench/", "../../docs/DEVELOPMENT.md"],
    }
    assert _run(run).paths() == [
        "hub/src/topcoat_hub/main.py",
        "hub/src/topcoat_hub/config.py",
        "hub/src/topcoat_hub/bench/",
        "hub/docs/DEVELOPMENT.md",
    ]
    assert _run({"area": "deploy", "files": ["../../etc/passwd"]}).paths() == []
    assert _run({"area": "x"}).paths() == []


@pytest.mark.asyncio
async def test_a_program_without_a_free_place_waits_and_the_batch_goes_on(
    client: TestClient,
) -> None:
    from topcoat_hub.blocks.service import BlockError

    runs = client.app.state.project_runs
    blocks = FakeBlocks(RunResult())

    def full(user: Any, program: Any, inputs: Any) -> Any:
        raise BlockError(429, "too_many_runs", "too many runs are going; wait or stop one")

    blocks.start = full  # type: ignore[method-assign]
    runs.blocks = blocks

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Seite", body=BODY, fields={"run": RUN}
    )
    batch = await runs.create_batch(USER, project.id, [node.id], max_runs=2)
    assert batch.status == "active" and batch.runs == 0  # waiting, not stopped
    blocks.has_room = lambda user_id: False  # type: ignore[attr-defined]
    await runs.dispatch(USER, batch.id)
    async with client.app.state.sessionmaker() as db:
        rows = (await db.scalars(select(AgentTask).where(AgentTask.title == "Seite"))).all()
    assert len(rows) == 1  # asked first: a busy start leaves no further task behind
    async with client.app.state.sessionmaker() as db:
        waiting = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
    assert waiting.status == "todo"


@pytest.mark.asyncio
async def test_a_program_the_hub_stops_on_shutdown_is_not_judged_as_failed(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    runs.blocks = FakeBlocks(RunResult(status="stopped"))  # what a shutdown leaves on the result

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Seite", body=BODY, fields={"run": RUN}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=2)
    await _settle(runs)
    async with client.app.state.sessionmaker() as db:
        now = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
        task = await db.get(AgentTask, now.task_id)
    assert now.status == "in_progress" and task.status == "running"  # left for the requeue


@pytest.mark.asyncio
async def test_a_program_the_person_stops_ends_its_task_and_frees_its_node(
    client: TestClient,
) -> None:
    """Stop on the Overview (#946): the end was taken for a shutdown, so the task stayed "running"
    and its node in progress until the next restart, which started the program again."""
    runs = client.app.state.project_runs
    fake = FakeBlocks(RunResult(status="stopped"))
    start = fake.start

    def started(*args: Any) -> FakeRun:
        run = start(*args)
        run.stopped = True  # type: ignore[attr-defined]  # what BlockService.stop leaves on it
        return run

    fake.start = started  # type: ignore[method-assign]
    runs.blocks = fake

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Seite", body=BODY, fields={"run": RUN}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=2)
    await _settle(runs)
    async with client.app.state.sessionmaker() as db:
        now = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
        task = await db.get(AgentTask, now.task_id)
    assert (task.status, task.stop_reason) == ("canceled", "canceled")
    assert now.status == "blocked" and task.id not in runs.program_runs()


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["the program", "the hub's work after it"])
async def test_a_program_whose_task_the_person_cancels_stops_working(
    client: TestClient, where: str
) -> None:
    """Live 2027-01-01, issue 2.88: the cancel route marked the task, the investigation asked the
    model on for nine more minutes and then overwrote "canceled" with "done"."""
    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    working = asyncio.Event()
    stopped: list[bool] = []

    async def works() -> None:
        working.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            stopped.append(True)
            raise

    result = RunResult(status="ok")
    fake = FakeBlocks(result)
    start = fake.start

    def started(*args: Any) -> FakeRun:
        run = start(*args)

        async def drive() -> None:
            # like BlockService: a cancelled run ends quietly, its result says "stopped"
            try:
                await works()
            except asyncio.CancelledError:
                result.status = "stopped"

        if where == "the program":
            run.task = asyncio.ensure_future(drive())
        return run

    async def finish(*args: Any) -> None:
        await works()

    fake.start = started  # type: ignore[method-assign]
    runs.blocks = fake
    if where != "the program":
        runs._finish_program = finish

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Seite", body=BODY, fields={"run": RUN}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=2)
    await asyncio.wait_for(working.wait(), 5)
    async with client.app.state.sessionmaker() as db:
        task_id = (await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))).task_id
    await client.app.state.agents.cancel(USER, task_id)
    await _settle(runs)
    async with client.app.state.sessionmaker() as db:
        now = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
        task = await db.get(AgentTask, task_id)
    assert stopped == [True]
    assert task.status == "canceled" and now.status != "in_progress"
    assert task_id not in runs.program_runs()


def test_the_second_look_reads_a_long_page_in_portions_that_fit() -> None:
    from topcoat_hub.project_runs import LOOK_ROWS, look_portions

    excerpts = {f"E{i}": "x" * 9000 for i in range(1, 30)}
    table = [{"Text": f"p{n}", "Beleg": f"E{n % 3 + 1}"} for n in range(30)]  # three sources
    parts = look_portions(table, excerpts)
    assert [s for s, _ in parts] == [0, 12, 24] and all(len(r) <= LOOK_ROWS for _, r in parts)
    # each paragraph citing a new big source: the characters cut the portions sooner
    wide = [{"Text": f"p{n}", "Beleg": f"E{n + 1}"} for n in range(12)]
    assert [len(r) for _, r in look_portions(wide, excerpts)] == [5, 5, 2]
    assert look_portions([], excerpts) == [(0, [])]


def test_doc_rows_get_bare_section_names_and_lose_sentences_about_the_reading() -> None:
    from topcoat_hub.project_programs import META_REASON, section_name, tidy_doc_rows

    assert section_name("Abschnitt: Zweck") == "purpose" and section_name("## ablauf") == "flow"
    assert section_name("Purpose") == "purpose" and section_name("interplay") == "interplay"
    assert section_name("Sonstiges") == "Sonstiges"
    table = [
        {"Abschnitt": "Abschnitt: Grenzen", "Beleg": "E1",
         "Text": "`MAX_ROUNDS` ist 6. Die exakten Werte sind nicht ersichtlich."},
        {"Abschnitt": "Grenzen", "Beleg": "E2",
         "Text": "Die vollständige Implementierung ist aufgrund der Notizen nicht einsehbar."},
        {"Abschnitt": "Ablauf", "Beleg": "E3", "Text": "Ist der Knoten nicht bekannt, wartet er."},
    ]  # fmt: skip
    kept, removed = tidy_doc_rows(table)
    assert [(r["Abschnitt"], r["Text"]) for r in kept] == [
        ("limits", "`MAX_ROUNDS` ist 6."),
        ("flow", "Ist der Knoten nicht bekannt, wartet er."),  # about the code: it stays
    ]
    assert len(removed) == 2 and all(r["Grund"] == META_REASON for r in removed)


def test_an_edit_names_the_paragraphs_it_joins_and_takes_their_sources() -> None:
    from topcoat_hub.project_revise import parse_edit

    rows = [{"Abschnitt": "Zweck", "Text": "a" * 100, "Beleg": "E1"},
            {"Abschnitt": "Zweck", "Text": "b" * 100, "Beleg": "E2, E3"},
            {"Abschnitt": "Zweck", "Text": "d" * 100, "Beleg": "E4"}]  # fmt: skip
    answer = (
        '{"paragraphs": [{"Text": "' + "c" * 150 + '", "Aus": [1, 2, 9]},'
        ' {"Text": "again", "Aus": [2]}, {"Text": "e", "Aus": [3]}]}'
    )
    out = parse_edit(answer, rows, "Zweck")
    # the Beleg is the one of the paragraphs joined; a paragraph is joined once; a paragraph much
    # shorter than what it joins is left out, so paragraph 3 stays as it was
    assert out == [({"Abschnitt": "Zweck", "Text": "c" * 150, "Beleg": "E1, E2, E3"}, [0, 1])]
    assert parse_edit("no json", rows, "Zweck") is None


class EditingAuthor(ScriptedAuthor):
    """Joins the paragraphs of a section in pairs: "Zusammen: a b", then "Zusammen: c"."""

    def __init__(self) -> None:
        super().__init__(fixes=False)
        self.edited: list[str] = []

    async def edit(self, model, title, section, rows):  # type: ignore[no-untyped-def]
        self.edited.append(section)
        out = []
        for i in range(0, len(rows), 2):
            idx = list(range(i, min(i + 2, len(rows))))
            joined = " ".join(rows[j]["Text"] for j in idx)
            refs = ", ".join(rows[j]["Beleg"] for j in idx)
            out.append(({"Abschnitt": section, "Text": f"Zusammen: {joined}", "Beleg": refs}, idx))
        return out


@pytest.mark.asyncio
async def test_a_doc_task_passes_its_files_and_the_page_is_tidied_edited_and_filed(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs
    runs.second_look, runs.reviser = FakeLook(), EditingAuthor()
    para = [{"Abschnitt": "Abschnitt: Zweck", "Text": "Die Engine führt Programme aus.",
             "Beleg": "F1"},
            {"Abschnitt": "Zweck", "Text": "Programme sind Daten. Mehr ist nicht ersichtlich.",
             "Beleg": "F1"},
            {"Abschnitt": "Ablauf", "Text": "Ein Block nach dem anderen.",
             "Beleg": "F1"}]  # fmt: skip
    result = RunResult(
        status="ok",
        vars={"rows": [json.dumps(para, ensure_ascii=False)]},
        sources=[{"ref": "F1", "text": "engine.py", "node": "dev", "call": {}}],
        collected_tasks={"rows": [[]]},
    )
    blocks = FakeBlocks(result)
    blocks.programs = lambda: {  # type: ignore[method-assign]
        "doc_section": {"name": "doc_section",
                        "inputs": {"area": "text", "files": "texts", "form": "text"}}
    }  # fmt: skip
    # the run takes a moment, as a real one does: the task is the node's before it ends
    blocks.start = lambda user, program, inputs: (  # type: ignore[method-assign]
        blocks.started.append(inputs)
        or SimpleNamespace(result=result, task=asyncio.ensure_future(asyncio.sleep(0.2)))
    )
    runs.blocks = blocks
    run = {
        "application": "dev",
        "program": "doc_section",
        "area": "hub/src/topcoat_hub/blocks",
        "files": ["engine.py", "program.py"],
        "result": ["Abschnitt", "Text", "Beleg"],
    }
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Doku {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Blöcke", body="", fields={"run": run}
    )
    await runs.create_batch(USER, project.id, [node.id], max_runs=1)
    await _settle(runs)

    assert blocks.started[0]["files"] == [
        "hub/src/topcoat_hub/blocks/engine.py",
        "hub/src/topcoat_hub/blocks/program.py",
    ]
    assert runs.reviser.edited == ["purpose"]  # a section of one paragraph is left as it is
    async with client.app.state.sessionmaker() as db:
        doc = await db.scalar(select(ProjectNode).where(ProjectNode.parent_id == node.id))
    assert doc is not None and "## Zweck" in doc.body and "Abschnitt:" not in doc.body
    assert "Zusammen: Die Engine führt Programme aus. Programme sind Daten. [E1]" in doc.body
    assert "Mehr ist nicht ersichtlich." in doc.body.split("## Nicht belegt, entfernt")[1]


class RefusesOne:
    """A reviewer that refuses the edited paragraph that holds "c"."""

    async def check(self, question, table, excerpts, author, reviewer=None):  # type: ignore[no-untyped-def]
        bad = {n: "joined too much" for n, r in enumerate(table, 1)
               if str(r.get("Text", "")).startswith("Zusammen") and "c" in r["Text"]}  # fmt: skip
        if bad:
            return SecondLookResult(False, "objected", "rev@node", bad)
        return SecondLookResult(True, "ok", "rev@node")


@pytest.mark.asyncio
async def test_each_edited_paragraph_stands_only_when_confirmed_else_its_paragraphs_stay(
    client: TestClient,
) -> None:
    runs = client.app.state.project_runs
    runs.second_look, runs.reviser = RefusesOne(), EditingAuthor()
    table = [{"Abschnitt": "Zweck", "Text": "a", "Beleg": "E1"},
             {"Abschnitt": "Zweck", "Text": "b", "Beleg": "E2"},
             {"Abschnitt": "Zweck", "Text": "c", "Beleg": "E3"},
             {"Abschnitt": "Ablauf", "Text": "d", "Beleg": "E1"}]  # fmt: skip
    out, edited = await runs._edit("Seite", table, {"E1": "x", "E2": "y", "E3": "z"}, {})
    assert [r["Text"] for r in out] == ["Zusammen: a b", "c", "d"]
    assert out[0]["Beleg"] == "E1, E2" and edited == ["purpose"]


class PortionAuthor(ScriptedAuthor):
    def __init__(self) -> None:
        super().__init__(fixes=False)
        self.seen: list[tuple[int, dict[int, str]]] = []

    async def revise(self, model, task, table, objections, excerpts):  # type: ignore[no-untyped-def]
        self.seen.append((len(table), dict(objections)))
        return [dict(r, Text="fixed") if n in objections else dict(r)
                for n, r in enumerate(table, 1)], []  # fmt: skip


@pytest.mark.asyncio
async def test_the_revision_works_in_the_portions_of_the_second_look(client: TestClient) -> None:
    runs = client.app.state.project_runs
    runs.reviser = PortionAuthor()
    excerpts = {f"E{i}": "x" * 9000 for i in range(1, 4)}
    table = [{"Text": f"p{n}", "Beleg": f"E{n % 3 + 1}"} for n in range(30)]  # 12 + 12 + 6
    found = await runs._revise("m", "q", table, {2: "no", 26: "no"}, excerpts)
    assert found is not None
    new_table, _gone = found
    # only the first and the last portion were revised, each with its own row numbers
    assert runs.reviser.seen == [(12, {2: "no"}), (6, {2: "no"})]
    assert [n for n, r in enumerate(new_table, 1) if r["Text"] == "fixed"] == [2, 26]
    assert len(new_table) == 30


def test_a_removed_row_handed_back_as_listed_reads_as_its_statement() -> None:
    from topcoat_hub.project_programs import statement

    dumped = "1. Abschnitt: Ablauf; Text: `dispatch` verteilt Aufgaben. Beleg: ['E57']"
    assert statement(dumped) == "`dispatch` verteilt Aufgaben."
    assert statement("Die Datei nutzt ein `Gateway`.") == "Die Datei nutzt ein `Gateway`."


def test_the_editors_note_of_what_it_joined_is_not_left_in_the_text() -> None:
    from topcoat_hub.project_revise import parse_edit

    rows = [{"Abschnitt": "Zweck", "Text": "a" * 40, "Beleg": "E1"}]
    answer = '{"paragraphs": [{"Text": "' + "c" * 40 + ' (Aus: [1])", "Aus": [1]}]}'
    out = parse_edit(answer, rows, "Zweck")
    assert out is not None and out[0][0]["Text"] == "c" * 40


def test_a_sentence_naming_what_the_cited_code_lacks_leaves_the_page() -> None:
    from topcoat_hub.project_programs import NAME_REASON, check_names

    code = "async def _start_program(self, user, node):\n    run = self.blocks.start(user)\n"
    table = [
        {"Abschnitt": "Ablauf", "Beleg": "E1", "Text": "`_start_program` startet den Lauf. "
         "Danach ruft `_start_project_run` den `self.blocks.start` auf."},
        {"Abschnitt": "Zweck", "Beleg": "E1", "Text": "Die Datei `hub/x/project_runs.py` startet."},
        {"Abschnitt": "Zweck", "Beleg": "E9", "Text": "`whatever` without a kept read."},
    ]  # fmt: skip
    kept, removed = check_names(table, {"E1": code})
    assert [r["Text"] for r in kept] == [
        "`_start_program` startet den Lauf.",
        "Die Datei `hub/x/project_runs.py` startet.",  # a path is not checked
        "`whatever` without a kept read.",  # nothing to compare: the second look judges it
    ]
    assert removed == [
        {"Aussage": "Danach ruft `_start_project_run` den `self.blocks.start` auf.",
         "Grund": f"{NAME_REASON}: _start_project_run"}
    ]  # fmt: skip


def test_the_editors_numbers_of_the_paragraphs_it_joined_leave_the_text() -> None:
    from topcoat_hub.project_revise import parse_edit

    rows = [{"Abschnitt": "Zweck", "Text": "a" * 40, "Beleg": "E1"}]
    answer = '{"paragraphs": [{"Text": "' + "c" * 40 + ' (3). Dann (10, 11) d.", "Aus": [1]}]}'
    out = parse_edit(answer, rows, "Zweck")
    assert out is not None and out[0][0]["Text"] == "c" * 40 + ". Dann d."


class FakeReportBlocks(FakeBlocks):
    def programs(self) -> dict[str, dict[str, Any]]:
        return {"research_report": {"name": "research_report", "inputs": {"question": "text"}}}


@pytest.mark.asyncio
async def test_a_research_task_is_a_research_report_and_the_report_is_its_result(
    client: TestClient,
) -> None:
    """Live 2026-11-15: task 1.6 ("a report on the Windows XP design") ran as a three-row checklist
    table ("Referenzbericht erstellt") with no design in it, and was blocked. A Recherche task
    delivers what Recherche delivers: a checked and revised report."""
    runs = client.app.state.project_runs
    report = "Windows XP nutzt das Luna-Design.\n\n## Taskleiste\nBlau mit Verlauf (#245EDC)."
    result = RunResult(
        status="ok", vars={"draft": report, "verdict": {"ok": True}}, filed=["rep-1"]
    )
    runs.blocks = FakeReportBlocks(result)
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"XP {uuid.uuid4().hex[:8]}")
    body = "- [ ] Farben der Taskleiste\n- [ ] Startmenü"
    node = await store.create_node(
        USER, project.id, kind="task", title="XP-Design", body=body,
        fields={"run": {"application": "research", "result": ["Ergebnis", "Beleg"]}},
    )  # fmt: skip
    await runs.create_batch(USER, project.id, [node.id], max_runs=1)
    await _settle(runs)

    question = runs.blocks.started[0]["question"]
    assert question.startswith("XP-Design") and "- Farben der Taskleiste" in question
    async with client.app.state.sessionmaker() as db:
        done = await db.scalar(select(ProjectNode).where(ProjectNode.id == node.id))
        filed = list(
            await db.scalars(
                select(ProjectNode).where(
                    ProjectNode.parent_id == node.id, ProjectNode.kind == "report"
                )
            )
        )
    assert done.status == "in_review"
    assert len(filed) == 1 and "#245EDC" in filed[0].body and "geprüft" not in filed[0].title


class FakeThemeBlocks(FakeBlocks):
    def programs(self) -> dict[str, dict[str, Any]]:
        inputs = {"question": "text", "continued": "bool"}
        return {"theme_design": {"name": "theme_design", "inputs": inputs}}


THEME = {
    "key": "xp-luna",
    "name": "XP Luna",
    "base": "schreibtisch",
    "layout": "cascade",  # the shape small models write: read as {"kind": "cascade"}
    "bar": {"position": "bottom", "items": ["start", "programs", "clock"]},
    "chrome": {"buttons": ["minimise", "maximise", "close"], "titlebar": "top"},
    "motion": {"style": "fade", "ms": 150},
    "css": "--accent: #245EDC;\n.dt-taskbar { background: linear-gradient(#245EDC, #1941A5); }",
}


def test_a_theme_task_is_a_theme_program_and_its_result_is_checked_by_the_hub() -> None:
    import json as _json

    from topcoat_hub.project_programs import default_program
    from topcoat_hub.project_results import theme_result

    assert default_program("dev", "Entwicklung: Windows XP Theme", "") == "theme_design"
    assert default_program("dev", "Fehler beheben", "") is None
    assert default_program("research", "XP-Design", "") == "research_report"
    text, problems = theme_result("Hier ist das Theme:\n" + _json.dumps(THEME))
    assert problems == [] and text.startswith("```json") and '"kind": "cascade"' in text
    _, problems = theme_result(_json.dumps({**THEME, "css": "@import url(x.css);"}))
    assert problems and "import" in " ".join(problems).lower()
    assert theme_result("kein JSON")[1] == ["the answer holds no JSON document"]


def test_the_theme_guide_shipped_with_the_protocol_is_the_one_in_docs() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    assert (root / "proto/ui/theme-guide.md").read_text(encoding="utf-8") == (
        root / "docs/THEMES.md"
    ).read_text(encoding="utf-8"), "copy docs/THEMES.md to proto/ui/theme-guide.md"


@pytest.mark.asyncio
async def test_a_theme_is_written_from_the_earlier_results_and_lands_below_its_task(
    client: TestClient,
) -> None:
    import json as _json

    runs = client.app.state.project_runs
    result = RunResult(
        status="ok", vars={"draft": _json.dumps(THEME), "verdict": {"ok": True, "issues": []}}
    )
    runs.blocks = FakeThemeBlocks(result)
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Themes {uuid.uuid4().hex[:8]}")
    topic = await store.create_node(USER, project.id, kind="topic", title="Themes")
    form = "- [ ] erledigen"
    design = await store.create_node(
        USER, project.id, kind="task", title="XP-Design", body=form, parent_id=topic.id,
        fields={"run": {"application": "research", "result": ["Ergebnis", "Beleg"]}},
    )  # fmt: skip
    await store.create_node(
        USER, project.id, kind="report", title="Ergebnis: XP-Design",
        body="Taskleiste blau (#245EDC), Start-Knopf grün.", parent_id=design.id,
        report_kind="document",
    )  # fmt: skip
    await store.update_node(USER, design.id, revision=design.revision, status="in_review")
    build = await store.create_node(
        USER, project.id, kind="task", title="Entwicklung: XP Theme",
        body=form, parent_id=topic.id,
        fields={"run": {"application": "dev", "result": ["Ergebnis", "Beleg"]}},
    )  # fmt: skip
    await runs.create_batch(USER, project.id, [build.id], max_runs=1)
    await _settle(runs)

    question = runs.blocks.started[0]["question"]
    assert "Start-Knopf grün" in question  # the design the theme rests on
    assert "JSON Schema" in question and ".dt-taskbar" in question  # the format and its classes
    async with client.app.state.sessionmaker() as db:
        done = await db.scalar(select(ProjectNode).where(ProjectNode.id == build.id))
        filed = await db.scalar(
            select(ProjectNode).where(
                ProjectNode.parent_id == build.id, ProjectNode.kind == "report"
            )
        )
    assert done.status == "in_review"
    assert filed is not None and "```json" in filed.body and "xp-luna" in filed.body
    assert runs.blocks.started[0]["continued"] is False  # a first version: research first (#43)

    await runs.start_node(USER, build.id)  # the next run continues that version
    await _settle(runs)
    assert runs.blocks.started[1]["continued"] is True  # it keeps its direction: no research
    assert "xp-luna" in runs.blocks.started[1]["question"]  # the version it continues


class FakeBrowserTools:
    """The dev node's browser as the hub's tool service shows it: open, viewport, shot, close."""

    JPEG = b"\xff\xd8\xff\xe0fake-jpeg"

    def __init__(self, open_error: str | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.open_error = open_error
        self.node = str(uuid.uuid4())

    async def usable_tools(self, caller: Any) -> list[dict[str, Any]]:
        names = ("browser.open", "browser.viewport", "browser.shot", "browser.close")
        return [{"node_id": self.node, "node": "dev", "capability": n} for n in names]

    async def invoke(
        self, caller: Any, node_id: uuid.UUID, capability: str, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        import base64 as _b64

        self.calls.append((capability, tool_input))
        if capability == "browser.open" and self.open_error:
            return {"ok": False, "error": {"message": self.open_error}}
        if capability == "browser.shot":
            return {
                "ok": True,
                "output": {"format": "jpeg", "base64": _b64.b64encode(self.JPEG).decode()},
            }
        return {"ok": True, "output": {}}


async def _theme_task(client: TestClient, tools: FakeBrowserTools, monkeypatch: Any) -> ProjectNode:
    import json as _json

    from topcoat_hub import theme_preview

    async def repo(*_: Any) -> str:
        return "demo"

    monkeypatch.setattr(theme_preview, "last_repo", repo)
    runs = client.app.state.project_runs
    # as on the hub: the agents hold the loop's adapter, the ToolService is its .tools
    monkeypatch.setattr(runs._agents, "tools", SimpleNamespace(tools=tools))
    runs.blocks = FakeThemeBlocks(
        RunResult(status="ok", vars={"draft": _json.dumps(THEME), "verdict": {"ok": True}})
    )
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Themes {uuid.uuid4().hex[:8]}")
    task = await store.create_node(
        USER, project.id, kind="task", title="Entwicklung: XP Theme",
        body="- [ ] erledigen",
        fields={"run": {"application": "dev", "result": ["Ergebnis", "Beleg"]}},
    )  # fmt: skip
    await runs.create_batch(USER, project.id, [task.id], max_runs=1)
    await _settle(runs)
    async with client.app.state.sessionmaker() as db:
        filed = await db.scalar(
            select(ProjectNode).where(
                ProjectNode.parent_id == task.id, ProjectNode.kind == "report"
            )
        )
    assert filed is not None
    return filed


@pytest.mark.asyncio
async def test_a_checked_theme_is_drawn_by_the_workshop_browser_and_its_pictures_land_in_the_result(
    client: TestClient, monkeypatch: Any
) -> None:
    from topcoat_hub.models import ReportImage

    tools = FakeBrowserTools()
    filed = await _theme_task(client, tools, monkeypatch)

    names = [c for c, _ in tools.calls]
    assert names == [
        "browser.open",
        "browser.shot",
        "browser.viewport",
        "browser.shot",
        "browser.close",
        "browser.open",  # the overlay of the desktop client is a page of its own (#43)
        "browser.shot",
        "browser.close",
    ]
    assert tools.calls[5][1]["path"] == "/?overlay=1" and tools.calls[5][1]["theme"]
    opened = tools.calls[0][1]
    assert opened["repo"] == "demo" and opened["theme"]["key"] == "xp-luna"
    assert opened["theme"]["layout"] == {"kind": "cascade"}  # the normalised theme is drawn
    assert "## Vorschau" in filed.body and "```json" in filed.body
    ids = re.findall(r"\(/api/reports/images/([0-9a-f-]{36})\)", filed.body)
    assert len(ids) == 3 and "Overlay, 1280 x 800" in filed.body
    async with client.app.state.sessionmaker() as db:
        images = list(
            await db.scalars(
                select(ReportImage).where(ReportImage.id.in_([uuid.UUID(i) for i in ids]))
            )
        )
    assert {i.user_id for i in images} == {USER} and all(i.data == tools.JPEG for i in images)


@pytest.mark.asyncio
async def test_a_theme_without_a_browser_stays_a_theme_without_pictures(
    client: TestClient, monkeypatch: Any
) -> None:
    tools = FakeBrowserTools(
        open_error="a browser session is open (repository demo): close it first"
    )
    filed = await _theme_task(client, tools, monkeypatch)

    assert [c for c, _ in tools.calls] == ["browser.open"]  # nothing to close: it never opened
    assert "Vorschau" not in filed.body and "xp-luna" in filed.body


@pytest.mark.asyncio
async def test_a_program_run_of_a_project_with_a_marked_result_starts_marked(
    client: TestClient,
) -> None:
    """D131, #456: a request handed on from a conversation that read the screen left its result in
    the project; a program run of the project reads its results, so it starts marked."""
    from topcoat_hub import screen_reads

    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    marks: list[bool] = []

    class MarkedBlocks(FakeBlocks):
        def start(self, user: Any, program: Any, inputs: Any, **kw: Any) -> FakeRun:
            marks.append(kw.get("screen_read", False))
            return super().start(user, program, inputs)

    runs.blocks = MarkedBlocks(RunResult())

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    started: list[uuid.UUID] = []
    for marked in (True, False):
        project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
        handed = await store.create_node(USER, project.id, kind="task", title="asked from a chat")
        async with client.app.state.sessionmaker() as db:
            scope = {screen_reads.SCOPE_KEY: True} if marked else None
            request = await AgentStore(db, USER).create_task("p", None, "gui", scope=scope)
            request.status = "done"
            (await db.get(ProjectNode, handed.id)).task_id = request.id
            await db.commit()
        node = await store.create_node(
            USER, project.id, kind="task", title="Hub Aufbau", body=BODY, fields={"run": RUN}
        )
        await runs.create_batch(USER, project.id, [node.id], max_runs=1)
        await _settle(runs)
        async with client.app.state.sessionmaker() as db:
            started.append((await db.get(ProjectNode, node.id)).task_id)
    assert marks == [True, False]
    async with client.app.state.sessionmaker() as db:
        scopes = [(await db.get(AgentTask, t)).scope or {} for t in started]
    assert [s.get(screen_reads.SCOPE_KEY, False) for s in scopes] == [True, False]


@pytest.mark.asyncio
async def test_a_program_that_read_the_screen_leaves_its_task_marked(client: TestClient) -> None:
    """D131, #461: a program run that read the screen (or a marked stored result) during the run
    hands the mark to its task, so the result it leaves in the project carries it."""
    from topcoat_hub import screen_reads

    runs = client.app.state.project_runs
    runs.second_look = FakeLook()

    class ReadingBlocks(FakeBlocks):
        def __init__(self, result: RunResult, read: bool) -> None:
            super().__init__(result)
            self.read = read

        def start(self, user: Any, program: Any, inputs: Any, **kw: Any) -> FakeRun:
            run = super().start(user, program, inputs)
            run.engine = SimpleNamespace(ports=SimpleNamespace(screen_read=self.read))
            return run

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    marks: list[bool] = []
    for read in (True, False):
        runs.blocks = ReadingBlocks(RunResult(), read)
        project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
        node = await store.create_node(
            USER, project.id, kind="task", title="Hub Aufbau", body=BODY, fields={"run": RUN}
        )
        await runs.create_batch(USER, project.id, [node.id], max_runs=1)
        await _settle(runs)
        async with client.app.state.sessionmaker() as db:
            task_id = (await db.get(ProjectNode, node.id)).task_id
            marks.append(await screen_reads.task_marked(db, USER, task_id))
    assert marks == [True, False]


async def _program_node(client: TestClient) -> tuple[Any, Any]:
    """The run service with a program that ends well, and a task that names it."""
    runs = client.app.state.project_runs
    runs.second_look = FakeLook()
    runs.reviser = None
    child = await _child_with_read(client, "x = 0.0")
    runs.blocks = FakeBlocks(
        RunResult(
            status="ok",
            vars={"rows": ['{"Aussage": "a", "Befund": "b", "Beleg": "E1"}']},
            collected_tasks={"rows": [[child]]},
        )
    )

    async def page(user_id: uuid.UUID, path: str) -> str:
        return "text"

    runs._page_text = page
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Wiki {uuid.uuid4().hex[:8]}")
    node = await store.create_node(
        USER, project.id, kind="task", title="Hub Aufbau", body=BODY, fields={"run": RUN}
    )
    return runs, node


@pytest.mark.asyncio
@pytest.mark.parametrize("breaks", ["filing", "judging", "filing, and the database once more"])
async def test_a_result_that_cannot_be_filed_ends_the_run_and_frees_its_node(
    client: TestClient, monkeypatch: Any, breaks: str
) -> None:
    """The error was neither caught nor logged: the step stayed "in progress" and refused every
    new start until a restart."""
    runs, node = await _program_node(client)
    monkeypatch.setattr("topcoat_hub.project_runs.UNFILED_PAUSES", (0.0, 0.0))
    real_end, ends = runs._end_program, []

    async def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("QueuePool limit reached")

    async def flaky_end(*a: Any, **k: Any) -> None:
        ends.append(a)
        if len(ends) == 1:
            raise RuntimeError("QueuePool limit reached")
        await real_end(*a, **k)

    real_verdict = runs._verdict

    async def verdict(user_id: Any, n: Any, task_id: Any, event: str) -> Any:
        if event == "done":
            raise RuntimeError("no verdict")
        return await real_verdict(user_id, n, task_id, event)

    if breaks == "judging":  # the run is stored as done already, its node is not
        monkeypatch.setattr(runs, "_verdict", verdict)
    else:
        monkeypatch.setattr(runs, "_finish_program", boom)
    if breaks.endswith("once more"):
        monkeypatch.setattr(runs, "_end_program", flaky_end)
    task = await runs.start_node(USER, node.id)
    await _settle(runs)
    async with client.app.state.sessionmaker() as db:
        row, run = await db.get(ProjectNode, node.id), await db.get(AgentTask, task.id)
    assert run.status == "failed" and "could not be filed" in run.error
    assert row.status == "blocked" and task.id not in runs._programs
    monkeypatch.undo()
    await runs.start_node(USER, node.id)  # and it can be started again
    await _settle(runs)
    async with client.app.state.sessionmaker() as db:
        assert (await db.get(ProjectNode, node.id)).status == "in_review"


@pytest.mark.asyncio
async def test_a_double_click_starts_a_step_once(client: TestClient) -> None:
    runs, node = await _program_node(client)
    out = await asyncio.gather(
        runs.start_node(USER, node.id), runs.start_node(USER, node.id), return_exceptions=True
    )
    await _settle(runs)
    assert sorted(type(x).__name__ for x in out) == ["AgentTask", "RunError"]
    assert len(runs.blocks.started) == 1
