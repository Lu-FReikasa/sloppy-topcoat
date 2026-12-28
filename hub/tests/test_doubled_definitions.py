"""A name a draft defines twice is found before any test run, with both places: a step's answer is
asked again, a repair's answer too, and a finished draft is refused."""

import pytest

from topcoat_hub import draft_checks, fix_repair
from topcoat_hub.doubled_definitions import doubled_definitions
from topcoat_hub.fix_steps import _edit_step_check

PATH = "web/src/talk/scenes.ts"
ONE = "function cube(): Film {\n  return draw;\n}\n"
NEW = "function tesseract(): Film {\n  return draw;\n}\n"


def test_two_definitions_of_one_name_are_named() -> None:
    [found] = doubled_definitions(PATH, ONE + NEW + NEW, ONE)
    assert found.startswith(f"{PATH}:7: tesseract is defined 2 times, also at scenes.ts:4;")
    [found] = doubled_definitions(PATH, NEW + NEW + NEW)
    assert "3 times, also at scenes.ts:1 and scenes.ts:4;" in found


def test_one_new_definition_overloads_and_old_doubles_are_fine() -> None:
    assert not doubled_definitions(PATH, ONE + NEW, ONE)
    overloads = "function at(a: number): void;\nfunction at(a: string): void;\n"
    body = "function at(a: unknown): void {\n  use(a);\n}\n"
    assert not doubled_definitions(PATH, overloads + body)
    assert not doubled_definitions(PATH, NEW + NEW + ONE, NEW + NEW)


def test_what_is_local_or_may_stand_twice_is_no_second_definition() -> None:
    def twice(first: str, second: str) -> list[str]:
        return doubled_definitions(PATH, first + second, first)

    case = 'it("a", () => {\n  const view = render(\n    <A />,\n  );\n});\n'
    assert not twice(case, case)  # each test has its own
    assert not twice("export type Tone = {\n  a: 1;\n};\n", "export const Tone = {\n  a: 1,\n};\n")
    assert not twice("interface A {\n  a: 1;\n}\n", "interface A {\n  b: 1;\n}\n")
    assert not twice('import {\n  type A,\n} from "./a";\n', "export {\n  type A,\n};\n")
    long = "/** a number */\nfunction at(\n  a: number,\n): void;\n"
    body = "function at(a: unknown): void {\n  use(a);\n}\n"
    assert not twice(long, long.replace("number", "string") + body)
    noted = "function at(a: number): void; // one\n"
    assert not twice(noted, noted.replace("number", "string") + body)
    assert not twice("const enum A {\n  X,\n}\n", "const enum B {\n  Y,\n}\n")
    # the parser misreads the regex: the local name seems to go on into the function below
    local = 'it("a", () => {\n  const open = /[({[]/;\n  use(open);\n});\n'
    below = "export function shut() {\n  return 1;\n}\n"
    assert not twice("", local + local + below)
    assert twice(body, body) and twice("const N = 1;\n", "const N = 1;\n")


async def test_a_step_that_doubles_a_function_is_asked_again_and_then_refused() -> None:
    async def read(paths: list[str]) -> dict[str, str | None]:
        return dict.fromkeys(paths)

    def answer(new: str) -> str:
        return f"### {PATH}\n<<<<<<< OLD\n}}\n=======\n}}\n{new}>>>>>>> NEW\n"

    check = _edit_step_check(PATH, {PATH: ONE}, 1, read, [])
    _, bad = await check(answer(NEW + NEW))
    assert len(bad) == 1 and "tesseract is defined 2 times" in bad[0]
    assert (await check(answer(NEW)))[1] == []
    assert (await check(answer(NEW + NEW)))[1]


