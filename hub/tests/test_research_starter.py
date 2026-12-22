"""One research from the chat, one report (#610).

(1) The chat's own thorough research and the "start as a research" offer start the job through
one function (``chat_engine.answer.start_research_job``): the same running line, the same watcher,
the same ``chat_message`` event. (2) The block program files the report of its research itself;
the agent task of origin ``block`` files none, so a slow titler can no longer give two reports."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import waiting_cards
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask
from topcoat_hub.report_store import ReportStore


def _published(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    seen: list[tuple[str, Any]] = []
    bus = client.app.state.bus
    real = bus.publish

    def record(kind: str, data: Any) -> Any:
        seen.append((kind, data))
        return real(kind, data)

    monkeypatch.setattr(bus, "publish", record)
    return seen


def _start_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Count the starts through the one starter, still letting it run."""
    from topcoat_hub.api import chat as chat_api
    from topcoat_hub.chat_engine import answer

    calls: list[dict[str, Any]] = []
    real = answer.start_research_job

    async def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append({"question": args[3], **kwargs})
        return await real(*args, **kwargs)

    monkeypatch.setattr(answer, "start_research_job", counted)
    monkeypatch.setattr(chat_api, "start_research_job", counted)
    return calls


def test_the_chats_thorough_research_starts_through_the_one_starter(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from topcoat_hub.chat_engine.answer import _research_start_events

    calls = _start_calls(monkeypatch)
    seen = _published(client, monkeypatch)
    conv = client.post("/api/conversations", headers=AUTH, json={"application": "research"}).json()
    conv_id = uuid.UUID(conv["id"])
    turn = SimpleNamespace(
        conversation_id=conv_id,
        last_user_text="Which home server uses least power?",
        person_text="Which home server uses least power?",
        language="en",
        continues=None,
        checked=False,
        written="",
        saved=False,
        cause_sources=None,
        cards=waiting_cards.NONE,
        sources={},
        message_id=None,
        research_job=False,
    )
    request = SimpleNamespace(app=client.app)
    user = SimpleNamespace(uuid=DEV_ADMIN_ID, role="admin")

    async def go() -> list[str]:
        return [chunk async for chunk in _research_start_events(request, user, turn)]  # type: ignore[arg-type]

    chunks = client.portal.call(go)
    assert [c.split("\n", 1)[0] for c in chunks] == ["event: delta", "event: done"]
    assert turn.research_job is True
    assert [c["question"] for c in calls] == ["Which home server uses least power?"]
    # the running line is announced like the offer's: other tabs of the person see it
    assert any(k == "chat_message" and d["conversation_id"] == str(conv_id) for k, d in seen)
    runs = client.get("/api/research/runs", headers=AUTH).json()["runs"]
    assert runs[0]["question"] == "Which home server uses least power?"


def test_the_offer_starts_through_the_same_starter(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_research_api import _offer

    calls = _start_calls(monkeypatch)
    seen = _published(client, monkeypatch)
    conv = client.post("/api/conversations", headers=AUTH, json={"application": "research"}).json()
    offer = _offer(client, conv["id"], "Was kostet ein Heimserver?")
    r = client.post(
        f"/api/conversations/{conv['id']}/research", headers=AUTH, json={"offer_message_id": offer}
    )
    assert r.status_code == 202, r.text
    assert [c["question"] for c in calls] == ["Was kostet ein Heimserver?"]
    assert calls[0]["person_text"] == "Was kostet ein Heimserver?"
    assert any(k == "chat_message" and d["message_id"] == r.json()["id"] for k, d in seen)


THOROUGH = "depth: thorough\nWhat is X?"


async def _task(
    client: TestClient, origin: str, status: str = "running", prompt: str = THOROUGH
) -> uuid.UUID:
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(
            AgentTask(
                id=task_id,
                user_id=DEV_ADMIN_ID,
                prompt=prompt,
                title="X",
                status=status,
                application="research",
                origin=origin,
                summary="X is a letter.",
                diagnosis={"summary": "X is a letter.", "findings": []},
            )
        )
        await db.commit()
    return task_id


async def _report_of(client: TestClient, task_id: uuid.UUID) -> Any:
    async with client.app.state.sessionmaker() as db:
        return await ReportStore(db, DEV_ADMIN_ID).by_task(task_id)


@pytest.mark.parametrize(("origin", "files"), [("block", False), ("chat", True)])
def test_only_a_research_outside_a_block_program_files_its_report_when_it_ends(
    client: TestClient, origin: str, files: bool
) -> None:
    loop = client.app.state.agents.loop

    async def go() -> Any:
        task_id = await _task(client, origin)
        await loop._finish(DEV_ADMIN_ID, task_id, "done")
        return await _report_of(client, task_id)

    assert (client.portal.call(go) is not None) is files


@pytest.mark.parametrize(
    ("depth", "files"), [("thorough", True), ("default", True), ("quick", False)]
)
def test_the_block_program_files_its_research_itself(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, depth: str, files: bool
) -> None:
    """Every depth but a quick look files a report, as the task itself did before #610."""
    from topcoat_hub.blocks import service

    async def seed() -> uuid.UUID:
        return await _task(client, "block", status="done", prompt=f"depth: {depth}\nWhat is X?")

    task_id = client.portal.call(seed)

    class DoneCheck:
        def __init__(self, *a: Any, **kw: Any) -> None:
            task = SimpleNamespace(
                id=task_id, status="done", summary="X is a letter.", diagnosis={}
            )
            self.result = SimpleNamespace(task=task, error="", reason="")

        async def events(self) -> Any:
            return
            yield

    monkeypatch.setattr(service, "ToolCheck", DoneCheck)
    state = client.app.state
    user = SimpleNamespace(uuid=DEV_ADMIN_ID, role="admin")
    ports = service.HubBlockPorts(None, state.agents, state.sessionmaker, state.settings, user)  # type: ignore[arg-type]

    async def go() -> Any:
        out = await ports.agent("What is X?", "research", depth, None)
        return out, await _report_of(client, task_id)

    out, report = client.portal.call(go)
    assert out.ok and (report is not None) is files
    if report is not None:
        assert ports.report_id == report.id  # the program's own report is the next version of it
    assert "X is a letter." in out.text
