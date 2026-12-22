"""Faults of the one chat, replayed with scripted models (D141, step S2).

Each test plays one conversation that went wrong live, with invented names: the models say what
they said then, and the hub has to come out right all the same. A fault that still stands is an
``xfail`` that names it. The marks are strict: the fix that ends a fault turns its test red until
the mark is taken off, so they always say what is still open. The cases next to a fault that pass
show that the script is sound, so a mark does not hide a broken test."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.fakenode import FakeNode, eventually
from tests.test_agent import finish, tool
from tests.test_chat import new_conv
from tests.test_chat_tools import FINDINGS, ask_with, use_native_model, world  # noqa: F401
from tests.test_project_queue import QueueFake
from tests.test_secretary import _conversation, _messages, _service, _task
from topcoat_hub import order_brief, secretary
from topcoat_hub.models import DEV_ADMIN_ID


def fault(reason: str) -> pytest.MarkDecorator:
    """Only the assertion a test is about may fail; a replay that breaks before it is an error."""
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


def known_fault(*values: Any, reason: str) -> Any:
    return pytest.param(*values, marks=fault(reason))


def _filled(schema: dict[str, Any], said: dict[str, Any]) -> dict[str, Any]:
    """An answer in the form the hub asked for: what the model says, nothing in the rest."""
    empty = {"boolean": False, "array": [], "string": ""}
    return {
        key: said.get(key, "keine" if "keine" in p.get("enum", ()) else empty.get(p.get("type")))
        for key, p in schema["properties"].items()
    }


def routing_says(client: TestClient, node: FakeNode, **said: Any) -> None:
    """The routing model answers every message with ``said``, over the wire: the hub's form and
    its reading of the answer are part of the replay."""
    client.app.state.settings.secretary_routing = True

    def answer(req: dict[str, Any]) -> str | None:
        form = (req.get("response_format") or {}).get("json_schema") or {}
        return json.dumps(_filled(form["schema"], said)) if form.get("name") == "route" else None

    node.answer_fn = answer


def queue(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> QueueFake:
    fake = QueueFake(client.app.state.sessionmaker)
    monkeypatch.setattr(client.app.state.agents, "start", fake.start)
    return fake


def said(client: TestClient, conv: str, text: str) -> str:
    status, events, r = ask_with(client, conv, text)
    if status != 200 or events[-1][0] != "done":
        raise RuntimeError(f"no answer: {r.text}")
    content: str = events[-1][1]["message"]["content"]
    return content


ADMIN_LOOKS = {
    "action": "hand_on",
    "to": "admin",
    "topic": "Find out why web is slow",
    "needs": "machines",
}


# --- a question asked again although it was answered ---------------------------------------------


@fault("the brief of an order asks the person the same question every turn (D149)")
def test_an_answered_question_is_not_asked_again(
    client: TestClient,
    world: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routing_says(client, world[2], **ADMIN_LOOKS)
    fake = queue(client, monkeypatch)
    question = "Which machine does it run on?"

    async def prepare(*_: Any) -> order_brief.Prepared:
        return order_brief.Prepared(None, (question,))  # the model asks whatever it was told

    monkeypatch.setattr(order_brief, "prepare", prepare)
    conv = new_conv(client, application="chat")
    first = said(client, conv, "Find out why web is slow")
    if question not in first or fake.calls:
        raise RuntimeError(f"the first turn did not ask: {first}")
    assert question not in said(client, conv, "On vm-docker.")
    assert [c["application"] for c in fake.calls] == ["admin"]


# --- an employee's success told as a failure -----------------------------------------------------


@pytest.mark.parametrize(
    "employee",
    [
        "research",
        "admin",
        known_fault("sheets", reason="sheets.result is missing in result_forms.RESULT_TYPES"),
    ],
)
async def test_a_finished_order_is_told_as_finished(client: TestClient, employee: str) -> None:
    fake = QueueFake(client.app.state.sessionmaker)
    service = _service(client, fake)
    conv = await _conversation(client)
    decision = secretary.Route("hand_on", employee, "The order", (), True)
    handed = await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, decision)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary="All of it is done.", claims=[],
        task=await _task(client, request.task_id), evidence=[],
    )  # fmt: skip
    [message] = await _messages(client, conv)
    assert "is done with" in message.content and "All of it is done." in message.content
    assert "could not finish" not in message.content


# --- "look yourself, do not hand it on" ----------------------------------------------------------

NOT_ON = "the hub hands on what the routing model says, also when the person forbids it"


@pytest.mark.parametrize(
    ("text", "handed"),
    [
        ("Find out why web is slow.", ["admin"]),
        known_fault("Look yourself, do not hand it on: why is web slow?", [], reason=NOT_ON),
        known_fault("Schau selbst nach, gib es nicht weiter: warum ist web langsam?", [],
                    reason=NOT_ON),
    ],
)  # fmt: skip
def test_what_the_person_keeps_in_the_chat_is_not_handed_on(
    client: TestClient,
    world: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    handed: list[str],
) -> None:
    routing_says(client, world[2], **ADMIN_LOOKS)
    fake = queue(client, monkeypatch)

    async def prepare(*_: Any) -> None:
        return None  # no brief: the order goes out as it is

    monkeypatch.setattr(order_brief, "prepare", prepare)
    said(client, new_conv(client, application="chat"), text)
    assert [c["application"] for c in fake.calls if c["application"]] == handed


# --- "where is the button" -----------------------------------------------------------------------

BUTTON = "the chat has no topcoat tools, so the place of a button is told from memory"


@pytest.mark.parametrize(
    ("application", "text"),
    [
        ("admin", "Where is the button to rename a node?"),
        known_fault("chat", "Where is the button to rename a node?", reason=BUTTON),
        known_fault("chat", "Wo ist der Knopf zum Umbenennen eines Nodes?", reason=BUTTON),
    ],
)
def test_the_place_of_a_button_is_read_in_the_guide(
    client: TestClient,
    world: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    application: str,
    text: str,
) -> None:
    client.app.state.settings.self_tool_enabled = True
    routing_says(client, world[2], action="answer", needs="nothing")
    # the model wants to look, so the mark ends as soon as the guide is among the chat's tools
    world[2].tool_call_fn = lambda req: {"what": "where the button is"}
    use_native_model(client, tool("topcoat", "topcoat.guide", topic="all"), finish("Under Nodes."))
    itself = client.app.state.topcoat_self
    real, read = itself.run_tool, []

    async def run_tool(caller: Any, capability: str, tool_input: dict[str, Any]) -> Any:
        read.append(capability)
        return await real(caller, capability, tool_input)

    monkeypatch.setattr(itself, "run_tool", run_tool)
    said(client, new_conv(client, application=application), text)
    assert "topcoat.guide" in read


# --- a status check without any server tool ------------------------------------------------------


@pytest.mark.parametrize(
    ("application", "text"),
    [
        ("admin", "What is the status of vm-docker?"),
        ("admin", "Is everything all right at home?"),
        known_fault("chat", "What is the status of vm-docker?",
                    reason="the chat starts a check itself, and its check has no server tool"),
        known_fault("chat", "Is everything all right at home?",
                    reason="the chat answers the state of the machines from memory"),
    ],
)  # fmt: skip
def test_the_state_of_the_machines_is_read_on_a_machine(
    client: TestClient,
    world: Any,  # noqa: F811
    application: str,
    text: str,
) -> None:
    """Whoever does it (the chat's own check, or Administration on its order): a server tool ran."""
    _, machine, node = world
    routing_says(client, node, action="answer", needs="machines")
    use_native_model(client, tool("vm-docker", "docker.ps"), finish("web runs.", FINDINGS))
    said(client, new_conv(client, application=application), text)
    eventually(lambda: bool(machine.capability_calls), timeout=2)
