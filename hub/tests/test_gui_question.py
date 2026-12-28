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
        ("Wo kann ich die Stimme ändern?", True),
        ("Wo stelle ich die Stimme um?", True),
        ("Wo kann ich eine Persona bearbeiten und ihr eine eigene Stimme geben?", True),
        ("Wo kann ich an der Akte Optane weiterarbeiten?", False),
        ("Wie kann ich mit zwei Nodes gleichzeitig arbeiten?", False),
        ("Wie kann ich meine Stimme beim Singen ändern?", False),
        ("Wo kann ich in Audacity die Stimme leiser stellen?", False),
        # a setting of something else, and a "where" about something else
        ("Ich habe in den Einstellungen der NAS etwas geändert. Wo sehe ich die Logs?", False),
        ("Lies die Einstellung in der compose-Datei und sag mir, wo das Volume liegt", False),
        ("My printer settings are wrong. Where is the manual?", False),
        ("Welche Option hat das Sheet, und wo steht der Refrain?", False),
        ("Welche Einstellungen hat der Node, und wo finde ich die Konfigurationsdatei?", False),
        ("Which settings does the node use, and where can I find the config file?", False),
        ("Gibt es eine Option, die Stimme zu ändern, und wo finde ich sie?", True),
        ("In the settings, can I pick another voice, and where do I find the option?", True),
        # heard by the live voice: one breath, no clean question
        ("Kann ich in den Einstellungen auch eine andere Stimme einstellen, und wo genau?", True),
        (
            "Mir scheint die Option für den Voice Chat zu fehlen, sag mir wo ich dafür hin muss",
            True,
        ),
        ("Benenne den Node node-b in node-c um", False),
        ("Wie voll sind die Platten auf node-b?", False),
        ("Wo laufen meine Container?", False),
        ("Welche Sheets habe ich mit Kapo?", False),
        ("Wie ändere ich die Tonart von C nach D auf der Gitarre?", False),
        ("Wie kann ich einen Node umbenennen?", True),
        ("Wo sehe ich meine Freigaben?", True),
        ("Wo finde ich das Handbuch?", True),
        ("Where do I find the handbook?", True),
        ("Wo ist der Reiter Docker?", True),
        ("Where is the button for a new sheet?", True),
        # the same words about the person's things, another program, code or the world outside
        ("Wo finde ich das Sheet Wonderwall?", False),
        ("Wo habe ich zuletzt an der Akte Optane gearbeitet?", False),
        ("Wo kaufe ich Karten für das Konzert?", False),
        ("Wo liegen die Einstellungen von Plex auf node-b?", False),
        ("Wo ist der Schalter für das Licht im Flur?", False),
        ("Where can I find the tabs for Wonderwall?", False),
        ("Where do I see the memory usage of node-b?", False),
        ("Where is the save button rendered in the code?", False),
        ("How do I delete a node in a linked list?", False),
        ("How do I change the theme in VS Code?", False),
    ],
)
def test_a_question_about_the_interface_is_recognised(text: str, yes: bool) -> None:
    assert gui_question.asks_gui(text) is yes
    if yes:
        assert check_need(text, self_tool=True) == "check"


