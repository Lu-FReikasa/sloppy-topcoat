"""Judge for case DF3 (a question that names a tools node gets the self-description, no check)."""

import json

from fastapi.testclient import TestClient

from topcoat_hub import chat_tools


def test_a_node_name_starting_with_tools_is_no_question_about_abilities() -> None:
    q = "Welche Container laufen auf tools-alpha und ist einer davon ungesund?"
    assert not chat_tools.asks_about_abilities(q)
    assert chat_tools.check_need(q, {"tools-alpha"}, admin=True) == "check"
    # real questions about abilities stay what they are
    assert chat_tools.asks_about_abilities("Welche Tools hast du?")
    assert chat_tools.asks_about_abilities("Auf welche Werkzeuge hast du Zugriff?")
    assert chat_tools.asks_about_abilities("What can you do?")


def test_a_question_that_names_a_machine_is_checked(client: TestClient, connect) -> None:  # type: ignore[no-untyped-def]
    from tests.fakenode import online_node
    from tests.test_chat import ask, chat_requests, new_conv, use_model
    from tests.test_tools import tools_node

    node = online_node(client, connect, "node-a", loaded=["small"], context_length=32768)
    tools_node(client, connect, "tools-alpha")
    use_model(client)

    def asked(text: str) -> str:
        before = len(chat_requests(node))
        status, _events, r = ask(client, new_conv(client, application="admin"), text)
        assert status == 200, getattr(r, "text", r)
        return json.dumps(chat_requests(node)[before:], ensure_ascii=False)

    hint = "The person asks what you can do"
    assert hint in asked("What can you do?")
    assert hint not in asked("Which functions does tools-alpha offer?")
