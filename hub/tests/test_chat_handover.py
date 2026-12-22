"""The chat model gives work it cannot do here as an order (D142, replacing the hand-over of D65):
offered as a function next to the check. A change of code becomes a ``project.order`` that waits
for the person's click in the Akte (Secretary while there is none); reading work goes at once; a
question about the Akten is pointed there."""

import json
import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_chat_tools import ask_with, use_native_model, world  # noqa: F401 - the fixture
from tests.test_project_queue import QueueFake
from topcoat_hub import chat_tools, clipper_orders


def chat_conversation(client: TestClient) -> str:
    return client.post("/api/conversations", headers=AUTH, json={"application": "chat"}).json()[
        "id"
    ]


def quiet_dossier(client: TestClient) -> None:
    """No model draft: what is asked comes from the request itself."""
    client.app.state.handovers._ask = _no_answer


async def _no_answer(*_args: Any, **_kw: Any) -> str | None:
    return None


def test_the_chat_model_is_offered_a_hand_over_to_the_other_programs(
    client: TestClient,
    world,  # noqa: F811
) -> None:
    _, _, node = world
    use_native_model(client)
    ask_with(client, chat_conversation(client), "Wie spät ist es in Tokio?")
    offered = {t["function"]["name"]: t["function"] for t in node.tool_requests[0]["tools"]}
    assert "hand_over" in offered
    targets = offered["hand_over"]["parameters"]["properties"]["to"]["enum"]
    assert "admin" in targets and "chat" not in targets  # not to itself
    assert "Docker containers" in offered["hand_over"]["description"]


