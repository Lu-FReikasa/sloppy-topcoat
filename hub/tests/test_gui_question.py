"""Questions about where something is in the interface are answered from the GUI map."""

from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub import gui_question, secretary, tool_loading
from topcoat_hub.chat_engine import answer
from topcoat_hub.chat_tools import check_need


@pytest.mark.parametrize(
    ("text", "yes"),
    [
        ("Wo ist der Knopf, mit dem ich ein neues Sheet anlege?", True),
        ("Wie benenne ich einen Node um?", True),
        ("Wo bestätige ich eine Änderung an einem Sheet?", True),
        ("Where do I change the language of the interface?", True),
        ("Wo finde ich die Einstellungen?", True),
        ("Benenne den Node node-b in node-c um", False),
        ("Wie voll sind die Platten auf node-b?", False),
        ("Wo laufen meine Container?", False),
        ("Welche Sheets habe ich mit Kapo?", False),
        ("Wie ändere ich die Tonart von C nach D auf der Gitarre?", False),
    ],
)
def test_a_question_about_the_interface_is_recognised(text: str, yes: bool) -> None:
    assert gui_question.asks_gui(text) is yes
    if yes:
        assert check_need(text, self_tool=True) == "check"


def test_the_guide_is_there_from_the_first_step() -> None:
    tools: list[dict[str, Any]] = [{"capability": f"sheets.t{i}"} for i in range(20)]
    ask = "Wo ist der Knopf für ein neues Sheet?"
    assert "topcoat" in (tool_loading.initial(ask, tools) or set())
    assert "topcoat" not in (tool_loading.initial("Welche Lieder habe ich?", tools) or set())


def test_it_is_looked_up_and_never_handed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live 2026-12-22: "Wie benenne ich einen Node um?" became an order to Administration with
    two questions, and "where is the button" was answered from the list of sheets."""
    monkeypatch.setattr(answer, "_open_order", lambda _turn: None)
    turn: Any = SimpleNamespace(
        last_user_text="Wie benenne ich einen Node um?",
        looks=True,
        release_asked=False,
        released=[],
    )
    order = secretary.Route("hand_on", to="admin", topic="Rename a node")
    for decision in (order, None):
        got = answer._settled_route(turn, decision)
        assert got is not None and got.looks and not got.hands_on
    assert "topcoat.guide" in answer._focus_notes(turn)


def test_an_order_without_a_task_takes_the_words_of_the_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(answer, "_open_order", lambda _turn: None)
    turn: Any = SimpleNamespace(last_user_text="What is the status of vm-docker?")
    got = answer._settled_route(turn, secretary.Route("hand_on", to="admin"))
    assert got is not None and got.hands_on and got.topic == "What is the status of vm-docker?"
    # unless the person keeps it in the chat
    turn.last_user_text = "Look yourself, do not hand it on: what is the status of vm-docker?"
    got = answer._settled_route(turn, secretary.Route("hand_on", to="admin"))
    assert got is not None and got.looks
