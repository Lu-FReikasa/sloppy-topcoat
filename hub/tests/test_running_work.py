""" "Running now" shows whatever a machine does, in words, once (D153). What is listed per kind of
the person's own work is in test_overview_running.py."""

import ast
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

import topcoat_hub
from tests.conftest import AUTH, TEST_DB_URL
from tests.test_agent_hooks import ADMIN
from tests.test_order_steps import _ordered
from tests.test_overview_running import compute_node, gateway, look, task
from tests.test_secretary import _conversation
from tests.users import make_user
from topcoat_hub import work_names
from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.chat_runs import AnswerRun
from topcoat_hub.gateway import work
from topcoat_hub.job_log import set_job_context
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask, Conversation, Node
from topcoat_hub.work_signal import WorkSignal

__all__ = ["gateway"]  # the fixture

SOURCE = Path(topcoat_hub.__file__).parent


def _labels(tree: ast.AST) -> set[str]:
    """The labels a module gives its requests: ``call(…, label="x")``, ``work("x")``, and a
    module's ``LABEL = "x"``."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            given = [k.value for k in node.keywords if k.arg == "label" and name != "Stage"]
            if name == "work":
                given += node.args[:1]
            if name in ("call", "forward", "work") or name.endswith("call"):
                out |= {
                    v.value
                    for v in given
                    if isinstance(v, ast.Constant) and isinstance(v.value, str)
                }
        if (
            isinstance(node, ast.Assign)
            and any(getattr(t, "id", "") == "LABEL" for t in node.targets)
            and isinstance(node.value, ast.Constant)
        ):
            out.add(node.value.value)
    return out


def test_every_kind_of_work_in_the_hub_has_a_name() -> None:
    found: set[str] = set()
    for path in SOURCE.rglob("*.py"):
        found |= _labels(ast.parse(path.read_text(encoding="utf-8")))
    assert {
        "chat",
        "memory",
        "place",
        "screen_look",
        "digest_check",
    } <= found  # the search finds them
    assert found - set(work_names.NAMES) == set()
    for name in work_names.NAMES.values():
        assert name.en and name.de and "_" not in name.en + name.de


async def test_every_machine_at_work_has_one_line(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    """The point of the view: no machine works without a line that says at what."""
    kinds = sorted(set(work_names.NAMES) - {"benchmark", "download", "transfer", "foreign"})
    gateway.busy = [
        {"node": f"node-{i}", "model": "m", "kind": kind, "seconds": 5}
        for i, kind in enumerate([*kinds, "brand_new"])
    ]
    found = look(client, "de")["running"]
    assert sorted(n for e in found for n in e["nodes"]) == sorted(b["node"] for b in gateway.busy)
    assert {e["ref_id"]: e["title"] for e in found} == {
        k: work_names.of(k, "de") for k in [*kinds, "brand_new"]
    }
    assert [e["title"] for e in found if "Unbekannt" in e["title"]] == [
        "Unbekannte Arbeit (brand_new)"
    ]
    origin = {e["ref_id"]: e["origin"] for e in found}
    assert origin["memory"] == "hub" and origin["bench"] == "person"
    assert {e["ref_id"]: e["step"]["code"] for e in found}["load"] == "loading"


async def test_requests_of_one_kind_are_one_line_and_a_blink_is_none(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    await compute_node(client)
    gateway.busy = [
        {"node": "node-amd", "model": "a", "kind": "memory", "seconds": 40},
        {"node": "node-nvidia", "model": "b", "kind": "memory", "seconds": 2},
        {"node": "node-nvidia", "model": "e", "kind": "embedding", "seconds": 0},
    ]
    gateway.slots = [{"kind": "care", "model": "a", "seconds": 0}]
    works, waits = look(client)["running"]
    assert works["title"] == "Take care of the memory" and works["detail"] == "a, b"
    assert works["nodes"] == ["node-amd", "node-nvidia"]
    assert datetime.now(UTC) - datetime.fromisoformat(works["since"]) >= timedelta(seconds=39)
    assert waits["title"] == "Take care of the handbook" and waits["step"]["code"] == "queued"
    assert waits["reason"] == {
        "code": "node",
        "node": "node-amd",
        "ahead": 0,
        "before": "Take care of the memory",
    }


async def test_the_hubs_own_work_is_the_admins_and_nobody_reads_what_is_somebody_elses(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    other, headers = make_user(TEST_DB_URL, f"m{uuid.uuid4().hex[:6]}")
    theirs = await task(client, "Their secret question", user_id=uuid.UUID(str(other)))
    mine = await task(client, "Mine")
    gateway.busy = [
        {"node": "node-amd", "model": "m", "kind": "agent", "seconds": 5, "task_id": str(t.id)}
        for t in (theirs, mine)
    ]
    gateway.busy.append({"node": "node-amd", "model": "m", "kind": "memory", "seconds": 5})
    found = look(client)["running"]
    assert sorted(e["title"] for e in found) == [
        "Mine",
        "Take care of the memory",
        "Work for somebody else",
    ]
    assert next(e for e in found if e["ref_id"] == "foreign")["detail"] is None
    assert [e["title"] for e in look(client, who=headers)["running"]] == ["Their secret question"]


async def _answer(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> AnswerRun:
    conv = await _conversation(client)
    async with client.app.state.sessionmaker() as db:
        await db.execute(update(Conversation).where(Conversation.id == conv).values(title="Pumps"))
        await db.commit()
    run = AnswerRun(DEV_ADMIN_ID, conv, 7, None)
    monkeypatch.setitem(client.app.state.runs._by_message, 7, run)
    monkeypatch.setitem(client.app.state.runs._by_message, 8, run)  # its second id
    return run


async def test_an_answer_in_a_chat_is_one_line_with_the_check_it_is_based_on(
    client: TestClient, gateway: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = await _answer(client, monkeypatch)
    chat = str(run.conversation_id)
    gateway.busy = [
        {"node": "node-amd", "model": "m", "kind": "chat", "seconds": 3, "conversation_id": chat}
    ]
    [entry] = look(client, "de")["running"]
    assert (entry["kind"], entry["title"]) == ("answer", "Antwort im Chat „Pumps“")
    assert entry["stop"] == {"kind": "answer", "id": "7"} and entry["origin"] == "chat"
    assert entry["open"] == {"module": "page.chat", "props": {"id": chat}}
    # the check wakes a machine: still the same line, its step changed
    check = await task(
        client, "Read what this is about", origin="chat", conversation_id=run.conversation_id
    )
    gateway.busy = [
        {
            "node": "node-nvidia",
            "model": "m",
            "kind": "waking",
            "seconds": 9,
            "task_id": str(check.id),
        }
    ]
    [entry] = look(client)["running"]
    assert entry["kind"] == "answer" and entry["step"] == {"code": "waking", "node": "node-nvidia"}
    # the reader has the answer, the hub goes on
    run.answered = True
    assert look(client)["running"][0]["title"] == "Look over the answer in the chat “Pumps”"
    # the answer is over, the check is not: never its prompt
    run.finished = True
    [entry] = look(client, "de")["running"]
    assert entry["kind"] == "task" and entry["title"] == "Für den Chat „Pumps“ nachsehen"


async def test_an_order_is_named_after_what_was_asked_and_stands_a_moment_after_its_end(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    conv, task_id, _ = await _ordered(client, "sheets")
    gateway.busy = [
        {"node": "node-amd", "model": "m", "kind": "load", "seconds": 4, "task_id": str(task_id)}
    ]
    [entry] = look(client)["running"]
    assert entry["title"] == "Remove the note" and entry["application"] == "sheets"
    assert entry["origin"] == "chat" and entry["akte"] is None
    assert entry["open"] == {"module": "page.chat", "props": {"id": str(conv)}}
    assert entry["step"] == {"code": "loading", "node": "node-amd"} and entry["ended"] is None
    gateway.busy = []

    async def ends(status: str, ago: float) -> list[dict[str, Any]]:
        async with client.app.state.sessionmaker() as db:
            at = datetime.now(UTC) - timedelta(seconds=ago)
            await db.execute(
                update(AgentTask)
                .where(AgentTask.id == task_id)
                .values(status=status, finished_at=at)
            )
            await db.commit()
        return look(client)["running"]

    [entry] = await ends("failed", 5)
    assert entry["ended"] == "failed" and entry["stop"] is None and entry["step"] is None
    assert (await ends("canceled", 5))[0]["ended"] == "stopped"
    assert await ends("done", 40) == []


async def test_a_download_of_a_node_is_a_line_with_its_progress(
    client: TestClient, gateway: SimpleNamespace
) -> None:
    await compute_node(client)
    async with client.app.state.sessionmaker() as db:
        node = await db.scalar(select(Node.id))
    assert node is not None
    progress = {"model": "qwen", "kind": "model", "status": "running", "downloaded_bytes": 5}
    client.app.state.nodes.work.observe(
        node, "download_progress", {**progress, "total_bytes": 10}, datetime.now(UTC)
    )
    [entry] = look(client)["running"]
    assert entry["title"] == "Download a model" and entry["detail"] == "qwen"
    assert entry["nodes"] == ["node-amd"] and entry["percent"] == 50


async def test_the_pages_hear_of_a_change_once_however_many_there_are() -> None:
    told: list[int] = []
    signal = WorkSignal(lambda: told.append(1), every=0.02)
    for _ in range(20):
        signal()
    assert told == []
    await asyncio.sleep(0.05)
    assert told == [1]
    signal()
    await asyncio.sleep(0.05)
    assert told == [1, 1]


def test_the_gateway_tells_when_a_machine_takes_up_and_ends_work(client: TestClient) -> None:
    gate = client.app.state.gateway
    told: list[int] = []
    gate.on_work = lambda: told.append(1)
    gate._untrack(gate._track("node-amd", "m", "chat"))
    assert told == [1, 1]
    assert client.get("/api/overview/running", headers=AUTH).status_code == 200


def _requests(client: TestClient, kind: str, model: str = "m") -> Any:
    """A stand-in for the gateway's call: it notes the request as the real one does, with the
    context it is made in, and holds it until the test lets go."""
    gate = client.app.state.gateway
    go = asyncio.Event()

    async def call(*_args: Any, **_kwargs: Any) -> None:
        key = gate._track("node-amd", model, kind)
        gate._busy[key]["since"] -= 5
        try:
            await go.wait()
        finally:
            gate._untrack(key)

    return call, go


async def test_a_program_a_chat_started_is_one_line_with_its_machine(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its steps that are no agent runs carry the chat they were started from; the program is not
    the chat's answer, and a step of it is no line of its own (D153)."""
    conv = await _conversation(client)
    call, go = _requests(client, "block")
    monkeypatch.setattr(BlockEngine, "run", call)
    blocks = client.app.state.blocks
    program = blocks.programs()["research_report"]

    async def from_the_chat() -> Any:
        set_job_context(user_id=DEV_ADMIN_ID, conversation_id=conv)
        return blocks.start(ADMIN, program, {"question": "Which heat pump?"})

    run = await asyncio.create_task(from_the_chat())
    await asyncio.sleep(0.05)
    [entry] = look(client)["running"]
    assert (entry["kind"], entry["title"]) == ("program", "Which heat pump?")
    assert entry["nodes"] == ["node-amd"]
    # an answer in the same chat goes on at the same time: the machine works for the program
    answer = AnswerRun(DEV_ADMIN_ID, conv, 7, None)
    monkeypatch.setitem(client.app.state.runs._by_message, 7, answer)
    nodes = {e["kind"]: e["nodes"] for e in look(client)["running"]}
    assert nodes == {"answer": [], "program": ["node-amd"]}
    # somebody else's program: an admin reads only that something runs
    run.user_id = uuid.UUID(str(make_user(TEST_DB_URL, f"m{uuid.uuid4().hex[:6]}")[0]))
    assert [e["title"] for e in look(client)["running"] if e["kind"] == "chore"] == [
        "Work for somebody else"
    ]
    go.set()
    await run.task