async def test_a_change_of_code_becomes_an_order_that_waits_for_the_click(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live 2026-12-10: the build of a fix left through a hand-over, outside its Akte."""
    from topcoat_hub.models import Order, ProjectNode

    _, _, node = world
    use_native_model(client)
    fake = QueueFake(client.app.state.sessionmaker)
    monkeypatch.setattr(client.app.state.agents, "start", fake.start)

    async def repos(state: Any, user: Any) -> list[str]:
        return ["sloppy-topcoat-local"]

    drafted = {
        "action": "fix",
        "topic": "copy split models",
        "goal": "Let models.send copy a split GGUF part by part.",
        "acceptance": ["a two-part model arrives whole"],
        "repo": "somewhere-else",
    }

    quoted: list[str] = []

    async def ask(state: Any, model: str, system: str, text: str) -> str:
        quoted.append(text)
        assert "sloppy-topcoat-local" in text and "Kopier" in text
        return json.dumps(drafted)

    monkeypatch.setattr(clipper_orders, "writable_repos", repos)
    monkeypatch.setattr(clipper_orders, "_ask", ask)
    node.tool_call_fn = lambda req: {
        "__name": "hand_over",
        "to": "dev",
        "request": "Kopierfunktion für geteilte GGUF-Modelle bauen",
    }
    conv = chat_conversation(client)
    status, events, _ = ask_with(client, conv, "Bau bitte die Kopierfunktion für geteilte Modelle")
    kinds = [e for e, _ in events]
    assert status == 200 and kinds[-1] == "done" and "order" in kinds and "handover" not in kinds
    assert "tools_start" not in kinds  # no check ran in Chat
    where: dict[str, Any] = next(d for e, d in events if e == "order")
    done = next(d for e, d in events if e == "done")["message"]
    assert f"#/project/{where['project']}/{where['node']}" in done["content"]
    assert "wartet auf deinen Klick" in done["content"] and "Sekretariat" in done["content"]
    assert fake.calls == []  # nothing went out before the click
    async with client.app.state.sessionmaker() as db:
        order = await db.get(ProjectNode, uuid.UUID(where["node"]))
        assert order is not None and order.message_type == "project.order"
        assert order.msg_state == "awaiting_click" and order.source_app == "project"
        payload = order.payload or {}
        assert payload["repo"] == "sloppy-topcoat-local"  # not a repository it may not build in
        assert payload["branch"].startswith("topcoat/copy-split-models-")
        assert payload["spec"]["goal"] == drafted["goal"]
        assert payload["acceptance"] == drafted["acceptance"]
        [row] = (await db.scalars(sa.select(Order).where(Order.conversation_id == conv))).all()
        assert row.message_id == order.id and row.target == "dev" and row.report_when_done
    # asked again, the order is drafted from the question, not from the answer it replaces (#1051)
    r = client.post(f"/api/conversations/{conv}/regenerate", headers=AUTH)
    assert r.status_code == 200 and len(quoted) == 2
    assert "user: Bau bitte" in quoted[1] and "assistant:" not in quoted[1]


def test_reading_work_goes_at_once_as_the_secretarys_order(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, node = world
    use_native_model(client)
    fake = QueueFake(client.app.state.sessionmaker)
    monkeypatch.setattr(client.app.state.agents, "start", fake.start)
    # this world has no notes: without the Akten tools (2026-12-19) and the hub's view of the
    # models (2026-12-22, the group of topcoat.guide) the chat has none and hands on
    for tool in ("project", "downloads", "fit"):
        monkeypatch.setattr(client.app.state.agents.tools, tool, None)
    node.tool_call_fn = lambda req: {
        "__name": "hand_over",
        "to": "admin",
        "request": "Warum startet der Container web dauernd neu?",
    }
    conv = chat_conversation(client)
    status, events, _ = ask_with(client, conv, "Warum startet mein Container web dauernd neu?")
    kinds = [e for e, _ in events]
    assert status == 200 and kinds[-1] == "done" and "handover" not in kinds
    done = next(d for e, d in events if e == "done")["message"]
    assert "weitergegeben" in done["content"] and "Verwaltung" in done["content"]
    assert len(fake.calls) == 1 and fake.calls[0]["application"] == "admin"  # no click (D112)
    assert client.get("/api/handovers", headers=AUTH).json()["handovers"] == []


def test_a_target_the_model_made_up_is_not_prepared(client: TestClient, world) -> None:  # noqa: F811
    _, _, node = world
    use_native_model(client)
    node.tool_call_fn = lambda req: {"__name": "hand_over", "to": "nowhere"}
    _, events, _ = ask_with(client, chat_conversation(client), "Mach etwas Unmögliches")
    assert "order" not in [e for e, _ in events]
    assert client.get("/api/handovers", headers=AUTH).json()["handovers"] == []


def test_the_arguments_are_read_safely() -> None:
    assert chat_tools.handover_from('{"to": "admin", "request": "a  b"}') == ("admin", "a b")
    assert chat_tools.handover_from("not json") == ("", "")
    assert chat_tools.handover_from('{"to": 3}') == ("", "")


def test_a_program_is_offered_for_what_it_adds_to_the_conversation(
    client: TestClient,
    world,  # noqa: F811
) -> None:
    """Chat has the notes and the web: Recherche adds no tool, but its kind of work, a thorough
    research filed as a report (2026-11-13: a hand-over "to Research" went to Projekte because
    Research was never offered); Verwaltung is offered for its servers. The web is not named as
    something another program adds."""
    _, _, node = world
    use_native_model(client)
    ask_with(client, chat_conversation(client), "Wie spät ist es in Tokio?")
    offered = {t["function"]["name"]: t["function"] for t in node.tool_requests[0]["tools"]}
    targets = offered["hand_over"]["parameters"]["properties"]["to"]["enum"]
    assert "research" in targets and "admin" in targets
    assert "thorough research" in offered["hand_over"]["description"]
    assert "the web" not in offered["hand_over"]["description"]


def test_a_project_question_in_chat_is_checked_with_the_akten_tools(
    client: TestClient,
    world,  # noqa: F811
) -> None:
    """Live 2026-11-14 Chat had no project tools and was pointed to the Akten; since 2026-12-19 the
    one chat's check has them (a group loaded on request, D147) and reads the Akte itself."""
    _, _, node = world
    use_native_model(client)
    quiet_dossier(client)
    node.tool_call_fn = lambda req: {"__name": "look_at_my_systems", "what": "Aufgaben lesen"}
    conv = chat_conversation(client)
    question = "Welche Aufgaben hat das Projekt TEST Messlatte?"
    status, events, _ = ask_with(client, conv, question)
    kinds = [e for e, _ in events]
    assert status == 200 and kinds[-1] == "done" and "order" not in kinds
    assert "tools_done" in kinds  # the check ran, with the Akten tools
    done = next(d for e, d in events if e == "done")["message"]
    assert "Das steht in deinen Akten" not in done["content"]


def test_only_a_project_question_without_project_tools_is_redirected() -> None:
    from types import SimpleNamespace

    from topcoat_hub import tool_groups
    from topcoat_hub.chat_engine.answer import project_owner

    targets = (("project", ", ".join(tool_groups.labels(["project", "notes"]))),)

    def turn(text: str, groups: list[str] | None) -> Any:
        return SimpleNamespace(
            scope={"groups": groups}, last_user_text=text, handover_targets=targets
        )

    assert project_owner(turn("Welche Aufgaben hat das Projekt X?", ["notes", "wiki"])) == "project"
    assert project_owner(turn("Welche Aufgaben hat das Projekt X?", ["project", "notes"])) is None
    assert project_owner(turn("Welche Aufgaben hat das Projekt X?", None)) is None
    assert project_owner(turn("Wie spät ist es in Tokio?", ["notes"])) is None
    # Development: "the project" is the repository; the project system's own words still redirect
    dev = ["workshop", "notes"]
    question = "Look into the repository and tell me the main language of the project."
    assert project_owner(turn(question, dev)) is None
    assert project_owner(turn("Welche Aufgaben hat das Projekt X?", dev)) == "project"
    assert project_owner(turn("Which projects are active?", dev)) == "project"
    assert project_owner(turn("What are the open tasks of project X?", dev)) == "project"
    # ... but a theme or a CI task is work on the repository
    assert project_owner(turn("Make a dark theme for the desktop.", dev)) is None
    assert project_owner(turn("Bau ein Thema mit Sternen", dev)) is None
    assert project_owner(turn("Which tasks fail in CI?", dev)) is None


def test_a_check_the_hub_starts_for_a_project_question_runs_with_the_akten_tools(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    """The second way into a check: the hub starts it itself. Since 2026-12-19 the check has the
    Akten tools, so it runs instead of being pointed to the Akten."""
    from topcoat_hub.chat_engine import answer as chat_api

    use_native_model(client)
    quiet_dossier(client)

    async def detected(request, user, turn, tools, routable):  # type: ignore[no-untyped-def]
        turn.in_program = True
        return "detected", None

    monkeypatch.setattr(chat_api, "_plan_check", detected)
    conv = chat_conversation(client)
    status, events, _ = ask_with(client, conv, "Welche Aufgaben hat das Projekt X?")
    kinds = [e for e, _ in events]
    assert status == 200 and kinds[-1] == "done" and "order" not in kinds
    assert "tools_done" in kinds
    done = next(d for e, d in events if e == "done")["message"]["content"]
    assert "Das steht in deinen Akten" not in done
