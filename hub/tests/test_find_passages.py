"""find_passages (2.62): the hub cuts a long text, a fast reader quotes each piece, and only quotes
that stand in their piece go on, with the line of the whole text they stand at."""

import asyncio
import copy
import json
from typing import Any

import pytest

from tests.test_blocks import FakePorts
from topcoat_hub.blocks import builtin, program
from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.blocks.program import ProgramError

FILLER = "".join(f"Füllzeile {i} ohne Belang für die Frage.\n" for i in range(40))  # ~1.5k chars
SECTIONS = [
    ("## Montag\n", "Der Node node-amd schlief um 22 Uhr ein.\n"),
    ("## Dienstag\n", "Das Wecken von node-nvidia dauerte 29 Sekunden.\n"),
    ("## Mittwoch\n", "Kein Lauf wartete länger als eine Minute.\n"),
]
TEXT = "".join(head + FILLER + fact for head, fact in SECTIONS)


def _program(size: int) -> dict[str, Any]:
    p = copy.deepcopy(builtin.FIND_PASSAGES)
    p["stack"][0]["size"] = size
    return p


def test_the_validator_takes_the_program_and_refuses_a_tiny_piece() -> None:
    assert program.validate(builtin.FIND_PASSAGES)["name"] == "find_passages"
    with pytest.raises(ProgramError, match="2000 to 40000"):
        program.validate(_program(10))


def test_only_quotes_that_stand_in_their_piece_go_on_with_their_line() -> None:
    def reply(model: str, messages: list[dict[str, str]]) -> str:
        prompt = messages[-1]["content"]
        fact = next(f for h, f in SECTIONS if h.strip() in prompt).strip()
        invented = {"quote": "Der Node node-amd lief die ganze Nacht durch.", "why": "erfunden"}
        return json.dumps([{"quote": fact, "why": "Fakt"}, invented])

    ports = FakePorts(reply)
    result = asyncio.run(
        BlockEngine(ports, seed=1).run(_program(2000), {"text": TEXT, "question": "Wann?"})
    )
    assert result.status == "ok", result.error
    assert len(ports.asked) == 3  # one fast reader call per piece
    lines = {n + 1: line for n, line in enumerate(TEXT.splitlines())}
    passages = [p for p in result.vars["passages"].splitlines() if p]  # join: a blank between
    assert len(passages) == 3 and "lief die ganze Nacht" not in result.vars["passages"]
    for passage, (_, fact) in zip(passages, SECTIONS, strict=True):
        number = int(passage.split(":", 1)[0].removeprefix("Zeile "))
        assert lines[number] == fact.strip()  # the line of the whole text, not of the piece
        assert passage.endswith("– Fakt")  # noqa: RUF001
