"""A symbol whose own name ends in parentheses is found by exactly that name."""

import pytest

from topcoat_hub import code_symbols

DOC = "# API\n\n## The agent (E3-01a, D30)\n\ntext\n\n## Sheets\n\nmore\n"


def test_a_heading_that_ends_in_parentheses_is_found() -> None:
    found, _ = code_symbols.find("docs/API.md", DOC, "## The agent (E3-01a, D30)")
    assert [s.name for s in found] == ["## The agent (E3-01a, D30)"]


def test_a_call_written_with_its_parentheses_is_still_found() -> None:
    found, _ = code_symbols.find("hub/x.py", "def run(a):\n    return a\n", "run(a)")
    assert [s.name for s in found] == ["run"]


@pytest.mark.parametrize("name", ["`## The agent (E3-01a, D30)`", "The agent (E3-01a, D30)"])
def test_the_heading_is_found_in_backticks_and_without_its_marks(name: str) -> None:
    found, _ = code_symbols.find("docs/API.md", DOC, name)
    assert [s.name for s in found] == ["## The agent (E3-01a, D30)"]
