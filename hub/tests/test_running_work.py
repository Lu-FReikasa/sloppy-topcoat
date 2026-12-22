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
from tests.test_order_steps import _ordered
from tests.test_overview_running import compute_node, gateway, look, task
from tests.test_secretary import _conversation
from tests.users import make_user
from topcoat_hub import work_names
from topcoat_hub.chat_runs import AnswerRun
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
    assert waits["title"] == "Take care of the wiki" and waits["step"]["code"] == "queued"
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
