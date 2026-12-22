"""Real examples for the test step (fix_examples.py), on the case of issue 2.56: a new module that
builds on ``sheets.chordpro``, whose tests stand in a file of another name."""

from __future__ import annotations

import pytest

from topcoat_hub import fix_examples as te
from topcoat_hub import fix_steps as fs

NEW = "hub/src/topcoat_hub/sheets/edits.py"
DRAFT = (
    "from topcoat_hub.sheets import chordpro, chords\n\n"
    "def apply_edit(content, edit):\n"
    "    return chordpro.write(chordpro.parse(content).transpose(edit['n']))\n"
)
SHEETS_TESTS = "hub/tests/test_sheets.py"
LONG_BODY = "".join(f"    x{i} = {i}\n" for i in range(30))
EXISTING = (
    "from topcoat_hub.sheets import chordpro, compare\n\n"
    'SONG = """\\\n{x_capo: 2}\n[A]Walking down the [E]road\n"""\n\n'
    "def test_round_trip():\n"
    "    assert '{x_capo: 2}' in chordpro.write(chordpro.parse(SONG))\n\n"
    "def test_transpose():\n"
    "    s = chordpro.parse(SONG).transpose(1)\n"
    "    assert '[Bb]Walking' in chordpro.write(s)\n\n"
    "def test_compare_only():\n"
    "    assert compare.compare(1, 1)\n\n"
    "def test_long():\n"
    "    s = chordpro.parse(SONG)\n" + LONG_BODY + "    assert s\n\n"
    "def test_no_assert():\n"
    "    chordpro.parse(SONG)\n"
)


def _io(texts: dict[str, str]):
    searched: list[tuple[str, str]] = []

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: texts.get(p) for p in paths}

    async def search(pattern: str, path: str) -> list[str]:
        searched.append((pattern, path))
        return [SHEETS_TESTS] if "chordpro" in pattern else []

    return read, search, searched


def test_the_modules_a_new_file_builds_on_are_named_with_what_it_uses() -> None:
    found = te.used_modules(DRAFT)
    assert found["topcoat_hub.sheets.chordpro"] == {"parse", "write"}
    assert found["topcoat_hub.sheets"] == {"chords"}  # nothing taken of it: the package's name
    assert te.module_of(NEW) == "topcoat_hub.sheets.edits"
    assert te.path_of("topcoat_hub.sheets.chordpro") == "hub/src/topcoat_hub/sheets/chordpro.py"


@pytest.mark.asyncio
async def test_examples_come_from_the_tests_that_import_the_module() -> None:
    read, search, searched = _io({SHEETS_TESTS: EXISTING})
    steps = [(NEW, "apply_edit", "file")]
    [section] = await te.example_sections(
        steps, {NEW: DRAFT}, read, search, lambda p: [], "hub/tests/test_sheet_edits.py"
    )
    assert (r"topcoat_hub\.sheets(\.chordpro| import .*chordpro)", "hub/tests") in searched
    assert SHEETS_TESTS in section and "never guess a format" in section
    assert section.count("SONG = ") == 1 and "{x_capo: 2}" in section  # the sample, once
    assert "def test_round_trip" in section and "def test_transpose" in section
    # not of the module, too long, or asserting nothing: no example
    for absent in ("test_compare_only", "test_long", "test_no_assert"):
        assert absent not in section


@pytest.mark.asyncio
async def test_the_plan_s_own_test_and_a_missing_workshop_give_no_examples() -> None:
    read, search, _ = _io({SHEETS_TESTS: EXISTING})
    steps = [(NEW, "apply_edit", "file")]
    assert (
        await te.example_sections(steps, {NEW: DRAFT}, read, search, lambda p: [], SHEETS_TESTS)
        == []
    )

    async def nothing(pattern: str, path: str) -> list[str]:
        return []

    assert await te.example_sections(steps, {NEW: DRAFT}, read, nothing, lambda p: [], "x") == []


def test_examples_that_use_what_the_draft_uses_come_first() -> None:
    text = (
        "from topcoat_hub.sheets.chordpro import parse, write\n\n"
        "def test_a():\n    assert parse('x')\n\n"
        "def test_b():\n    assert write(parse('x'))\n"
    )
    shown = te.pick_examples(text, "topcoat_hub.sheets.chordpro", {"write"})
    assert shown[0].startswith("def test_b")


@pytest.mark.asyncio
async def test_the_test_step_is_shown_the_examples() -> None:
    plan = fs.Plan(
        summary="s",
        steps=[fs.Step(n=1, path=NEW, anchor="", do="d", symbol="apply_edit", where="file")],
        test_path="hub/tests/test_sheet_edits.py",
        test_do="t",
    )
    read, search, _ = _io({SHEETS_TESTS: EXISTING})
    shown = await fs.test_context(plan, {NEW: DRAFT}, read, search)
    assert "Real examples from hub/tests/test_sheets.py" in shown and "[A]Walking" in shown
