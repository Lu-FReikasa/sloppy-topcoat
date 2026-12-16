"""project.node.find (2.62 part 3): a short node text comes whole, a long one through the finder,
and without the finder the head of the text, said so. project.node.get points to it."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from topcoat_hub.blocks.engine import RunResult
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.project_read_tools import LONG_TEXT, READ_NAMES
from topcoat_hub.project_runs import RunService
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.project_tools import ProjectTools
from topcoat_hub.tools import Caller

AGENT = Caller(user_id=USER, admin=False, via="agent", application="project")
LONG = "".join(f"Zeile {i}: Bericht über den Lauf.\n" for i in range(400))  # ~12k characters


async def _node(client: TestClient, body: str) -> Any:
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Find {uuid.uuid4().hex[:6]}")
    return await store.create_node(USER, project.id, kind="task", title="Bericht", body=body)


class FakeRuns:
    def __init__(self, answer: tuple[str, str]) -> None:
        self.answer = answer
        self.asked: list[tuple[str, str]] = []

    async def find_passages(self, user_id: uuid.UUID, text: str, question: str) -> tuple[str, str]:
        self.asked.append((text, question))
        return self.answer


@pytest.mark.asyncio
async def test_a_short_text_comes_whole_and_a_long_one_through_the_finder(
    client: TestClient,
) -> None:
    assert "project.node.find" in READ_NAMES  # read only: no card, no staging
    tools = ProjectTools(client.app.state.sessionmaker)
    tools.runs = FakeRuns(("Zeile 12 (passt):\n  Zeile 11: Bericht über den Lauf.", ""))
    short = await _node(client, "kurz und klar")
    out = (await tools.run_tool(AGENT, "project.node.find", {"node_id": str(short.id),
                                "question": "Was?"}))["output"]  # fmt: skip
    assert out["text"] == "kurz und klar" and tools.runs.asked == []
    long = await _node(client, LONG)
    args = {"node_id": str(long.id), "question": "Wann lief es?"}
    out = (await tools.run_tool(AGENT, "project.node.find", args))["output"]
    assert out["passages"].startswith("Zeile 12") and "text" not in out
    assert tools.runs.asked == [(LONG, "Wann lief es?")]
    tools.runs = FakeRuns(("", "too many runs are going"))
    out = (await tools.run_tool(AGENT, "project.node.find", args))["output"]
    assert len(out["text"]) == LONG_TEXT and "too many runs" in out["cut"]
    got = (await tools.run_tool(AGENT, "project.node.get", {"node_id": str(long.id)}))["output"]
    assert "project.node.find" in got["long_text"]
    assert next(iter(got)) == "long_text"  # before the text: a reader sees long output in parts
    got = (await tools.run_tool(AGENT, "project.node.get", {"node_id": str(short.id)}))["output"]
    assert "long_text" not in got


@pytest.mark.asyncio
async def test_many_passages_are_cut_to_whole_ones_that_fit_one_part(client: TestClient) -> None:
    """Live 2026-12-16: 7 kB of passages were cut for the prompt themselves."""
    block = "Zeilen 1-15 (x):\n" + "\n".join(f"  {'y' * 60}" for _ in range(15))  # ~1k chars
    tools = ProjectTools(client.app.state.sessionmaker)
    tools.runs = FakeRuns(("\n\n".join([block] * 6), ""))
    long = await _node(client, LONG)
    args = {"node_id": str(long.id), "question": "Was?"}
    out = (await tools.run_tool(AGENT, "project.node.find", args))["output"]
    assert out["passages"] == "\n\n".join([block] * 2) and out["left_out"].startswith("4 more")


class FakeBlocks:
    def __init__(self, result: RunResult, seconds: float = 0.0) -> None:
        self.result, self.seconds = result, seconds
        self.stopped: list[uuid.UUID] = []

    def programs(self) -> dict[str, Any]:
        return {"find_passages": {"name": "find_passages"}}

    def start(self, user: Any, program: Any, inputs: dict[str, Any]) -> Any:
        async def drive() -> None:
            await asyncio.sleep(self.seconds)

        return SimpleNamespace(run_id=uuid.uuid4(), task=asyncio.ensure_future(drive()),
                               result=self.result)  # fmt: skip

    async def stop(self, user_id: uuid.UUID, run_id: uuid.UUID) -> bool:
        self.stopped.append(run_id)
        return True


@pytest.mark.asyncio
async def test_the_run_service_waits_for_the_finder_and_says_why_not(client: TestClient) -> None:
    from topcoat_hub.project_events import PERSON

    runs = RunService(client.app.state.sessionmaker, SimpleNamespace(), PERSON)
    ok = RunResult(status="ok", vars={"passages": "Zeile 3:\n  x"})
    runs.blocks = FakeBlocks(ok)
    assert await runs.find_passages(USER, LONG, "q") == ("Zeile 3:\n  x", "")
    runs.blocks = FakeBlocks(RunResult(status="failed", error="no model"))
    assert await runs.find_passages(USER, LONG, "q") == ("", "no model")
    failed_reads = RunResult(status="ok", vars={"passages": ""}, notes=["stack[1]: no model"])
    runs.blocks = FakeBlocks(failed_reads)
    found, why = await runs.find_passages(USER, LONG, "q")
    assert found == "" and why == "nothing came back; the run noted: stack[1]: no model"
    slow = FakeBlocks(ok, seconds=5)
    runs.blocks = slow
    found, why = await runs.find_passages(USER, LONG, "q", seconds=0.05)
    assert found == "" and "longer than" in why and len(slow.stopped) == 1
