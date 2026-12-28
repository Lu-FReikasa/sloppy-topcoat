"""Two gaps of the fix pipeline seen live: a step that used names which exist nowhere was taken as
"ok", and the second look at a plan saw only the head of a long function."""

import json
from types import SimpleNamespace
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


def test_a_json_key_ends_at_its_own_closing_bracket() -> None:
    """The rule for a Python signature must not reach JSON: there the bracket is the end, and a
    replaced key would take the next one with it."""
    text = '{\n  "a": {\n    "x": 1\n  },\n  "b": [\n    1\n  ],\n  "c": 3\n}\n'
    spans = {s.name: (s.start, s.end) for s in code_symbols.symbols("web/x.json", text)}
    assert spans["a"] == (1, 4) and spans["b"] == (4, 7) and spans["c"] == (7, 8)


@pytest.mark.asyncio
async def test_an_old_fault_moved_by_a_new_line_is_not_the_steps() -> None:
    was = "from topcoat_hub.other import gone\n\n\ndef run(t):\n    return gone(t)\n"

    async def other(paths: list[str]) -> dict[str, str | None]:
        return {p: "def here(): ...\n" if p.endswith("/other.py") else None for p in paths}

    after = {PATH: "import re\n" + was.replace("gone(t)", "gone(re.escape(t))")}
    assert await fs.unknown_names(PATH, {PATH: was}, after, other) == []


def test_a_place_cut_short_says_which_lines_it_shows() -> None:
    body = "".join(f"    step_{n} = '{'x' * 44}'\n" for n in range(3000))
    plan_, _ = fs.parse_plan(plan(steps=[{"path": PATH, "symbol": "run", "do": "x"}]))
    files: dict[str, Any] = {PATH: f"def run():\n{body}"}
    assert fs.plan_problems(plan_, files) == []
    shown = ii.around_places(plan_, files)
    heading, *lines, note = shown.splitlines()
    last = lines[-1].split(":")[0]
    assert heading.endswith(f"lines 1-{last}") and "not shown" in note
    assert len(shown) <= ii.REVIEW_CODE_CHARS


def test_a_cut_place_holds_the_step_and_names_its_lines() -> None:
    """A place without a symbol lies in the middle of its lines: cut from the top, the second look
    got lines before it, under a heading that claimed all of them."""
    code = "\n".join(f"a_{n} = '{'x' * 3000}'" for n in range(60))
    step = SimpleNamespace(n=1, path=PATH, symbol="", anchor="a_40 = ")
    shown = ii.around_places(SimpleNamespace(steps=[step]), {PATH: code})
    heading, *lines, note = shown.splitlines()
    first, last = lines[0].split(":")[0], lines[-1].split(":")[0]
    assert heading.endswith(f"lines {first}-{last}") and int(first) <= 41 <= int(last)
    assert "not shown" in note and len(shown) <= ii.REVIEW_CODE_CHARS


GUI = "web/src/shell/notice.ts"
GUI_FILES = {
    GUI: "export function notice() {\n  return 1;\n}\n",
    "web/package.json": '{"dependencies": {"react": "1"}}',
}


async def _gui(paths: list[str]) -> dict[str, str | None]:
    return {**await read(paths), **{p: GUI_FILES[p] for p in paths if p in GUI_FILES}}


@pytest.mark.asyncio
async def test_a_gui_step_that_imports_another_framework_runs_once_more() -> None:
    old = "export function notice() {\n  return 1;"
    vue = edit(old, f'import {{ ref }} from "vue";\n{old}').replace(PATH, GUI)
    react = edit(old, f'import {{ useRef }} from "react";\n{old}').replace(PATH, GUI)
    steps = plan(steps=[{"path": GUI, "symbol": "notice", "do": "keep a ref", "needs": []}])
    asker = Asker([vue, react, TEST_FILE])
    out = await fs.run_steps(asker, _gui, "Hinweis", steps, "planner")
    assert out.failed == ""
    assert "there is no package 'vue'" in asker.calls[1][1]["hint"]
    assert "The GUI is React" in asker.calls[1][1]["step"]
    assert '"react"' in out.edits[0]["new"]


@pytest.mark.asyncio
async def test_a_module_that_could_not_be_read_is_not_called_missing() -> None:
    """The live reader leaves out a file it could not read whole; ``None`` is "no such file"."""
    package = "hub/src/topcoat_hub/__init__.py"

    async def partly(paths: list[str]) -> dict[str, str | None]:
        return {p: "" if p == package else None for p in paths if not p.endswith("/big.py")}

    after = {PATH: "import topcoat_hub.big\nimport topcoat_hub.gone\n\nprint(topcoat_hub)\n"}
    found = await fs.unknown_names(PATH, {PATH: "print(1)\n"}, after, partly)
    assert found == [f"{PATH}:2: there is no module 'topcoat_hub.gone'"]


@pytest.mark.asyncio
async def test_the_test_step_calls_no_unread_module_missing() -> None:
    path = "hub/tests/test_new.py"

    async def partly(paths: list[str]) -> dict[str, str | None]:
        return {
            p: "" if p == "hub/src/topcoat_hub/__init__.py" else None
            for p in paths
            if not p.endswith("/big.py")
        }

    check = fs._test_step_check(fs.Outcome(summary=""), path, {}, partly)
    text = "import topcoat_hub.{}\n\n\ndef test_it():\n    assert topcoat_hub\n"
    for module, missing in (("big", False), ("gone", True)):
        files = [{"path": path, "content": text.format(module)}]
        _, bad = await check(json.dumps({"edits": [], "files": files}))
        assert any("there is no module" in p for p in bad) is missing, bad
