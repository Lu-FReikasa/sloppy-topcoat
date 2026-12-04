"""A persona from a prompt (D128, #57): the program persona_design with a scripted model, the hub's
lint of its answer, the draft plug-in it becomes (figure as a slot, a fake image in the tests) and
which tasks run it."""

import asyncio
import copy
import json
from typing import Any

from jsonschema import Draft202012Validator

from tests.test_blocks import FakePorts, verdict_json
from topcoat_hub import output_schemas, persona_draft, plugins
from topcoat_hub import project_programs as programs
from topcoat_hub.blocks import builtin
from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.plugin_registry import persona_problems


def _lines(de: str, en: str) -> dict[str, list[str]]:
    return {"de": [f"{de} eins.", f"{de} zwei."], "en": [f"{en} one.", f"{en} two."]}


PERSONA: dict[str, Any] = {
    "key": "lotse",
    "name": "Lotse",
    "label": {"de": "Lotse, der Assistent", "en": "Lotse, the assistant"},
    "components": {
        "role": {
            "de": "Du bist ein ruhiger Lotse: knapp, freundlich, nie hektisch.",
            "en": "You are a calm pilot: brief, friendly, never hectic.",
        },
        "address": "du",
        "humor": 1,
        "length": "short",
        "ask": "read_first",
        "transparency": True,
        "emojis": False,
        "evidence": True,
    },
    "example": {"de": "Ruhig bleiben, der Server läuft.", "en": "Stay calm, the server runs."},
    "lines": {m: _lines(f"Stimmung {m}", f"Mood {m}") for m in persona_draft.MOODS},
    "queue_lines": {"de": ["Nummer {{n}}.", "Gleich."], "en": ["Number {{n}}.", "Soon."]},
    "props": {"research": "🔭", "Bad Key": "x"},
}
# the figure slot in the tests: a fake image, a sprite of the persona's household template
FIGURE = {
    "width": 32,
    "height": 32,
    "sprite": {
        "asset": "0" * 32,
        "moods": {m: {"row": i, "count": 2} for i, m in enumerate(persona_draft.MOODS)},
    },
}
LAYERS = {
    "width": 16,
    "height": 16,
    "layers": [{"id": "body", "d": "M0 0H16V16H0Z", "fill": "#336699"}],
}


class PersonaPorts(FakePorts):
    def __init__(self, reply: Any) -> None:
        super().__init__(reply)
        self.schemas: list[Any] = []

    async def ask(self, messages, picked, max_tokens, temperature, think=None, schema=None):  # type: ignore[no-untyped-def]
        self.schemas.append(schema)
        return await super().ask(messages, picked, max_tokens, temperature, think, schema)


def _reply(answers: list[str]) -> Any:
    """The writer answers the next of ``answers`` (revisions too), the check is satisfied, the
    sample is the persona speaking."""

    def reply(model: str, msgs: list[dict[str, str]]) -> str:
        if "Question" in msgs[-1]["content"]:
            return verdict_json(True)
        if "Speak as the persona" in msgs[-1]["content"]:
            return "Läuft. Schirm mit.\n\nRunning. Take an umbrella."
        return answers.pop(0) if len(answers) > 1 else answers[0]

    return reply


def test_the_form_takes_a_persona_and_refuses_a_figure_or_a_missing_mood() -> None:
    form = Draft202012Validator(output_schemas.get("persona"))
    form.validate(PERSONA)
    assert not form.is_valid({**PERSONA, "figure": FIGURE})  # the figure is the hub's slot
    lines = {k: v for k, v in PERSONA["lines"].items() if k != "error"}
    assert not form.is_valid({**PERSONA, "lines": lines})
    assert not form.is_valid({**PERSONA, "components": {**PERSONA["components"], "humor": 5}})


def test_the_draft_is_a_persona_plug_in_the_registry_takes() -> None:
    manifest = persona_draft.manifest_of(PERSONA, FIGURE)
    assert manifest["id"] == "persona-lotse" and manifest["version"] == "0.1.0"
    assert manifest["persona"]["figure"] == FIGURE  # the slot, as given
    assert manifest["persona"]["props"] == {"research": "🔭"}  # a key the manifest refuses goes
    assert plugins.problems(manifest) == [] and persona_problems(manifest) == []
    assert persona_draft.manifest_problems(persona_draft.manifest_of(PERSONA)) == []


