"""The repair of a red draft in rounds (fix_repair.py): a fresh context with the draft, its error
and the definitions the error names; the answer applied to the draft and checked."""

from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub import fix_repair, fix_steps
from topcoat_hub.failure_print import NO_ANSWER

SOURCE = "hub/src/topcoat_hub/shapes.py"
TEST = "hub/tests/test_shapes.py"
LIVE = {
    SOURCE: (
        "from dataclasses import dataclass, field\n\n\n"
        "@dataclass\nclass Shape:\n    a: int\n    b: int\n"
        "    tags: list[str] = field(default_factory=list)\n\n\n"
        "LIMIT = 1\n"
    ),
}
EDITS = [{"path": SOURCE, "old": "LIMIT = 1\n", "new": "LIMIT = 2\n"}]
FILES = [
    {
        "path": TEST,
        "content": (
            "from topcoat_hub.shapes import LIMIT, Shape\n\n\n"
            "def test_shape():\n    assert Shape(1).a == 1\n    assert LIMIT == 2\n"
        ),
    }
]
OUTPUT = (
    "tests/test_shapes.py F\n"
    "E   TypeError: Shape.__init__() missing 1 required positional argument: 'b'\n"
    "some noise\n"
    "FAILED tests/test_shapes.py::test_shape - TypeError: Shape.__init__() missing 1 required "
    "positional argument: 'b'\n"
)
GOOD = (
    "The test builds Shape without b.\n\n"
    f"### {TEST}\n"
    "<<<<<<< OLD\n    assert Shape(1).a == 1\n=======\n    assert Shape(1, 2).a == 1\n>>>>>>> NEW\n"
)


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: LIVE.get(p) for p in paths}


