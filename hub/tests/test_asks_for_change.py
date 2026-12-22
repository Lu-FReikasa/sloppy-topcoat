"""A request to change Topcoat's own data stays in the chat, which prepares it as a card, instead of
being handed on to an employee that only reads (issue 2.69, live 2026-12-19)."""

import pytest

from topcoat_hub.chat_tools import asks_for_change


@pytest.mark.parametrize(
    "text",
    [
        "Füge in meiner Akte „Garten“ die Aufgabe „Rasen mähen“ hinzu",
        "Setz im Sheet „Lied“ den Kapodaster auf 2.",
        "bitte leg eine Erinnerung für morgen an",
        "Kannst du die Notiz zum Router löschen?",
        "Please add a task to the project Garden",
        "Trag den Termin beim Zahnarzt in die Liste ein",
        # a long wish says what to do first, then why (live 2026-12-20, 630 characters)
        'Bitte lege in der Akte "Garten" unter 1 "Themes" einen neuen Punkt 1.9 dafür an.\n'
        + "Die Entwicklung soll das später an passenden Stellen erweitern. " * 12,
    ],
)
def test_a_change_of_topcoat_data_is_recognised(text: str) -> None:
    assert asks_for_change(text)


@pytest.mark.parametrize(
    "text",
    [
        "Recherchiere, welche NAS es gibt",
        "Wie viel RAM hat node-nvidia?",
        "Fasse die Akte Garten zusammen",
        "Setz dich mit dem Problem auseinander",  # a change verb, but nothing of Topcoat's
        "Kannst du mir die Aufgaben der Akte Garten zeigen?",
        # over 600 characters, and the first sentence asks for no change
        "Ich denke über den Garten nach. " + "Setz die Liste fort. " * 40,
        "",
    ],
)
def test_reading_and_research_are_not_a_change(text: str) -> None:
    assert not asks_for_change(text)