@pytest.mark.parametrize(
    ("text", "yes"),
    [
        ("Topcoat, welche Nodes sind gerade online?", True),
        ("Welche Modelle sind gerade geladen?", True),
        ("Wie viele Nodes sind verbunden?", True),
        ("Sind alle Nodes erreichbar?", True),
        ("Which models are loaded right now?", True),
        ("Are all my nodes up?", True),
        ("Which of my nodes are online?", True),
        ("Sag mir bitte, welche Nodes nicht online sind", True),
        ("Welches Modell ist auf node-b geladen?", True),
        ("Welche Modelle sind verfügbar?", True),
        ("Ist der Node wieder online?", True),
        ("Is node-b on?", True),
        ("Is the model loaded?", True),
        # as people say it in a spoken talk
        ("ähm sag mal welche Nodes sind gerade an", True),
        ("Kannst du mir sagen, welche Nodes gerade online sind?", True),
        ("Can you tell me which nodes are online?", True),
        ("Please tell me which nodes are online", True),
        # a reason, the past, a wish, an order or another thing
        ("Welche Nodes sind gerade verbunden? Nenne nur die Namen.", True),
        ("Welche Nodes sind online, nenn mir bitte die Namen", True),
        ("Wie viele Nodes sind online und wie heißen sie?", True),
        ("Wie viele Modelle sind geladen, und welche?", True),
        ("Which nodes are connected? Just the names.", True),
        ("How many nodes are online and what are they called?", True),
        ("Welche Nodes sind pausiert?", True),
        ("Which nodes are paused?", True),
        ("Welche Nodes sind online? Nenne nur die Namen und wecke den Rest.", False),
        ("Welche Nodes sind online und welche Container laufen dort?", False),
        ("Warum ist ein Node offline?", False),
        ("Welche Nodes waren gestern offline?", False),
        ("Welches Modell soll ich laden, wenn node-b online ist?", False),
        ("Lade das Modell auf node-b", False),
        ("Welche Container laufen auf node-b?", False),
        ("Which 3D printer models are good?", False),
        ("Welche Modelle sind in Excel verfügbar?", False),
        # more than the one look: an order, a second question, another place, another meaning
        ("Welche Nodes sind offline? Wecke sie auf.", False),
        ("Which nodes are not connected and restart them", False),
        ("Welche Nodes sind online und wie voll sind ihre Platten?", False),
        ("Which nodes have Docker running?", False),
        ("Which nodes are running an old version?", False),
        ("Which nodes are up to date?", False),
        ("Which models are available on Hugging Face?", False),
        ("Which iPhone models are available?", False),
        ("Which model is running out of memory?", False),
        ("Welche Knoten sind im Graphen aktiv?", False),
        ("Sind alle Nodes online? Wenn nicht, wecke sie.", False),
        ("Sind alle Nodes an, sonst mach sie an", False),
        ("welche Nodes sind aus mach sie an", False),
        ("which nodes are offline wake them up", False),
        ("Kannst du mir sagen, welche Nodes offline sind, und sie wecken?", False),
        ("Ok, mach das. Welche Nodes sind online?", False),
        ("Ja bitte, welche Nodes sind offline", False),
        # a yes to "Soll ich sie wecken?" with the question behind it
        ("Ok, und welche Nodes sind online?", False),
        ("Bitte. Welche Nodes sind online?", False),
        # a service or a runtime with "node" in its name, a model the talk was about
        ("Ist node-red erreichbar?", False),
        ("Is node-exporter running?", False),
        ("Is node running?", False),
        ("Ist das Modell verfügbar?", False),
        ("Is the model still available?", False),
    ],
)
def test_a_question_about_what_is_up_is_answered_from_the_hub(
    text: str, yes: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live 2026-12-23: which nodes are online became an order that ran for two minutes."""
    assert gui_question.asks_state(text) is yes
    if not yes:
        return
    monkeypatch.setattr(answer, "_open_order", lambda _turn: None)
    tools: list[dict[str, Any]] = [{"capability": f"sheets.t{i}"} for i in range(20)]
    assert check_need(text, self_tool=True) == "check"
    assert "topcoat" in (tool_loading.initial(text, tools) or set())
    turn: Any = SimpleNamespace(
        last_user_text=text, looks=True, release_asked=False, released=[], spoken=False, scope=None
    )
    got = answer._settled_route(turn, secretary.Route("hand_on", to="admin", topic="List nodes"))
    assert got is not None and got.looks and not got.hands_on
    assert "topcoat.state" in answer._focus_notes(turn)


def test_an_order_beside_the_question_stays_an_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """The look only reads: "wake them" must reach Administration, not be dropped."""
    monkeypatch.setattr(answer, "_open_order", lambda _turn: None)
    text = "Welche Nodes sind offline? Wecke sie auf."
    turn: Any = SimpleNamespace(
        last_user_text=text, looks=False, release_asked=False, released=[], scope=None, spoken=False
    )
    order = secretary.Route("hand_on", to="admin", topic="Wake the nodes", changes=True)
    assert answer._settled_route(turn, order) == order
    assert "topcoat.state" not in answer._focus_notes(turn)


@pytest.mark.parametrize(
    ("text", "order"),
    [
        ("Prüfe die Backups, und wo kann ich die Stimme ändern?", True),
        ("Wo kann ich die Stimme ändern? Und prüf bitte die Backups auf node-b.", True),
        ("Wake node-b. Where can I change the voice?", True),
        ("Prüfe, wie voll node-b ist, und wo kann ich die Stimme ändern?", True),
        ("Please check the disks on node-b, and where do I open the approvals?", True),
        ("Wo kann ich die Stimme ändern?", False),
        ("Schau mal, wo ich die Stimme ändern kann, wo ist der Knopf?", False),
        ("Ich habe eine Frage. Wie benenne ich einen Node um?", False),
        ("Wie benenne ich einen Node um, und lösche ich ihn dort auch?", False),
        ("Sag mir bitte, wo der Reiter Docker ist", False),
    ],
)
def test_an_order_beside_a_question_about_the_interface_is_not_dropped(
    text: str, order: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(answer, "_open_order", lambda _turn: None)
    assert gui_question.asks_gui(text)
    turn: Any = SimpleNamespace(last_user_text=text)
    route = secretary.Route("hand_on", to="admin", topic="Check the backups")
    got = answer._settled_route(turn, route)
    assert got is not None and got.hands_on is order and got.looks is not order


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
        spoken=False,
        scope={"groups": ["topcoat", "notes"]},
    )
    order = secretary.Route("hand_on", to="admin", topic="Rename a node")
    for decision in (order, None):
        got = answer._settled_route(turn, decision)
        assert got is not None and got.looks and not got.hands_on
    assert "topcoat.guide" in answer._focus_notes(turn)
    # an employee the person names gets the question; Development has no guide to call
    turn.last_user_text = "Frag die Verwaltung, wo der Reiter Docker ist."
    got = answer._settled_route(turn, order)
    assert got is not None and got.hands_on
    turn.last_user_text = "Where is the button for a new sheet?"
    turn.scope = {"groups": ["workshop", "github"]}
    assert "topcoat.guide" not in answer._focus_notes(turn)


def test_an_order_without_a_task_takes_the_words_of_the_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(answer, "_open_order", lambda _turn: None)
    turn: Any = SimpleNamespace(last_user_text="What is the status of vm-docker?")
    got = answer._settled_route(turn, secretary.Route("hand_on", to="admin"))
    assert got is not None and got.hands_on and got.topic == "What is the status of vm-docker?"
    # unless the person keeps it in the chat
    turn.last_user_text = "Look yourself, do not hand it on: what is the status of vm-docker?"
    for said in (secretary.Route("hand_on", to="admin"), secretary.Route("answer")):
        got = answer._settled_route(turn, said)
        assert got is not None and got.looks  # "look yourself" is never told from memory either


def test_the_person_keeps_a_question_whatever_was_decided(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    turn: Any = SimpleNamespace(last_user_text="")

    def settled(text: str, decision: secretary.Route | None) -> secretary.Route:
        turn.last_user_text = text
        got = answer._settled_route(turn, decision)
        assert got is not None
        return got

    to_admin = secretary.Route("hand_on", to="admin", topic="web")
    monkeypatch.setattr(answer, "_open_order", lambda _turn: None)
    # the employee named is the one it is not to go to
    not_admin = "Gib das nicht an die Verwaltung weiter: warum ist web langsam?"
    assert settled(not_admin, to_admin).looks
    assert settled(not_admin, secretary.Route("answer")).looks
    # a change is prepared by the chat, a look would only read
    change = secretary.Route("answer", changes=True)
    assert settled("Mach das selbst, gib es nicht weiter", change) == change
    # told not to do it itself
    assert settled("Schau nicht selbst nach, gib es an die Verwaltung", to_admin).hands_on
    # the answer to the hub's questions about an order
    order = SimpleNamespace(to="admin", said="Why is web slow?", questions=("Which host?",))
    monkeypatch.setattr(answer, "_open_order", lambda _turn: order)
    assert settled("Gib es nicht weiter, schau selbst nach", None).looks
    assert settled("Bitte selbst herausfinden", None).hands_on  # the employee goes on