class FakeAsk:
    """The model of the repair: answers in turn, keeps what it was shown."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, name: str, inputs: dict[str, Any]) -> tuple[str, str]:
        self.asked.append((name, dict(inputs)))
        return self.answers.pop(0), "m@node"


def test_the_failure_keeps_the_lines_that_say_what_broke() -> None:
    text = fix_repair.failure_text("the tests ended failed", OUTPUT)
    assert "missing 1 required positional argument: 'b'" in text
    assert "some noise" not in text
    assert fix_repair.named_symbols(text) == ["Shape"]


def test_the_names_of_attribute_import_and_keyword_errors() -> None:
    text = (
        "AttributeError: 'ProjectNode' object has no attribute 'fields'\n"
        "ImportError: cannot import name 'run_of' from 'topcoat_hub.vorhaben'\n"
        "TypeError: Subtask() got multiple values for keyword argument 'depends_on'\n"
        "AttributeError: 'str' object has no attribute 'x'\n"
    )
    assert fix_repair.named_symbols(text) == ["ProjectNode", "run_of", "Subtask"]


@pytest.mark.asyncio
async def test_a_round_repairs_the_test_with_the_definition_it_was_shown() -> None:
    ask = FakeAsk(GOOD)
    out = await fix_repair.run_repair(
        ask, read, "Limit auf 2", "s", EDITS, FILES, "the tests ended failed", OUTPUT
    )
    assert out.failed == ""
    [(name, shown)] = ask.asked
    assert name == "fix_repair"
    # the real fields of Shape, looked up by the hub in the module the test imports it from
    assert "class Shape:" in shown["definitions"] and "b: int" in shown["definitions"]
    assert "Shape(1).a" in shown["draft"] and "LIMIT = 2" in shown["draft"]
    assert out.edits == EDITS  # the code stays as it was
    assert out.files[0]["path"] == TEST and "Shape(1, 2).a == 1" in out.files[0]["content"]


@pytest.mark.asyncio
async def test_an_answer_that_does_not_fit_is_asked_again_with_the_reason() -> None:
    wrong = f"### {TEST}\n<<<<<<< OLD\n    assert Shape(7).a\n=======\n    x\n>>>>>>> NEW\n"
    ask = FakeAsk(wrong, GOOD)
    out = await fix_repair.run_repair(ask, read, "t", "s", EDITS, FILES, "red", OUTPUT)
    assert out.failed == "" and len(ask.asked) == 2
    assert "not in the file" in ask.asked[1][1]["hint"]


@pytest.mark.asyncio
async def test_a_round_without_any_model_answer_says_so_and_one_misfit_does_not() -> None:
    gone = "(the run of fix_repair failed: the model request failed: node-amd is away)"
    asked: list[str] = []

    def ask(*answers: tuple[str, str]) -> Any:
        left = list(answers)

        async def one(_name: str, inputs: dict[str, Any]) -> tuple[str, str]:
            asked.append(inputs["hint"])
            return left.pop(0)

        return one

    async def failed(*answers: tuple[str, str]) -> str:
        out = await fix_repair.run_repair(ask(*answers), read, "t", "s", EDITS, FILES, "red", "")
        assert out.edits == EDITS and out.files == FILES
        return out.failed

    assert await failed((gone, ""), ("", "")) == NO_ANSWER + "no free place for the run"
    assert NO_ANSWER + gone == await failed(("", ""), (gone, ""))
    assert asked == [""] * 4  # nothing was refused, so nothing is said to be
    # one answer that did not fit makes it a judged round, whichever of the two it was
    assert (await failed((gone, ""), ("nonsense", "m"))).startswith("die Reparatur passte")
    assert "no edit block" in await failed(("nonsense", "m"), (gone, ""))
    # a model that wrote nothing usable did answer
    assert (await failed(("", "m"), ("", "m"))).startswith("die Reparatur passte")
    out = await fix_repair.run_repair(
        ask((gone, ""), (GOOD, "m")), read, "t", "s", EDITS, FILES, "red", OUTPUT
    )
    assert out.failed == ""


@pytest.mark.asyncio
async def test_a_repair_that_builds_the_object_wrong_again_is_refused_before_any_run() -> None:
    again = (
        f"### {TEST}\n<<<<<<< OLD\n    assert Shape(1).a == 1\n=======\n"
        "    assert Shape(1, c=2).a == 1\n>>>>>>> NEW\n"
    )
    ask = FakeAsk(again, again)
    out = await fix_repair.run_repair(ask, read, "t", "s", EDITS, FILES, "red", OUTPUT)
    assert "has no field c" in out.failed
    assert "has no field c" in ask.asked[1][1]["hint"]
    assert out.files == FILES and out.edits == EDITS  # the draft as it was


@pytest.mark.asyncio
async def test_a_block_without_a_path_goes_to_the_file_that_holds_its_old_text() -> None:
    bare = GOOD.split(f"### {TEST}\n", 1)[1]
    out = await fix_repair.run_repair(FakeAsk(bare), read, "t", "s", EDITS, FILES, "red", OUTPUT)
    assert out.failed == "" and "Shape(1, 2)" in out.files[0]["content"]


@pytest.mark.asyncio
async def test_the_code_of_the_draft_can_be_repaired_too() -> None:
    fix_code = (
        f"### {SOURCE}\n<<<<<<< OLD\nLIMIT = 2\n=======\nLIMIT = 3\n>>>>>>> NEW\n"
        f"### {TEST}\n<<<<<<< OLD\n    assert LIMIT == 2\n=======\n"
        "    assert LIMIT == 3\n>>>>>>> NEW\n"
    )
    # a test that builds Shape right: the static check would refuse Shape(1) (missing b)
    files = [{**FILES[0], "content": FILES[0]["content"].replace("Shape(1)", "Shape(1, 2)")}]
    out = await fix_repair.run_repair(FakeAsk(fix_code), read, "t", "s", EDITS, files, "red", "")
    assert out.failed == ""
    assert out.edits == [*EDITS, {"path": SOURCE, "old": "LIMIT = 2\n", "new": "LIMIT = 3\n"}]
    assert "LIMIT == 3" in out.files[0]["content"]


@pytest.mark.asyncio
async def test_a_draft_the_live_code_moved_away_from_is_not_repaired() -> None:
    moved = [{"path": SOURCE, "old": "LIMIT = 9\n", "new": "LIMIT = 2\n"}]
    ask = FakeAsk()
    out = await fix_repair.run_repair(ask, read, "t", "s", moved, FILES, "red", OUTPUT)
    assert "passt nicht mehr zum Code" in out.failed and ask.asked == []


def test_a_mypy_attribute_error_names_the_class() -> None:
    """Live 2026-12-12 (2.53): mypy quotes the class in double quotes; the repair must see it."""
    text = (
        'src/topcoat_hub/issue_fixes.py:1669: error: "FixService" has no attribute '
        '"_node_service"  [attr-defined]'
    )
    assert fix_repair.named_symbols(text) == ["FixService"]


@pytest.mark.asyncio
async def test_an_unchanged_symbol_block_does_not_throw_away_the_repaired_test() -> None:
    same = (
        f"### {SOURCE}\n<<<<<<< REPLACE SYMBOL Shape\n@dataclass\nclass Shape:\n    a: int\n"
        "    b: int\n    tags: list[str] = field(default_factory=list)\n>>>>>>> END\n\n"
    )
    out = await fix_repair.run_repair(
        FakeAsk(same + GOOD), read, "t", "s", EDITS, FILES, "the tests ended failed", OUTPUT
    )
    assert out.failed == ""
    assert "Shape(1, 2).a == 1" in out.files[0]["content"]


def test_a_mypy_call_error_names_the_class() -> None:
    text = (
        'a.py:95: error: Missing positional arguments "code", "message" in call to "ToolError"\n'
        'a.py:96: error: Argument 1 to "Shape" has incompatible type "str"\n'
    )
    assert fix_repair.named_symbols(text) == ["ToolError", "Shape"]


@pytest.mark.asyncio
async def test_a_fake_of_a_red_existing_test_can_be_extended_but_not_its_assertions() -> None:
    old_test = "hub/tests/test_old.py"
    text = "class FakeTools:\n    pass\n\n\ndef test_old():\n    assert FakeTools()\n"
    live = {**LIVE, old_test: text}

    async def read_all(paths: list[str]) -> dict[str, str | None]:
        return {p: live.get(p) for p in paths}

    output = (
        "AttributeError: 'FakeTools' object has no attribute 'sessions'\n"
        "FAILED tests/test_old.py::test_old - assert 0\n"
    )
    weaker = (
        f"### {old_test}\n<<<<<<< OLD\n    assert FakeTools()\n=======\n    pass\n>>>>>>> NEW\n"
    )
    better = (
        f"### {old_test}\n<<<<<<< OLD\nclass FakeTools:\n    pass\n=======\n"
        "class FakeTools:\n    sessions = None\n>>>>>>> NEW\n"
    )
    ask = FakeAsk(GOOD + "\n" + weaker, GOOD + "\n" + better)
    out = await fix_repair.run_repair(
        ask, read_all, "t", "s", EDITS, FILES, "the tests ended failed", output
    )
    assert out.failed == ""
    assert "class FakeTools:" in ask.asked[0][1]["definitions"]
    assert "keeps its assertions" in ask.asked[1][1]["hint"]
    assert out.edits[-1]["path"] == old_test and "sessions = None" in out.edits[-1]["new"]


@pytest.mark.asyncio
async def test_a_block_that_changes_nothing_does_not_throw_away_the_others() -> None:
    same = f"### {TEST}\n<<<<<<< OLD\ndef test_shape():\n=======\ndef test_shape():\n>>>>>>> NEW\n"
    out = await fix_repair.run_repair(
        FakeAsk(same + GOOD), read, "t", "s", EDITS, FILES, "the tests ended failed", OUTPUT
    )
    assert out.failed == ""
    assert "Shape(1, 2).a == 1" in out.files[0]["content"]


def test_the_repair_of_a_go_draft_hears_what_go_said() -> None:
    """The lines of the workshop's node part (run-tests.sh): the file gofmt means with its diff
    whole, the test and its message, without the packages that passed."""
    output = (
        "gofmt: internal/x/p_test.go is not formatted (its layout, not its code)\n"
        "go vet (linux)\ngo test\nok  \texample/node/internal/a\t0.01s\n"
        "--- FAIL: TestParse (0.00s)\n    p_test.go:12: got 3, want 4\n"
        "FAIL\texample/node/internal/x\t0.003s\n=== node failures (again)\n"
        "gofmt: internal/x/p_test.go is not formatted (its layout, not its code)\n"
        "--- FAIL: TestParse (0.00s)\n    p_test.go:12: got 3, want 4\n"
        'gofmt| +\t\tt.Fatalf("unexpected error: %v", err)\ngofmt| \ngofmt| +\t}\ngofmt| +\t}\n'
        "=== node: failed\n"
    )
    told = fix_repair.failure_text("red", output)
    assert told.splitlines()[2:] == [
        "gofmt: internal/x/p_test.go is not formatted (its layout, not its code)",
        "--- FAIL: TestParse (0.00s)",
        "    p_test.go:12: got 3, want 4",
        "FAIL\texample/node/internal/x\t0.003s",
        'gofmt| +\t\tt.Fatalf("unexpected error: %v", err)',
        "gofmt|",
        "gofmt| +\t}",
        "gofmt| +\t}",
    ]
    built = fix_repair.failure_text("red", "vet: internal/x/a.go:3:5: undefined: y\nerror: other")
    assert "undefined: y" in built


def test_a_long_draft_keeps_the_start_and_the_end_of_every_file() -> None:
    files = [
        {"path": "web/src/a.tsx", "content": "const a = 1\n" + "x" * 40000 + "\nconst aEnd = 1"},
        {"path": "web/src/a.test.tsx", "content": "test('t')\n" + "y" * 40000 + "\nexpect(last)"},
        {"path": "web/src/b.ts", "content": "export const b = 2"},
    ]
    view = fix_repair.draft_view([], files, {}, "")
    assert len(view) <= fix_repair.DRAFT_CHARS
    for text in ("const a = 1", "const aEnd = 1", "test('t')", "expect(last)", "const b = 2"):
        assert text in view


def test_what_a_test_saw_reaches_the_repair_line_by_line() -> None:
    """A drawing has equal lines, and none of them says "error"."""
    output = "noise\nAssertionError: edge\nseen| [ ]\nseen| [#]\nseen| [ ]\nmore noise\n"
    text = fix_repair.failure_text("the tests ended failed", output)
    assert "seen| [ ]\nseen| [#]\nseen| [ ]" in text and "noise" not in text


def test_the_changed_function_stays_whole_when_the_draft_does_not_fit() -> None:
    body = "".join(f"  const v{i} = {i};\n" for i in range(60))
    new = f"export function tesseract() {{\n{body}}}\n"
    filler = "".join(f"export const c{i} = '{'x' * 80}';\n" for i in range(300))
    path = "web/src/talk/scenes.ts"
    text = filler + new + filler.replace("const c", "const d")
    edits = [{"path": path, "old": "gone", "new": new}]
    shown = fix_repair.draft_view(edits, [], {path: text}, "it is too dense")
    assert "const v0 = 0;" in shown and "const v30 = 30;" in shown and "const v59 = 59;" in shown
    assert len(shown) <= fix_repair.DRAFT_CHARS


def test_only_the_first_picture_of_a_failure_is_kept_whole() -> None:
    picture = "seen| box\n" + "".join(f"seen| row {i}\n" for i in range(40))
    log = "".join(f"AssertionError: check {n}\n{picture}" for n in range(3))
    text = fix_repair.failure_text("red", log)
    assert "check 2" in text and text.count("seen| row 39") == 1
    assert text.count("seen| box") == 3


def test_the_task_of_a_step_is_the_task_not_the_wiki() -> None:
    question = (
        "Draw a tesseract\n\nChecks: 52x20"
        "\n\n## Die Stellen der genannten Dateien (live)\nx.ts:\n  function a (lines 1-2)"
        "\n\n## Aus dem Wiki (beschreibt)\n## A page\n" + "wiki " * 3000
    )
    assert fix_steps.task_text(question) == "Draw a tesseract\n\nChecks: 52x20"
    long = "start " + "x" * 9000 + " end"
    cut = fix_steps.task_text(long)
    assert cut.startswith("start") and cut.endswith("end") and len(cut) <= fix_steps.TASK_CHARS


def test_a_repair_is_told_what_the_rounds_before_changed() -> None:
    def draft(value: int, red: str) -> Any:
        edits = [{"path": "a.ts", "old": "x", "new": f"const E3 = {value};"}]
        tests = {"output": f"AssertionError: density {red}\n"}
        return SimpleNamespace(edits=edits, files=[], error="the tests ended failed", tests=tests)

    told = fix_repair.attempts([draft(16, "30%"), draft(20, "27%"), draft(20, "27%")])
    assert "-const E3 = 16;" in told and "+const E3 = 20;" in told and "density 27%" in told
    assert "did not fit" in told
    assert fix_repair.attempts([draft(16, "30%")]) == ""


@pytest.mark.asyncio
async def test_a_red_component_test_is_repaired_with_a_test_that_renders_it() -> None:
    """Live 2027-01-02, issue 2.57: five repairs saw no test that renders the component and no
    props of it, and made both up."""
    component = "web/src/desktop/ProgramWindow.tsx"
    new_test = "web/src/desktop/nav.test.tsx"
    live = {
        component: "interface Props {\n  focused: boolean;\n  onClose: () => void;\n}\n",
        "web/src/desktop/Desktop.test.tsx": 'import { Desktop } from "./Desktop";\n// desk()',
    }

    async def read_web(paths: list[str]) -> dict[str, str | None]:
        return {p: live.get(p) for p in paths}

    async def search(pattern: str, path: str) -> list[str]:
        if "/Desktop[" in pattern:
            return ["web/src/desktop/Desktop.test.tsx"]
        return ["web/src/desktop/Desktop.tsx"]

    ask = FakeAsk("nothing that fits", "nothing that fits")
    edits = [{"path": component, "old": "  focused: boolean;", "new": "  focused?: boolean;"}]
    files = [{"path": new_test, "content": "it('x', () => {});\n"}]
    output = "FAIL  src/desktop/nav.test.tsx > x\nTestingLibraryElementError: Unable to find it\n"
    await fix_repair.run_repair(
        ask, read_web, "Chat reset", "s", edits, files, "red", output, search=search
    )
    shown = ask.asked[0][1]["definitions"]
    assert "Desktop.test.tsx, which renders " + component in shown and "desk()" in shown
    assert "interface Props {" in shown and "onClose" in shown
