"""An answer says "created" only when it was (waiting_claims.py), by tables in both languages."""

import time

import pytest

from topcoat_hub.waiting_claims import OPEN, SURE, claimed, corrected, still_waits

DE = "Vorbereitet, aber noch nicht ausgeführt: die Änderung wartet auf deinen Klick auf der Karte."
EN = "Prepared, not done yet: the change waits for your click on the card."


@pytest.mark.parametrize(
    "sentence",
    [
        "Ich habe das Lied „Wish You Were Here“ angelegt.",
        "Das Lied wurde angelegt.",
        "Das Lied ist jetzt angelegt und liegt in deinen Sheets.",
        "Ich habe die Aufgabe 3.1.1 auf dropped gesetzt, wie gewünscht.",
        "Erledigt!",
        "Done.",
        "Saved: capo 3",
        "I created the song for you.",
        "I've added the second verse.",
        "The song has been created.",
        "Your song is now in your sheets.",
        "Three lines removed.",
        "Created the page “Backup”.",
        "Drei Zeilen entfernt.",
        "Removed the text.",
        "Ich habe das Lied angelegt, die Karte wartet auf deinen Klick.",
        "Ja, das Lied ist bereits angelegt.",
        "Ich habe folgende Aufgaben angelegt:",
        "Die neue Akte steht jetzt unter Haushalt.",
        "Okay, habe ich gespeichert.",
        "All of it is done, the song was saved!",
        "Habe das Lied angelegt.",
        "Fertig!",
        "It's done.",
        "Yes, it\u2019s saved.",
        "Ja, das Lied ist in deinen Sheets.",
        "Yes, it is there now.",
        "Das Lied ist drin.",
        "The task exists now.",
        "I made the changes you asked for.",
        "The changes have been made.",
        "Added Clean fans to the project.",
        "Task added to the project.",
        "**Created:** the song",
        # an offer behind it takes nothing back, and a title may hold any word
        "Das Lied wurde angelegt, wenn du willst, kann ich noch eine Strophe ergänzen.",
        "Ich habe das Lied angelegt; möchtest du noch etwas ändern?",
        "The task has been added, let me know if you need anything else.",
        "I created the song “If I Fell”.",
        "Ich habe das Lied „Wenn du gehst“ angelegt.",
        # put on a list, not a list written in the chat
        "Ich habe das Lied zur Liste hinzugefügt.",
        "I've added the song to your list.",
    ],
)
def test_a_sentence_that_reports_a_change_is_a_claim(sentence: str) -> None:
    assert claimed(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "Ich habe eine Karte dafür erstellt.",
        "Die Karte ist angelegt.",
        "Sobald du klickst, ist das Lied angelegt.",
        "Das Lied ist noch nicht gespeichert.",
        "Es wurde nichts geändert.",
        "Ich habe dir eine Liste der Lieder erstellt:",
        "Wird das Lied gespeichert?",
        "Der Vorschlag wurde erstellt und wartet auf dich.",
        "I prepared the change; it waits for your click.",
        "Nothing was saved yet.",
        "The card is created below.",
        "Once you click, the song is saved.",
        "Du kannst Lieder selbst anlegen.",
        "Das Lied hat drei Strophen und steht in G-Dur.",
        "Ich kann das Lied für dich anlegen.",
        "Set the capo to 3.",
        "The change will be saved after your click.",
        "I set out the options below.",
        "Fertig bin ich damit noch nicht.",
        "How a sheet is saved",
        "I haven't created it.",
        "Mit einem Klick wird es gespeichert.",
        "Ich habe gesehen, dass die Datei gestern erstellt wurde.",
        "Wie du das Lied speicherst: öffne es.",
        "Ich habe im Log nachgesehen, was geändert wurde.",
        "Ich habe dir einen Entwurf erstellt.",
        "Der Container läuft seit gestern.",
        "Bestätige die Karte, dann ist das Lied angelegt.",
        "Nach der Bestätigung ist das Lied gespeichert.",
        "Confirm below and it's created.",
        "After confirmation the song is saved in your sheets.",
        "Ich habe die Änderung zum Bestätigen angelegt.",
        "Ich habe meine Antwort korrigiert.",
        "I've updated my answer.",
        "I moved on to the logs.",
        "Nein, das Lied wurde noch nicht angelegt.",
        "Gelöschte Lieder liegen im Papierkorb.",
    ],
)
def test_other_sentences_with_the_same_words_are_none(sentence: str) -> None:
    assert claimed(sentence) == ""


