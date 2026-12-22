"""#1032: background work gives its database connection back before it waits for a model or a node.
Each of these places held one for minutes. The hub runs with a single connection; whatever stands
for the model or the node looks for a free one first."""

import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeout

from tests.test_db_connections import client as client  # the hub with one connection
from tests.test_knowledge import NOTES, add_source, ready
from tests.test_knowledge import world as world
from tests.test_memory import live_texts, model, run_consolidation, setup_node, with_compare
from tests.test_proposals import proposal
from tests.test_proposals import vm as vm
from topcoat_hub import report_service, research_profile, restart_target
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.memory_clarify import Evidence
from topcoat_hub.memory_store import MemoryStore
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.tools import Caller


class Waits:
    """The calls that wait for a model or a node, and those that found no free connection."""

    def __init__(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self.client, self.patch = client, monkeypatch
        self.seen: list[str] = []
        self.held: list[str] = []

    async def look(self, name: str) -> None:
        self.seen.append(name)
        try:  # a request of the test gives it back in a moment, a caller that holds it never does
            async with self.client.app.state.sessionmaker() as db:
                await db.execute(text("SELECT 1"))
        except PoolTimeout:
            self.held.append(name)

    def on(self, owner: Any, name: str) -> None:
        """``owner.name`` looks for a free connection before it does its work."""
        real: Callable[..., Awaitable[Any]] = getattr(owner, name)

        async def call(*args: Any, **kw: Any) -> Any:
            await self.look(name)
            return await real(*args, **kw)

        self.patch.setattr(owner, name, call)


@pytest.fixture
def waits(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[Waits]:
    w = Waits(client, monkeypatch)
    yield w
    assert w.held == []


def test_a_reports_title_is_made_without_a_connection(client: TestClient, waits: Waits) -> None:
    async def go() -> Any:
        sm = client.app.state.sessionmaker
        async with sm() as db:
            task = await AgentStore(db, DEV_ADMIN_ID).create_task(
                "depth: thorough\nWhich heat pump is quiet?",
                None,
                "gui",
                application=research_profile.APPLICATION,
            )
            task.status, task.summary = "done", "The small one."
            await db.commit()

        async def titler(*_: Any) -> str:
            await waits.look("titler")
            return "Quiet heat pumps"

        return await report_service.file_for_task(sm, DEV_ADMIN_ID, task.id, titler)

    report = client.portal.call(go)
    assert report.title == "Quiet heat pumps"
    assert waits.seen == ["titler"]


def test_the_nodes_are_asked_about_a_proposal_without_a_connection(
    client: TestClient, vm: Any, waits: Waits
) -> None:
    svc = client.app.state.proposals
    for name in ("_release_refusals", "_kb_prepare", "_sheet_prepare", "_place_prepare"):
        waits.on(svc, name)
    waits.on(restart_target, "collect")

    async def go() -> tuple[list[str], list[Any]]:
        async with client.app.state.sessionmaker() as db:
            store = AgentStore(db, DEV_ADMIN_ID)
            task = await store.create_task("why?", None, "gui")
            for _ in range(2):
                await store.add_evidence(task, "live", {"capability": "docker.ps"}, "web: up", 1)
            await db.commit()
        notes = await svc.create_from_finish(
            Caller(DEV_ADMIN_ID, True, "agent"), task.id, [proposal()], {"E1": "live", "E2": "live"}
        )
        async with client.app.state.sessionmaker() as db:
            rows = await db.execute(
                text("SELECT status FROM agent_proposals WHERE task_id = :t"), {"t": task.id}
            )
            return notes, list(rows.scalars())

    assert client.portal.call(go) == ([], ["pending"])
    assert waits.seen[-1] == "collect" and len(waits.seen) == 5


def test_a_source_is_indexed_without_a_connection_while_the_node_reads(
    client: TestClient, world: dict[str, Any], waits: Waits
) -> None:
    service = client.app.state.knowledge
    for name in ("_list", "_read", "_embed", "_mirror"):
        waits.on(service, name)
    source = add_source(client).json()
    assert ready(client, source["id"])["files"] == len(NOTES)
    assert waits.seen.count("_read") == len(NOTES)
    assert {"_list", "_embed", "_mirror"} <= set(waits.seen)
    # a new embedding model: the chunks get new vectors, the files stay
    waits.seen.clear()
    waits.patch.setattr(type(service._embedder), "id", "another")
    client.portal.call(service._index, DEV_ADMIN_ID, uuid.UUID(source["id"]))
    assert "_embed" in waits.seen and "_read" not in waits.seen


def _notes(client: TestClient, *texts: str) -> None:
    async def add() -> None:
        async with client.app.state.sessionmaker() as db:
            store = MemoryStore(db, DEV_ADMIN_ID)
            for said in texts:
                await store.add(
                    said, embedding=None, embedder=None, evidence="doc", confidence=0.9,
                    source_type="chat", source_ref={}, reason="said", actor="user",
                )  # fmt: skip
            await db.commit()

    client.portal.call(add)


def test_the_consolidation_asks_the_model_without_a_connection(
    client: TestClient, connect: Any, waits: Waits
) -> None:
    node = setup_node(client, connect)
    memory = client.app.state.memory
    first, second = "Arbeitet als Tischler", "Arbeitet als Bäcker"
    old, new = "Trinkt gern Kaffe am Morgen", "Trinkt gern Kaffee am Morgen"
    _notes(client, first, second, old)
    waits.on(memory.gateway, "call")
    waits.on(memory.embedder, "embed")

    class Said:
        """What the person wrote, read from their conversation in a session of its own."""

        async def gather(self, notes: Any) -> list[Evidence]:
            await waits.look("evidence")
            return [Evidence(n.id, "statement", n.created_at, "", message=n.text) for n in notes]

    memory.evidence_sources = [Said()]

    def plan(n: dict[str, int]) -> dict[str, Any]:
        """What the model says about one group of notes (they come in more than one)."""
        if old in n:
            return {"correct": [{"id": n[old], "text": new, "reason": "spelling"}]}
        return {"conflict": [{"a": n[first], "b": n[second], "reason": "one job"}]}

    node.answer_fn = with_compare(
        model(consolidation=plan),
        {"relation": "contradict", "question": "Which job is the current one?"},
    )
    run = run_consolidation(client)
    assert run["status"] == "ok", run
    assert (run["stats"]["disputed"], run["stats"]["corrected"]) == (1, 1), run
    assert sorted(live_texts(client)) == sorted([first, second, new])
    assert run["stats"]["reembedded"] == 3
    # the plan, the comparison and the reading of the messages; the old vectors and the new text
    assert waits.seen.count("call") >= 3 and waits.seen.count("embed") >= 2
    assert "evidence" in waits.seen
    # the next run looks at the open dispute again (tidy_conflicts, recheck_questions)
    run = run_consolidation(client)
    assert run["status"] == "ok", run


def test_notes_are_recalled_without_a_connection_while_the_question_is_embedded(
    client: TestClient, connect: Any, waits: Waits
) -> None:
    setup_node(client, connect)
    memory = client.app.state.memory
    _notes(client, "Wohnt in Hamburg")
    waits.on(memory.embedder, "embed")

    async def recall() -> list[Any]:
        question = "Was weißt du über Hamburg?"
        return await memory.recall(DEV_ADMIN_ID, question, 500, application="chat")

    assert [r.text for r in client.portal.call(recall)] == ["Wohnt in Hamburg"]
    assert waits.seen == ["embed"]
