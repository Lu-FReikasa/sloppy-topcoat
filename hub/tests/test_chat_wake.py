""" "Weck node-b" in the chat wakes the machine (live 2026-12-20: the hub only said it is not
connected)."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.test_offline_node import _ask, _said
from tests.test_wake import FakeWake, _offline_node
from topcoat_hub.chat_engine import wake
from topcoat_hub.chat_tools import asks_to_wake, delegated_to, keeps_it_here


@pytest.mark.parametrize(
    ("text", "yes"),
    [
        ("kannst du node-b für mich wecken?", True),
        ("Weck bitte node-b", True),
        ("bitte wecke node-a und node-b", True),
        ("Wake node-b", True),
        ("could you wake node-b please?", True),
        ("Wann wurde node-b geweckt?", False),
        ("Warum weckst du node-b nachts?", False),
        ("node-b läuft nicht, was ist los?", False),
        ("Kannst du node-b eigentlich aufwecken?", True),
        # the packet goes out without a click: a question about waking, a "not" or a later time
        # sends nothing
        ("Kannst du mir sagen, wie ich node-b wecken kann?", False),
        ("Can you tell me how to wake node-b?", False),
        ("Could you check why wake on LAN fails on node-b?", False),
        ("Wake-on-LAN for node-b does not work", False),
        ("Weck node-b nicht", False),
        ("Kannst du node-b bitte nicht mehr wecken?", False),
        ("Weck node-b morgen um 7", False),
        ("Wake node-b in an hour", False),
        ("Weck node-b. " + "Und dann noch etwas anderes. " * 10, False),
    ],
)
def test_the_command_to_wake(text: str, yes: bool) -> None:
    assert asks_to_wake(text) is yes


def test_the_employee_a_person_names() -> None:
    titles = {"admin": ["Administration", "Verwaltung"], "research": ["Research", "Recherche"]}
    assert delegated_to("Bitte lasse die Verwaltung einmal nachsehen.", titles) == "admin"
    assert delegated_to("Gib das bitte an die Recherche weiter", titles) == "research"
    assert delegated_to("Die Verwaltung soll das prüfen.", titles) == "admin"
    assert delegated_to("Was macht die Verwaltung?", titles) is None
    assert delegated_to("Lass die Verwaltung schauen und frag die Recherche.", titles) is None
    assert delegated_to("Can you ask Research to look at this?", titles) == "research"
    for text in (  # the name is a plain word here, or nobody is told anything
        "I have research to do on NAS drives",
        "Do you have research about solar panels?",
        "Ich frage die Verwaltung morgen selbst",
        "Die Recherche soll kurz sein",
        "Research should be short",
    ):
        assert delegated_to(text, titles) is None, text


def test_waking_by_word_sends_the_signal_and_says_when_it_does_not_come_back(
    client: TestClient,
    connect,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sender = FakeWake()
    client.app.state.wake = sender
    node_id = _offline_node(client, connect)
    monkeypatch.setattr(wake, "WAKE_WAIT_SECONDS", 1.0)
    monkeypatch.setattr(wake, "WAKE_POLL_SECONDS", 0.05)
    events, _ = _ask(client, "kannst du node-a für mich wecken?")
    said = _said(events)
    assert sender.sent == [("02:00:00:00:00:01", "255.255.255.255", 9)]
    assert "Ich wecke node-a" in said and "noch nicht gemeldet" in said
    assert "Versuch es noch einmal" not in said

    # it comes back while the chat waits
    async def back(*_: object) -> str:
        monkeypatch.setattr(client.app.state.sessions, "is_connected", lambda n: str(n) == node_id)
        return ""

    monkeypatch.setattr(wake, "_send", back)
    events, _ = _ask(client, "kannst du node-a für mich wecken?")
    assert "node-a ist wach und verbunden" in _said(events)
    # and a machine that already runs is said so, nothing is sent
    events, _ = _ask(client, "kannst du node-a für mich wecken?")
    assert "läuft schon" in _said(events)
    assert len(sender.sent) == 1


def test_only_an_administrator_wakes_by_word(client: TestClient) -> None:
    from types import SimpleNamespace

    turn = SimpleNamespace(
        continues=None, new_user_message=object(), from_hub=False, last_user_text="Weck node-a"
    )
    user = SimpleNamespace(is_admin=False, id=str(uuid.uuid4()))
    found = client.portal.call(wake.asked, None, user, turn)
    assert found is None


@pytest.mark.parametrize(
    ("text", "keeps"),
    [
        ("Schau selbst nach, gib es nicht weiter: warum ist web langsam?", True),
        ("Look yourself, do not hand it on: why is web slow?", True),
        ("Kannst du das Sheet lesen, ohne es weiterzugeben?", True),
        ("Lies dir das Sheet bitte selbst durch", True),
        ("Ich habe dich gebeten, das nicht weitergeben zu lassen", True),
        ("Don't pass this to Research", True),
        ("Lass die Verwaltung nachsehen, warum web langsam ist", False),
        ("Gib das bitte an die Recherche weiter", False),
        ("Prüf mal, ob der Server selbst neu startet", False),
        ("Warum startet web von selbst neu?", False),
        ("Die offenen Fragen soll die Entwicklung selbst klären.", False),
    ],
)
def test_what_the_person_keeps_in_the_chat(text: str, keeps: bool) -> None:
    assert keeps_it_here(text) is keeps