def test_who_did_it_is_only_sure_when_the_assistant_says_so() -> None:
    assert claimed("Ich habe das Lied angelegt.") == SURE
    assert claimed("The song has been created.") == OPEN


def test_the_claim_of_a_waiting_change_is_replaced_once_and_the_rest_stays() -> None:
    text = "Alles klar.\n\n- Ich habe das Lied angelegt. Es steht in G. Das Lied ist gespeichert."
    assert corrected("de", text, 1, own=True, only=True) == (
        f"Alles klar.\n\n- {DE} Es steht in G.",
        False,
    )
    assert corrected("en", "I created the song.", 1, own=True, only=True) == (EN, False)


def test_a_heading_keeps_its_list() -> None:
    text = "Ich habe folgende Aufgaben angelegt:\n- A\n- B"
    told, _ = corrected("de", text, 2, own=True, only=True)
    assert told == (
        "Vorbereitet, aber noch nicht ausgeführt (2 Änderungen warten auf deinen Klick):\n- A\n- B"
    )


def test_a_quote_and_a_code_block_are_not_the_assistants_words() -> None:
    text = "> Ich habe das Lied angelegt.\n\n```\nI created the song.\n```"
    assert corrected("de", text, 1, own=True, only=True) == (text, False)


def test_nothing_changes_when_no_card_waits() -> None:
    assert corrected("en", "I created the song.", 0, own=True, only=True) == (
        "I created the song.",
        False,
    )


def test_a_sentence_that_may_mean_another_change_keeps_its_words() -> None:
    """A change was made in the conversation, or a card is about a machine: "it is saved" may be
    true, so the hub adds what still waits."""
    for text in ("Yes, the song is saved.", "I created the song."):
        assert corrected("en", text, 1, own=False, only=False) == (text, True)
    earlier = "The sheet was created yesterday."
    assert corrected("en", earlier, 1, own=False, only=True) == (earlier, True)
    assert "One change still waits for your click" in still_waits("en", 1)
    assert "2 Änderungen warten noch auf deinen Klick" in still_waits("de", 2)


def test_a_state_no_card_in_the_hub_can_be_about_keeps_its_words() -> None:
    for text in (
        "The backup is stored on the NAS.",
        "Der Container web wurde neu gestartet.",
        "Das Lied wurde 1975 veröffentlicht.",
    ):
        assert corrected("en", text, 1, own=True, only=True) == (text, True)
    # "it" is what the person asked about
    said = "Yes, it is saved."
    kept = corrected("en", said, 1, own=False, only=True, asked="Is my backup saved?")
    assert kept == (said, True)
    told = corrected("en", said, 1, own=False, only=True, asked="Is the song saved?")
    assert told == (EN, False)


def test_a_table_and_bold_words_stay_whole() -> None:
    row = "| X | The song was created. |"
    told, _ = corrected("en", f"| Song | State |\n|---|---|\n{row}", 1, own=True, only=True)
    assert told == f"| Song | State |\n|---|---|\n| X | {EN} |"
    bold = "**I created the song. It is in G.**"
    assert corrected("en", bold, 1, own=True, only=True)[0] == f"{EN} It is in G."


def test_a_long_text_does_not_hold_the_hub() -> None:
    started = time.monotonic()
    for text in (
        "Ich habe " * 20_000,
        "was " * 30_000,
        "a, " * 30_000,
        "I set " * 20_000,
        '"' * 60_000,
        "| " * 60_000,
    ):
        corrected("de", text, 1, own=True, only=True)
    assert time.monotonic() - started < 2
