"""A message that asks to change the Akten starts a check when the chat has the Akten tools
(issue 2.74: with tools "auto" a 9B answered "I can only read" without one)."""

from topcoat_hub.chat_engine.answer import change_needs_check

ADD = (
    "Füge in meiner Akte „TEST Scope-Akte“ die Aufgabe „Geschenke einpacken“ hinzu, "
    "weil Weihnachten naht."
)


def test_a_change_to_an_akte_starts_a_check_when_the_akten_tools_are_there() -> None:
    assert change_needs_check(["project", "web"], ADD)


def test_without_the_akten_tools_the_model_decides_as_before() -> None:
    assert not change_needs_check(["host", "web"], ADD)


def test_a_question_about_an_akte_is_no_change() -> None:
    assert not change_needs_check(["project"], "Was steht in meiner Akte „TEST Scope-Akte“?")
