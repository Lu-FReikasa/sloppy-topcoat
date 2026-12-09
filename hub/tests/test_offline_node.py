"""#844: a node the hub knows but that is not connected (yet) is said so in one plain line,
instead of a check that silently runs on another machine."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually
from tests.test_folder_releases import FOLDER, _finish_with_release, windows  # noqa: F401
from topcoat_hub import chat_tools

# --- the pure parts ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("Wie ist der Stand von node-amd?", ["node-amd"]),
        ("what does NODE-AMD do right now", ["node-amd"]),
        ("check the logs on alpha", ["tools-alpha"]),  # by the last part of its name
        # a connected node's whole name does not also name an offline one by its last part
        ("check the logs on node-alpha", []),
        ("check node-alpha and tools-alpha", ["tools-alpha"]),
        ("Hallo, wie geht's?", []),
    ],
)
def test_the_offline_nodes_a_message_names(text: str, named: list[str]) -> None:
    connected = ["node-alpha", "node-a"]
    assert chat_tools.named_offline(text, connected, ["node-amd", "tools-alpha"]) == named


def test_the_line_names_the_nodes_in_the_persons_language() -> None:
    en = chat_tools.offline_line("en", ["node-amd"])
    assert en == "node-amd is not connected right now. Try again when it is back."
    assert "node-amd and node-b are not connected" in chat_tools.offline_line(
        "en", ["node-amd", "node-b"]
    )
    assert chat_tools.offline_line("de", ["node-amd"]).startswith(
        "node-amd ist gerade nicht verbunden."
    )
    release = chat_tools.offline_line("en", ["node-amd"], release=True)
    assert "release card needs node-amd" in release and "it is not connected" in release
    assert "brauche ich node-amd oder node-b" in chat_tools.offline_line(
        "de", ["node-amd", "node-b"], release=True
    )


# --- with a hub ------------------------------------------------------------------------------


def _gone(client: TestClient, windows: Any) -> None:  # noqa: F811
    """The release node drops its session (a hub restart before it is back)."""
    import uuid

    node_id, node = windows
    node.close()

    def offline() -> None:
        assert client.app.state.sessions.get(uuid.UUID(node_id)) is None

    eventually(offline)


def _ask(client: TestClient, content: str, tools: str = "auto") -> tuple[list, str]:
    from tests.test_chat import new_conv, sse_events

    conv = new_conv(client)
    r = client.post(
        f"/api/conversations/{conv}/messages",
        headers=AUTH,
        json={"content": content, "tools": tools},
    )
    assert r.status_code == 200, r.text
    return sse_events(r.text), conv


def _said(events: list) -> str:
    return "".join(d.get("text", "") for e, d in events if e == "delta")


def test_a_release_card_for_a_node_not_back_yet_gets_the_line_and_no_check(
    client: TestClient,
    windows: Any,  # noqa: F811
    connect: Any,
) -> None:
    from tests.fakenode import online_node
    from tests.test_agent import use
    from tests.test_chat import chat_requests, use_model

    tools = online_node(client, connect, "tools-b", loaded=["small"])
    use_model(client)
    model = use(client, _finish_with_release(FOLDER))
    _gone(client, windows)
    events, conv = _ask(client, "bitte gib mir die Freigabekarte für C:\\TopcoatTest\\logs")
    kinds = [e for e, _ in events]
    assert "tools_start" not in kinds, kinds
    said = _said(events)
    assert "node-amd" in said and "nicht verbunden" in said, said
    assert model.calls == []  # no check, no planner
    assert chat_requests(tools) == []  # and no plain answer of the model either
    msgs = client.get(f"/api/conversations/{conv}", headers=AUTH).json()["messages"]
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["content"] == said
    assert msgs[-1]["status"] == "complete"


def test_a_named_node_that_is_not_connected_gets_the_line(
    client: TestClient,
    windows: Any,  # noqa: F811
    connect: Any,
) -> None:
    from tests.fakenode import online_node
    from tests.test_agent import use
    from tests.test_chat import use_model

    online_node(client, connect, "tools-b", loaded=["small"])
    use_model(client)
    model = use(client, _finish_with_release(FOLDER))
    _gone(client, windows)
    events, _ = _ask(client, "What is the state of node-amd?")
    assert "tools_start" not in [e for e, _ in events]
    assert _said(events) == "node-amd is not connected right now. Try again when it is back."
    assert model.calls == []


def test_a_connected_node_still_gets_its_check(
    client: TestClient,
    windows: Any,  # noqa: F811
    connect: Any,
) -> None:
    # the same ask while node-amd is connected: the check runs and proposes the card (D137)
    from tests.fakenode import online_node
    from tests.test_agent import use
    from tests.test_chat import use_model

    online_node(client, connect, "tools-b", loaded=["small"])
    use_model(client)
    use(client, _finish_with_release(FOLDER))
    events, _ = _ask(client, "bitte gib mir die Freigabekarte für D:\\Games\\Foo\\logs")
    assert any(e == "tools_start" for e, _ in events), [e for e, _ in events]
    assert "nicht verbunden" not in _said(events)


def test_checks_switched_off_leave_the_turn_alone(
    client: TestClient,
    windows: Any,  # noqa: F811
    connect: Any,
) -> None:
    from tests.fakenode import online_node
    from tests.test_chat import use_model

    online_node(client, connect, "tools-b", loaded=["small"])
    use_model(client)
    _gone(client, windows)
    events, _ = _ask(client, "What is the state of node-amd?", tools="off")
    assert "not connected right now" not in _said(events)
