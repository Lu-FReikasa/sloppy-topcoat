"""find_passages (2.62): the hub cuts a long text and numbers its lines, a fast reader names the
line ranges of each piece that touch a question, and the hub cuts them out itself: nothing goes on
that is not in the text, with the lines of the whole text."""

import asyncio
import copy
import json
import re
from typing import Any

import pytest

from tests.test_blocks import FakePorts
from topcoat_hub.blocks import builtin, program
from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.blocks.program import ProgramError

FILLER = "".join(f"Füllzeile {i} ohne Belang für die Frage.\n" for i in range(40))  # ~1.5k chars
SECTIONS = [
    ("## Montag\n", 'Chat-Zeile: `{"node": "node-amd"}`, nie node-nvidia.\n'),
    ("## Dienstag\n", "Das Wecken von node-nvidia dauerte 29 Sekunden.\n"),
    ("## Mittwoch\n", "Kein Lauf wartete länger als eine Minute.\n"),
]
TEXT = "".join(head + FILLER + fact for head, fact in SECTIONS)
LINES = TEXT.split("\n")


def _program(size: int) -> dict[str, Any]:
    p = copy.deepcopy(builtin.FIND_PASSAGES)
    p["stack"][0]["size"] = size
    return p


def test_the_validator_takes_the_program_and_refuses_a_tiny_piece() -> None:
    assert program.validate(builtin.FIND_PASSAGES)["name"] == "find_passages"
    with pytest.raises(ProgramError, match="2000 to 40000"):
        program.validate(_program(10))


def test_the_lines_a_reader_names_go_on_as_they_stand_in_the_text() -> None:
    """Live 2026-12-16: a quoted line with a double quote in it was cut short. Now the reader
    names lines; the line with ``{"node": ...}`` goes on whole, a range past the piece not."""
    seen: list[str] = []

    def reply(model: str, messages: list[dict[str, str]]) -> str:
        prompt = messages[-1]["content"]
        seen.append(prompt)
        fact = next(f for h, f in SECTIONS if h.strip() in prompt).strip()
        number = next(m.group(1) for m in re.finditer(r"^(\d+)\| (.*)$", prompt, re.M)
                      if m.group(2) == fact)  # fmt: skip
        return json.dumps([{"lines": number, "why": "Fakt"}, {"lines": "9000-9001", "why": "x"}])

    ports = FakePorts(reply)
    result = asyncio.run(
        BlockEngine(ports, seed=1).run(_program(2000), {"text": TEXT, "question": "Wann?"})
    )
    assert result.status == "ok", result.error
    assert len(ports.asked) == 3  # one fast reader call per piece
    heads = re.findall(r"^Zeile (\d+) \(Fakt\):$", result.vars["passages"], re.M)
    assert [LINES[int(n) - 1] for n in heads] == [f.strip() for _, f in SECTIONS]
    assert '  Chat-Zeile: `{"node": "node-amd"}`, nie node-nvidia.' in result.vars["passages"]
    assert "9000" not in result.vars["passages"]
    assert "41| " in seen[0]  # the reader sees the lines numbered as in the whole text
