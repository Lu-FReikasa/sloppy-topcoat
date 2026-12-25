"""Two gaps of the fix pipeline seen live: a step that used names which exist nowhere was taken as
"ok", and the second look at a plan saw only the head of a long function."""

from typing import Any

import pytest

from tests.test_fix_steps import PATH, TEST_FILE, Asker, edit, plan, read
from topcoat_hub import code_symbols, draft_checks
from topcoat_hub import fix_steps as fs
from topcoat_hub import issue_investigation as ii

OLD = "def parse(text):\n    return text.strip()"
INVENTED = edit(OLD, "def parse(text):\n    return Cleaner(text).strip()")
REAL = edit(OLD, "def parse(text):\n    return check(text).strip()")
ONE_STEP = plan(steps=[{"path": PATH, "symbol": "parse", "do": "check the text", "needs": []}])


@pytest.mark.asyncio
async def test_a_step_with_a_name_that_exists_nowhere_runs_once_more() -> None:
    asker = Asker([INVENTED, REAL, TEST_FILE])
    out = await fs.run_steps(asker, read, "Leere Texte", ONE_STEP, "planner")
    assert out.failed == ""
    assert "Cleaner is not defined" in asker.calls[1][1]["hint"]
    assert "Cleaner" not in out.edits[0]["new"] and len(out.edits) == 1


@pytest.mark.asyncio
async def test_a_name_that_stays_does_not_end_the_draft() -> None:
    """A later step may add it: the second answer is taken, and the log names it."""
    asker = Asker([INVENTED, INVENTED, "no mend", "no mend", TEST_FILE])
    out = await fs.run_steps(asker, read, "Leere Texte", ONE_STEP, "planner")
    assert out.failed == "" and "Cleaner" in out.edits[0]["new"]
    assert any(line.startswith("Schritt 1: ungeklärte Namen") for line in out.log)


def test_the_second_look_reads_a_long_function_whole() -> None:
    body = "".join(f"    step_{n} = {n}\n" for n in range(300))
    code = f"def run():\n{body}    return step_299\n"
    plan_, problems = fs.parse_plan(plan(steps=[{"path": PATH, "symbol": "run", "do": "x"}]))
    assert plan_ is not None and problems == []
    files: dict[str, Any] = {PATH: code}
    assert fs.plan_problems(plan_, files) == []
    shown = ii.around_places(plan_, files)
    assert "return step_299" in shown


def test_a_function_beyond_the_room_is_still_shown_around_its_head() -> None:
    body = "".join(f"    step_{n} = 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'\n"
                   for n in range(3000))  # fmt: skip
    plan_, _ = fs.parse_plan(plan(steps=[{"path": PATH, "symbol": "run", "do": "x"}]))
    files: dict[str, Any] = {PATH: f"def run():\n{body}"}
    assert fs.plan_problems(plan_, files) == []
    shown = ii.around_places(plan_, files)
    assert "1: def run():" in shown and len(shown) <= ii.REVIEW_CODE_CHARS


@pytest.mark.asyncio
async def test_a_second_answer_that_does_not_fit_keeps_the_first() -> None:
    """Asking again must not lose a step that fitted: the draft goes on with the first answer."""
    misquoted = edit("    return txt", "x")
    asker = Asker([INVENTED, misquoted, "no mend", "no mend", TEST_FILE])
    out = await fs.run_steps(asker, read, "Leere Texte", ONE_STEP, "planner")
    assert out.failed == "" and "Cleaner" in out.edits[0]["new"]
    assert any(line.startswith("Schritt 1: ungeklärte Namen") for line in out.log)


def test_a_long_function_beyond_its_share_is_shown_as_far_as_the_room_reaches() -> None:
    """Live 2026-12-25 (DF4): the function did not fit whole, and 25 lines of it were shown."""
    body = "".join(f"    step_{n} = 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'\n"
                   for n in range(3000))  # fmt: skip
    plan_, _ = fs.parse_plan(plan(steps=[{"path": PATH, "symbol": "run", "do": "x"}]))
    files: dict[str, Any] = {PATH: f"def run():\n{body}"}
    assert fs.plan_problems(plan_, files) == []
    assert len(ii.around_places(plan_, files)) > ii.REVIEW_CODE_CHARS // 2


def test_two_steps_in_one_function_show_it_once() -> None:
    body = "".join(f"    step_{n} = {n}\n" for n in range(300))
    step = {"path": PATH, "symbol": "run", "do": "x"}
    plan_, _ = fs.parse_plan(plan(steps=[step, {**step, "do": "y"}]))
    files: dict[str, Any] = {PATH: f"def run():\n{body}"}
    assert fs.plan_problems(plan_, files) == []
    shown = ii.around_places(plan_, files)
    assert shown.count("step_150 = 150") == 1 and "### step 1, 2: " in shown


def test_a_def_in_a_file_that_does_not_parse_ends_after_its_body() -> None:
    """A masked value can leave a file unparsable; a signature over several lines ended the
    function at its closing bracket, and a replaced symbol kept the old body below the new one."""
    text = "x = (\n\ndef run(\n    a,\n) -> int:\n    return a\n\n\ndef other():\n    pass\n"
    (run,), _ = code_symbols.find(PATH, text, "run")
    assert text.splitlines()[run.end - 1 : run.end + 2][0] != ") -> int:"
    assert "return a" in "\n".join(text.splitlines()[run.start : run.end])


def test_a_masked_name_does_not_switch_off_the_syntax_check() -> None:
    was = "token = \u00abmasked:secret_key\u00bb\n\n\ndef run():\n    return 1\n"
    assert draft_checks.syntax_problems(PATH, was) == []
    assert draft_checks.syntax_problems(PATH, was.replace("return 1", "return (")) != []