async def test_the_notes_of_a_chat_are_the_work_of_its_person_whoever_freed_the_node(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The queue of the digests is woken by whoever gives a node back, so its work starts in that
    person's context: they must not see it, and the chat that is digested has one line for it."""
    other, headers = make_user(TEST_DB_URL, f"m{uuid.uuid4().hex[:6]}")
    theirs = await _conversation(client)
    digester = client.app.state.digester
    call, go = _requests(client, "digest_summary")
    monkeypatch.setattr(digester, "_summary_stage", call)
    monkeypatch.setitem(digester._active, theirs, DEV_ADMIN_ID)
    monkeypatch.setitem(digester._owners, theirs, DEV_ADMIN_ID)
    async with client.app.state.sessionmaker() as db:
        db.add(chat := Conversation(user_id=uuid.UUID(str(other)), title="Mine"))
        await db.commit()

    program = uuid.uuid4()  # a program of theirs whose step gave the node back
    monkeypatch.setattr(client.app.state.blocks, "owners", lambda: {str(program): chat.user_id})

    async def woken() -> None:
        set_job_context(user_id=uuid.UUID(str(other)), conversation_id=chat.id, program_id=program)
        await digester._run_summary(DEV_ADMIN_ID, theirs)

    job = asyncio.create_task(woken())
    await asyncio.sleep(0.05)
    assert look(client, who=headers)["running"] == []
    [entry] = look(client)["running"]
    assert entry["kind"] == "digest" and entry["nodes"] == ["node-amd"]
    # a new answer in the chat that is digested: the machine still works for the notes only
    run = AnswerRun(DEV_ADMIN_ID, theirs, 7, None)
    monkeypatch.setitem(client.app.state.runs._by_message, 7, run)
    nodes = {e["kind"]: e["nodes"] for e in look(client)["running"]}
    assert nodes == {"answer": [], "digest": ["node-amd"]}
    go.set()
    await job


async def test_a_load_belongs_to_the_work_it_is_for(client: TestClient) -> None:
    """Waking, loading and answering are one line whose step changes, for the hub's work too."""
    gate = client.app.state.gateway
    with work("memory"):
        key = gate._track("node-amd", "m", "load")
    gate._busy[key]["since"] -= 5
    [entry] = look(client)["running"]
    assert entry["title"] == "Take care of the memory" and entry["origin"] == "hub"
    assert entry["step"] == {"code": "loading", "node": "node-amd"}
    gate._untrack(key)


async def test_what_a_freed_place_starts_is_not_the_work_of_who_freed_it(
    client: TestClient,
) -> None:
    """A step of a program ends and wakes the queues (the digests, the batches of an Akte): what
    they start carries nothing of that program, or it would stand in the program's line."""
    gate = client.app.state.gateway
    seen: list[dict[str, Any]] = []

    async def started() -> None:
        key = gate._track("node-amd", "m")
        seen.append(next(b for b in gate.activity() if b["node"] == "node-amd"))
        gate._untrack(key)

    jobs: list[asyncio.Task[None]] = []
    gate.free_listeners.append(lambda: jobs.append(asyncio.create_task(started())))
    try:
        set_job_context(user_id=DEV_ADMIN_ID, conversation_id=uuid.uuid4(), program_id=uuid.uuid4())
        with work("block"):
            gate._slot_freed()
    finally:
        gate.free_listeners.pop()
    await asyncio.gather(*jobs)
    [job] = seen
    assert job["kind"] == "chat"  # the default of a request nobody named
    assert not {"program_id", "conversation_id", "task_id", "application"} & set(job)
