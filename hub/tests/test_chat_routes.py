"""One turn per route of the answer path (D141, step S2): what a message turns into today.

``pipeline.pipeline_events`` decides that by a chain of early returns. These tests send a message
over HTTP and look only at what comes back (events, the stored message), never at the functions
behind it, so the route table of S3 has to keep them green. Which route wins over which is not
tested here: that is the order test of S3."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import FakeNode, eventually, online_node
from tests.test_agent import finish, tool, use
from tests.test_chat import chat_requests, new_conv, use_model
from tests.test_chat_tools import FINDINGS, ask_with
from tests.test_project_iterations import FORM, FORM_BODY
from tests.test_project_queue import QueueFake
from tests.test_tools import tools_node
from topcoat_hub import secretary
from topcoat_hub.chat_engine import answer
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.project_iterations import IterationStore
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.report_store import ReportStore

Events = list[tuple[str, dict[str, Any]]]


def _done(events: Events) -> dict[str, Any]:
    return next(d["message"] for e, d in reversed(events) if e == "done")


def _card(events: Events, key: str) -> bool:
    """A card of the hub with ``key`` and no check behind it."""
    cards = [d["message"]["report"] for e, d in events if e == "report"]
    return "tools_done" not in dict(events) and any(key in c for c in cards)


def _hub_says(events: Events, *words: str) -> bool:
    return dict(events).get("meta", {}).get("node") == "hub" and any(
        w in _done(events)["content"] for w in words
    )


# how each route shows in what the browser gets; a turn must carry exactly one of these marks
MARKS: dict[str, Callable[[Events], bool]] = {
    "reaction": lambda ev: _done(ev)["kind"] == "reaction",
    "issue": lambda ev: _card(ev, "issue"),
    "offline": lambda ev: _hub_says(ev, "is not connected right now"),
    "secretary": lambda ev: _hub_says(ev, "I handed this to", "Nothing is handed on"),
    "handoff": lambda ev: _done(ev)["kind"] == "handoff",
    "research recalled": lambda ev: "(#/library/report" in _done(ev)["content"],
    "research job": lambda ev: _done(ev)["status"] == "running",
    "research offer": lambda ev: "research_offer" in (_done(ev)["report"] or {}),
    "iteration": lambda ev: _card(ev, "iterate"),
    "rewrite": lambda ev: _card(ev, "changes_for"),
    "owner": lambda ev: "That is in your Akten" in _done(ev)["content"],
    "check": lambda ev: "tools_done" in dict(ev),
    "plain": lambda ev: (
        dict(ev).get("meta", {}).get("node") == "node-a" and "tools_done" not in dict(ev)
    ),
}


def landed(events: Events) -> list[str]:
    return [route for route, mark in MARKS.items() if mark(events)]


def turn(client: TestClient, conv: str, text: str, tools: str = "auto") -> Events:
    status, events, r = ask_with(client, conv, text, tools)
    assert status == 200 and events[-1][0] == "done", r.text
    return events


@pytest.fixture
def model(client: TestClient, connect: Any) -> FakeNode:
    """The node that answers the chat; no tool node, so no check is possible."""
    node = online_node(client, connect, "node-a", loaded=["small"])
    use_model(client)
    return node


@pytest.fixture
def world(client: TestClient, connect: Any, model: FakeNode) -> FakeNode:
    """The same with a tool node next to it."""
    tools_node(client, connect, "vm-docker", extra=("web.search",))
    return model


def test_a_thank_you_is_answered_with_a_reaction(client: TestClient, model: FakeNode) -> None:
    conv = new_conv(client)
    turn(client, conv, "Explain TCP")
    asked = len(chat_requests(model))
    assert landed(turn(client, conv, "Thanks!")) == ["reaction"]
    assert len(chat_requests(model)) == asked


def test_a_problem_is_filed_as_an_issue(client: TestClient, model: FakeNode) -> None:
    store = ProjectStore(client.app.state.sessionmaker)
    client.portal.call(lambda: store.create_project(DEV_ADMIN_ID, title="Topcoat"))
    events = turn(client, new_conv(client), "Problem: the window jumps back when I drag it")
    assert landed(events) == ["issue"]
    assert chat_requests(model) == []


def test_a_node_that_is_away_gets_one_line(
    client: TestClient, connect: Any, world: FakeNode
) -> None:
    node_id, away = tools_node(client, connect, "tools-gamma")
    away.close()
    eventually(lambda: client.app.state.sessions.get(uuid.UUID(node_id)) is None)
    events = turn(client, new_conv(client), "What is the status of tools-gamma?")
    assert landed(events) == ["offline"]
    assert chat_requests(world) == []


@pytest.mark.parametrize(
    "decision",
    [
        secretary.Route("hand_on", "research", "Compare two backup tools", (), False),
        secretary.Route("status"),
    ],
    ids=["hand_on", "status"],
)
def test_the_secretary_takes_a_turn(
    client: TestClient,
    world: FakeNode,
    monkeypatch: pytest.MonkeyPatch,
    decision: secretary.Route,
) -> None:
    client.app.state.settings.secretary_routing = True
    monkeypatch.setattr(
        client.app.state.agents, "start", QueueFake(client.app.state.sessionmaker).start
    )

    async def route(*_: Any, **__: Any) -> secretary.Route:
        return decision

    monkeypatch.setattr(secretary, "route", route)
    events = turn(client, new_conv(client, application="chat"), "Compare two backup tools for me")
    assert landed(events) == ["secretary"]
    assert chat_requests(world) == []


def test_a_forced_check_without_tools_is_refused(client: TestClient, model: FakeNode) -> None:
    status, _, r = ask_with(client, new_conv(client), "How are my servers?", tools="on")
    assert status == 409 and r.json()["detail"]["code"] == "no_capabilities"
    assert chat_requests(model) == []


def test_work_that_may_take_long_is_handed_off(client: TestClient, world: FakeNode) -> None:
    use(client, finish("done", FINDINGS))
    events = turn(client, new_conv(client), "Take your time and write a detailed report on TCP")
    assert landed(events) == ["handoff"]


@pytest.mark.parametrize(
    ("quality", "route"), [("balanced", "research offer"), ("thorough", "research job")]
)
def test_a_question_in_research_is_offered_or_started_as_a_research(
    client: TestClient, world: FakeNode, quality: str, route: str
) -> None:
    conv = new_conv(client, application="research")
    client.patch(f"/api/conversations/{conv}", headers=AUTH, json={"quality": quality})
    assert landed(turn(client, conv, "Which home server uses the least power?")) == [route]
    runs = client.get("/api/research/runs", headers=AUTH).json()["runs"]
    assert len(runs) == (1 if route == "research job" else 0)


def test_a_question_about_an_earlier_research_gets_its_report(
    client: TestClient, world: FakeNode
) -> None:
    async def filed() -> None:
        async with client.app.state.sessionmaker() as db:
            await ReportStore(db, DEV_ADMIN_ID).create(
                title="Power use of home servers",
                question="Which home server uses the least power?",
                language="en",
                depth="thorough",
                body="# Report\n\nThe small one.",
                meta={"by": "block program"},
            )
            await db.commit()

    client.portal.call(filed)
    conv = new_conv(client, application="research")
    events = turn(client, conv, "Summarize my research from earlier on the power use of servers")
    assert landed(events) == ["research recalled"]


@pytest.mark.parametrize("marked", [True, False])
def test_the_line_and_the_summary_of_an_earlier_research_have_its_mark(
    client: TestClient, world: FakeNode, monkeypatch: pytest.MonkeyPatch, marked: bool
) -> None:
    """D131, with the summary the model writes: each message has the mark of the report itself."""
    monkeypatch.setattr(answer, "WATCH_SECONDS", 0.05)

    async def filed() -> None:
        async with client.app.state.sessionmaker() as db:
            await ReportStore(db, DEV_ADMIN_ID).create(
                title="Power use of home servers",
                question="Which home server uses the least power?",
                language="en",
                depth="thorough",
                body="# Report\n\nThe small one.",
                meta={"screen_read": True} if marked else {},
            )
            await db.commit()

    client.portal.call(filed)
    conv = new_conv(client, application="research")
    turn(client, conv, "Summarize my research from earlier on the power use of servers")

    def answers() -> list[dict[str, Any]]:
        got = client.get(f"/api/conversations/{conv}", headers=AUTH).json()["messages"]
        found = [m for m in got if m["role"] == "assistant"]
        assert [m["status"] for m in found] == ["complete", "complete"]
        return found

    assert [m["screen_read"] for m in eventually(answers)] == [marked, marked]


async def _task_with_a_result(client: TestClient) -> None:
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(DEV_ADMIN_ID, title="Garden")
    topic = await store.create_node(DEV_ADMIN_ID, project.id, kind="topic", title="Beds")
    task = await store.create_node(
        DEV_ADMIN_ID, project.id, kind="task", title="Plan", body=FORM_BODY, fields=FORM,
        parent_id=topic.id,
    )  # fmt: skip
    result = await store.create_node(
        DEV_ADMIN_ID, project.id, kind="report", report_kind="document",
        title="Result: Plan", body="v1", parent_id=task.id,
    )  # fmt: skip
    await IterationStore(client.app.state.sessionmaker).file(DEV_ADMIN_ID, task.id, result.id)


@pytest.mark.parametrize(
    ("text", "route"),
    [
        ("Please make a v2 of 1.1 in Garden, with more shade", "iteration"),
        ("Bitte arbeite 1.1 in Garden genauer aus", "rewrite"),
    ],
)
def test_a_task_in_a_project_gets_its_next_version_or_a_rewrite(
    client: TestClient, world: FakeNode, text: str, route: str
) -> None:
    client.portal.call(_task_with_a_result, client)
    world.answer_fn = lambda req: (
        "### 1.1 Plan\n- [ ] draw the beds\n\nStep by step."
        if req["messages"][0]["content"].startswith("You write tasks")
        else None
    )
    events = turn(client, new_conv(client, application="project"), text)
    assert landed(events) == [route]


def test_a_check_that_cannot_read_the_akten_points_to_them(
    client: TestClient, world: FakeNode, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No contract makes the Akten a target of a hand-over since D142, so the target is given
    here; the route itself still stands in the chain."""
    from topcoat_hub import tool_groups
    from topcoat_hub.chat_engine import answer

    async def targets(*_: Any) -> tuple[tuple[str, str], ...]:
        return (("project", ", ".join(tool_groups.labels(["project"]))),)

    monkeypatch.setattr(answer, "_handover_targets", targets)
    conv = new_conv(client, application="admin")
    assert landed(turn(client, conv, "Which tasks does the project Garden have?")) == ["owner"]


def test_a_question_about_a_machine_is_checked(client: TestClient, world: FakeNode) -> None:
    use(client, tool("vm-docker", "docker.ps"), finish("web runs.", FINDINGS))
    events = turn(client, new_conv(client), "What is the status of vm-docker?")
    assert landed(events) == ["check"]


@pytest.mark.parametrize("tools", ["auto", "off"])
def test_everything_else_is_answered_by_the_model(
    client: TestClient, world: FakeNode, tools: str
) -> None:
    events = turn(client, new_conv(client), "Explain TCP in one sentence", tools)
    assert landed(events) == ["plain"]
    assert len(chat_requests(world)) == 1
