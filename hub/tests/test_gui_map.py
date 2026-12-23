"""``topcoat.guide`` answers from the GUI map (gui_map.py, proto/ui/gui-map.json): where something
is, whether a button of a name exists, and that a name the GUI does not have is not found."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from topcoat_hub import gui_map, topcoat_self
from topcoat_hub.config import Settings
from topcoat_hub.gui_map import GuiMap
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.tools import Caller
from topcoat_hub.ui.seeds import BUILTIN_TEMPLATES

GUI = gui_map.load(topcoat_self.PROTO_ROOT)


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"self_tool_enabled": True})


def ask(question: str) -> dict[str, Any]:
    return topcoat_self.guide_question(question, GUI)


def check(label: str) -> dict[str, Any]:
    return topcoat_self.guide_label(label, GUI)


def labels(answer: dict[str, Any]) -> list[str]:
    return [
        p["label"]["en"] if isinstance(p["label"], dict) else p["label"] for p in answer["places"]
    ]


@pytest.mark.parametrize(
    "question",
    [
        "Where do I confirm a sheet change?",
        "how do I approve the proposal",
        "Wo bestätige ich eine Änderung an einem Sheet?",
        "wo kann ich den Vorschlag annehmen",
    ],
)
def test_a_change_is_confirmed_on_its_card_in_the_chat(question: str) -> None:
    first = ask(question)["places"][0]
    assert first["label"] == {"en": "Run", "de": "Ausführen"}
    assert first["where"] == "Start > Chat"
    assert first["link"] == "#/v/chat"


@pytest.mark.parametrize(
    ("question", "label", "link"),
    [
        ("how do I rename a node", "Rename", "#/v/overview"),
        ("Wo kann ich eine Node umbenennen?", "Rename", "#/v/overview"),
        (
            "where can I change the temperature",
            "System prompt and temperature",
            "#/v/settings/assistant",
        ),
        ("wo stelle ich die Sprache um", "Language", "#/v/settings/general"),
        ("How do I add a node?", "Add node", "#/v/overview"),
        ("create an API key", "Create key", "#/v/settings/access"),
        ("Songs drucken", "Print these songs or save them as a PDF …", "#/v/sheets"),
        ("agent_max_turns", "agent_max_turns", "#/v/settings/parameters"),
    ],
)
def test_a_question_finds_the_control_with_its_link(question: str, label: str, link: str) -> None:
    answer = ask(question)
    assert (label, link) in [
        (name, p.get("link")) for name, p in zip(labels(answer), answer["places"], strict=True)
    ]


def test_a_parameter_comes_with_what_it_does() -> None:
    place = check("agent_max_turns")["places"][0]
    assert place["kind"] == "parameter" and place["does"] == "Model turns one check may take."
    assert place["admins_only"] is True


def test_a_name_the_gui_does_not_have_is_not_found() -> None:
    answer = check("Confirm sheet change")
    assert answer["found"] is False and "not found" in answer["note"]
    assert "places" not in answer and len(answer["similar"]) <= 3
    assert ask("xyzzy plugh")["found"] is False


def test_a_name_is_found_in_both_languages_and_with_its_count_filled_in() -> None:
    assert check("Ausführen")["places"] == check("run")["places"]
    assert "Apply all (…)" in labels(check("Apply all (3)"))
    chat = check("Chat")
    assert chat["places"][0]["kind"] == "view" and "Tools / Werkzeuge" in chat["controls"]


def test_a_label_with_the_assistants_name_is_found_and_told_without_a_placeholder() -> None:
    for asked in ("Detach Ada", "Assistent lösen"):
        place = check(asked)["places"][0]
        assert place["label"] == {"en": "Detach Assistant", "de": "Assistent lösen"}
    everything = [p.shown() for p in GUI.places] + [GUI.controls_of(v) for v in GUI.views]
    assert "assistantName" not in json.dumps(everything)


@pytest.mark.parametrize(
    "asked", ["the Run button", 'button "Run"', "Knopf Ausführen", "Start > Chat > Run"]
)
def test_a_name_is_found_with_its_kind_or_the_way_to_it(asked: str) -> None:
    answer = check(asked)
    assert answer["found"] and set(labels(answer)) == {"Run"}


def test_the_way_to_a_name_has_to_lead_there() -> None:
    assert check("Settings > Memory")["found"] is True
    assert check("Wiki > Memory")["found"] is False


@pytest.mark.parametrize(
    ("name", "link"),
    [("Homelab", "#/w/admin"), ("Entwicklung", "#/w/dev"), ("Start", "#/w/chat")],
)
def test_an_area_is_a_place(name: str, link: str) -> None:
    place = check(name)["places"][0]
    assert place["kind"] == "area" and place["link"] == link


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("where can I turn off memory", "Memory"),
        ("how do I start a new chat", "Conversations"),
        ("wo ändere ich das Farbschema", "The desktop and its programs"),
    ],
)
def test_a_question_is_about_the_topic_it_names(question: str, topic: str) -> None:
    assert ask(question)["about"].startswith(topic + ":")


def test_a_common_verb_does_not_choose_the_place() -> None:
    assert "Restore the pages as this change left them" not in labels(ask("change the theme"))


def test_every_view_a_program_offers_is_in_the_map() -> None:
    offered = {m for p in BUILTIN_TEMPLATES for m in p["modules"]}
    assert offered <= set(GUI.views)
    # and every view of the map can be reached: from a program or from another view
    assert {p.view for p in GUI.places} == set(GUI.views)


def test_a_view_no_program_offers_names_no_place() -> None:
    raw = {
        "areas": {"workspace.a": {"en": "A", "de": "A"}},
        "views": [
            {"id": v, "en": v, "de": v, "admin": False, "link": f"#/v/{v}", "controls": []}
            for v in ("one", "gone")
        ],
    }
    program = {"key": "a", "title": "A", "title_key": "workspace.a", "position": 1}
    gui = GuiMap(raw, [{**program, "modules": ["one"], "requires_role": None}])
    assert gui.label("one") and not gui.label("gone")


def test_the_answers_fit_what_a_model_sees_of_one_result() -> None:
    limit = Settings.model_fields["agent_observation_chars"].default
    answers = [topcoat_self.guide("", GUI), check("Save"), check("Cases"), check("Settings")]
    answers += [ask(q) for q in ("where do I confirm a sheet change", "memory notes", "nodes")]
    for answer in answers:
        assert len(json.dumps(answer, ensure_ascii=False)) < limit


def test_the_tool_takes_a_label_and_a_question(client: TestClient) -> None:
    svc = client.app.state.topcoat_self
    caller = Caller(DEV_ADMIN_ID, True, "agent")

    def run(**given: str) -> Any:
        return client.portal.call(svc.run_tool, caller, topcoat_self.GUIDE_CAPABILITY, given)[
            "output"
        ]

    assert run(label="No such button")["found"] is False
    assert run(question="Where do I confirm a sheet change? " + "x" * 120)["found"] is True
    assert "topics" in run()


def test_a_name_with_a_gap_is_told_without_the_placeholder() -> None:
    assert gui_map._said("{{name}} bearbeiten", "de") == "… bearbeiten"
    assert "{{" not in gui_map._said("{{assistantName}} ({{count}})", "de")