def test_the_lint_names_what_the_registry_would_refuse() -> None:
    assert persona_draft.lint_persona_answer(json.dumps(PERSONA)) == []
    shipped = persona_draft.lint_persona_answer(json.dumps({**PERSONA, "key": "butler"}))
    assert any("ships itself" in p for p in shipped)
    uneven = copy.deepcopy(PERSONA)
    uneven["lines"]["done"]["de"].append("Noch einer.")
    assert any("lines.done" in p for p in persona_draft.lint_persona_answer(json.dumps(uneven)))
    assert "no JSON" in persona_draft.lint_persona_answer("Hallo")[0]


def test_the_figure_slot_is_read_from_a_figure_block_of_the_task() -> None:
    body = f"Ein ruhiger Lotse.\n\n```figure\n{json.dumps(LAYERS)}\n```\n"
    assert persona_draft.figure_slot(body) == LAYERS
    assert persona_draft.figure_slot("Ein ruhiger Lotse.") is None
    assert persona_draft.figure_slot("```figure\nnot json\n```") is None


def test_the_result_shows_the_persona_its_sample_and_the_draft_to_install() -> None:
    text, problems = persona_draft.finish(json.dumps(PERSONA), "Läuft.\n\nRunning.", LAYERS)
    assert problems == []
    assert "# Persona-Entwurf: Lotse" in text and "| error |" in text
    assert "## Probeantwort\n\nLäuft." in text and "Aus der Aufgabe übernommen" in text
    block = text.split("```json\n", 1)[1].split("\n```", 1)[0]
    assert json.loads(block)["persona"]["figure"] == LAYERS
    assert "Plug-ins" in text  # installing is the person's click there
    bare, _ = persona_draft.finish(json.dumps(PERSONA))
    assert "Keine: die Figur ist ein Platz" in bare and "Probeantwort" not in bare
    _, refused = persona_draft.finish(json.dumps({**PERSONA, "key": "clipper"}))
    assert (
        refused
        and "Was die Prüfung findet"
        in persona_draft.finish(json.dumps({**PERSONA, "key": "clipper"}))[0]
    )


def test_the_program_writes_in_the_form_revises_for_the_lint_and_speaks_a_sample() -> None:
    # the first draft takes a persona the hub ships: the lint sends it back once
    answers = [json.dumps({**PERSONA, "key": "butler"}), json.dumps(PERSONA)]
    ports = PersonaPorts(_reply(answers))
    result = asyncio.run(
        BlockEngine(ports, seed=1).run(builtin.PERSONA_DESIGN, {"question": "Ein ruhiger Lotse"})
    )
    assert result.status == "ok"
    assert json.loads(result.vars["draft"])["key"] == "lotse"
    assert result.vars["sample"].startswith("Läuft.")
    assert ports.schemas[0] == output_schemas.get("persona")
    writer = ports.asked[0][1]
    assert (
        writer[0]["content"] == builtin.PERSONA_WRITER
        and "never their content" in writer[0]["content"]
    )
    assert any(m[0]["content"].startswith("You revise") for _, m in ports.asked)
    checks = [b for b in builtin.PERSONA_DESIGN["stack"] if b.get("b") == "check"]
    assert checks and all(b["lint"] == "persona" for b in checks)


def test_a_development_task_about_a_persona_runs_persona_design() -> None:
    assert programs.default_program("dev", "Persona: ein ruhiger Lotse", "") == "persona_design"
    assert programs.default_program("dev", "Theme mit Persona-Figur", "") == "theme_design"
    assert programs.default_program("research", "Persona-Ideen", "") == "research_report"
    assert programs.default_program("dev", "Neue Personas", "") == "persona_design"
    # words that only start like it are not about a persona
    assert programs.default_program("dev", "Personalisierte Startseite", "") is None
    assert programs.default_program("dev", "Personal finance page", "") is None
    # a task that writes code about personas stays a free run (the program only drafts)
    assert programs.default_program("dev", "Persona-Auswahl reparieren", "", writes=True) is None
    assert "persona_design" in programs.REPORT_PROGRAMS
    assert programs.PERSONA_PROGRAM in programs.DESIGN_PROGRAMS