@pytest.mark.parametrize(
    "again",
    [
        "def a():\n    return 1\n\n\ndef a():\n    return 2\n",
        "class A:\n    def a(self): ...\n    def b(self): ...\n    async def a(self): ...\n",
        # a function's body runs later: it sees the second one only
        "def a(): ...\ndef b():\n    return a()\ndef a(): ...\n",
        '@pytest.mark.parametrize("n", [1])\ndef test_a(n): ...\ndef test_a(): ...\n',
    ],
)
def test_a_python_name_defined_again_before_its_use_is_doubled(again: str) -> None:
    [found] = doubled_definitions("hub/src/topcoat_hub/x.py", again)
    assert "a is defined 2 times, also at x.py:" in found


def test_every_place_of_a_python_name_is_named_also_after_a_use_in_between() -> None:
    one = "def a(): ...\n"
    [found] = doubled_definitions("hub/src/topcoat_hub/x.py", one * 3)
    assert ":3: a is defined 3 times, also at x.py:1 and x.py:2;" in found
    [found] = doubled_definitions("hub/src/topcoat_hub/x.py", one * 2 + "a()\n" + one * 2)
    assert ":5: a is defined 4 times, also at x.py:1 and x.py:2 and x.py:4;" in found


@pytest.mark.parametrize(
    "fine",
    [
        "@overload\ndef a(x: int): ...\n@typing.overload\ndef a(x: str): ...\ndef a(x): ...\n",
        "class A:\n    @property\n    def a(self): ...\n    @a.setter\n    def a(self, v): ...\n",
        "def a(): ...\na = wrap(a)\ndef a(): ...\n",
        "try:\n    def a(): ...\nexcept E:\n    def a(): ...\n",
        "@f.register\ndef _(x: int): ...\n@f.register\ndef _(x: str): ...\n",
        "def a(:\n",  # not Python: told by the syntax check
    ],
)
def test_what_python_may_define_again(fine: str) -> None:
    assert not doubled_definitions("hub/src/topcoat_hub/x.py", fine)


def test_go_methods_of_two_types_and_init_are_no_doubles() -> None:
    path = "node/internal/x/a.go"
    fine = (
        "func (a A) Run() {\n}\n\nfunc (b *B) Run() {\n}\n\nfunc init() {\n}\n\nfunc init() {\n}\n"
    )
    assert not doubled_definitions(path, fine)
    [found] = doubled_definitions(path, fine + "\n// Run again.\nfunc (b B) Run() {\n}\n")
    assert found.startswith(f"{path}:14: B.Run is defined 2 times, also at a.go:4;")


async def test_a_finished_draft_with_a_doubled_name_is_a_problem() -> None:
    async def read(paths: list[str]) -> dict[str, str | None]:
        return dict.fromkeys(paths)

    [found] = await draft_checks.draft_problems({PATH: ONE + NEW + NEW}, read, before={PATH: ONE})
    assert "scenes.ts:7: tesseract is defined 2 times, also at scenes.ts:4;" in found
    # doubled in the live file already: not the draft's
    old = ONE + NEW + NEW
    assert not await draft_checks.draft_problems({PATH: old + "// x\n"}, read, before={PATH: old})


async def test_a_repair_is_told_both_places_and_may_take_one_out() -> None:
    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: ONE if p == PATH else None for p in paths}

    asked: list[str] = []
    # the first answer mends another fault only, the second one takes the doubled function out
    mend = f"### {PATH}\n<<<<<<< OLD\nfunction cube(): Film {{\n=======\nfunction box(): Film {{\n"
    more = f"<<<<<<< OLD\n{NEW}{NEW}=======\n{NEW}>>>>>>> NEW\n"
    answers = [mend + ">>>>>>> NEW\n", mend + ">>>>>>> NEW\n" + more]

    async def ask(_name: str, inputs: dict[str, str]) -> tuple[str, str]:
        asked.append(inputs["hint"])
        return answers[len(asked) - 1], "m"

    edits = [{"path": PATH, "old": ONE, "new": ONE + NEW + NEW}]
    out = await fix_repair.run_repair(ask, read, "t", "s", edits, [], "red", "")
    assert "scenes.ts:7: tesseract is defined 2 times, also at scenes.ts:4;" in asked[1]
    assert out.failed == "" and len(out.edits) == 3
