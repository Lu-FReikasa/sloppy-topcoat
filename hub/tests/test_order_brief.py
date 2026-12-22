from typing import Any

import jsonschema
import pytest

from topcoat_hub.order_brief import Prepared, brief_schema, missing, prepare


class FakeGateway:
    def __init__(self, response: dict) -> None:
        self._response = response
        self.last_payload: dict | None = None

    async def call(self, model: str, path: str, payload: dict, label: str | None = None) -> dict:
        self.last_payload = payload
        return self._response


def _model_response(brief: dict, ask: list[Any] | None = None) -> dict:
    import json

    content = json.dumps({"ask": ask or [], "brief": brief})
    return {"choices": [{"message": {"content": content}}]}


@pytest.mark.asyncio
async def test_a_valid_answer_is_prepared_and_the_payload_holds_the_material() -> None:
    brief = {
        "goal": "Update the song",
        "scope": "verse 1",
        "instructions": ["Change the melody"],
        "keep": ["chorus"],
        "acceptance": ["melody matches"],
        "examples": [{"before": "old text", "after": "new text"}],
    }
    gateway = FakeGateway(_model_response(brief))

    result = await prepare(
        gateway=gateway,
        model="test-model",
        employee="alice",
        hint="focus on lyrics",
        required=("goal", "scope"),
        text="Please update the song",
        history="User asked about changes",
        topic="song-update",
        questions=("which verse?",),
        material="Some material about the song",
    )

    assert result is not None
    assert isinstance(result, Prepared)
    assert result.brief == brief
    assert result.ask == ()

    assert gateway.last_payload is not None
    assert "response_format" in gateway.last_payload
    user_msg = gateway.last_payload["messages"][-1]["content"]
    assert "Some material about the song" in user_msg


@pytest.mark.asyncio
async def test_prepare_with_invalid_json_returns_none() -> None:
    gateway = FakeGateway({"choices": [{"message": {"content": "not json at all"}}]})

    result = await prepare(
        gateway=gateway,
        model="test-model",
        employee="alice",
        hint="",
        required=("goal",),
        text="do something",
        history="",
        topic="t",
        questions=(),
        material="",
    )

    assert result is None


@pytest.mark.asyncio
async def test_what_can_be_looked_up_is_never_a_question_for_the_person() -> None:
    """Live 2026-12-22: "check the homelab" was answered with "which services run there?"."""
    ask = [
        {"settled_by": "looking", "question": "Which services run?"},
        {"settled_by": "person", "question": "Blue or green?"},
    ]
    result = await prepare(
        gateway=FakeGateway(_model_response({"goal": "g"}, ask)),
        model="test-model", employee="alice", hint="", required=("goal",), text="check it",
        history="", topic="t", questions=(), material="",
    )  # fmt: skip
    assert result is not None
    assert result.ask == ("Blue or green?",) and result.open == ("Which services run?",)


def test_missing_returns_empty_required_fields() -> None:
    brief = {"goal": "g", "scope": "  ", "instructions": []}
    result = missing(brief, ("goal", "scope", "instructions", "keep"))
    assert result == ["scope", "instructions", "keep"]


def test_brief_schema_sets_required_correctly() -> None:
    schema = brief_schema(("goal",))
    assert schema["properties"]["brief"]["required"] == ["goal"]


LEADS = {"dev": ["Bevor ich das an Entwicklung gebe, brauche ich noch:"]}
ASKED = LEADS["dev"][0] + "\n- Welche Animationen?\n- Welche Farben?"


def _talk(reply: str) -> list[tuple[str, str]]:
    return [("user", "Mach das Theme schöner"), ("assistant", ASKED), ("user", reply)]


def test_the_message_after_the_questions_goes_on_with_the_order() -> None:
    from topcoat_hub.order_brief import open_order

    for reply in (
        "Grün, und nur im leeren Fenster",
        "ja bitte",
        "In meinen Augen hast du genug Informationen.",
        "Inwiefern soll ich das bestätigen? Das soll die Entwicklung selbst herausfinden.",
        "Kann die Entwicklung das nicht selbst klären?",
    ):
        found = open_order(_talk(reply), LEADS)
        assert found is not None, reply
        assert (found.to, found.said) == ("dev", "Mach das Theme schöner")
        assert found.questions == ("Welche Animationen?", "Welche Farben?")
    for reply in (
        "Vergiss es",
        "nein, lass gut sein",
        "stop",
        "Wie spät ist es?",
        "Vergiss es, hat sich erledigt",
        "Never mind, thanks",
        "nein danke",
    ):
        assert open_order(_talk(reply), LEADS) is None, reply
    assert open_order([("user", "a"), ("assistant", "Hallo"), ("user", "ja")], LEADS) is None


def test_after_one_round_the_open_points_go_to_the_employee() -> None:
    from topcoat_hub.order_brief import completed, missing

    required = ("goal", "scope", "acceptance")
    brief = completed({"goal": "Schöner"}, ["Welche Farben?"], required, "Theme", "Mach es", "de")
    assert brief["goal"] == "Schöner" and brief["scope"] == "Mach es"
    assert "Welche Farben?" in brief["instructions"][-1] and "selbst" in brief["instructions"][-1]
    assert missing(brief, required) == []
    jsonschema.validate(brief, brief_schema(required)["properties"]["brief"])
    assert missing(completed(None, [], required, "T", "W", "en"), required) == []
