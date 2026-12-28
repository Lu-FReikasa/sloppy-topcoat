"""A step's answer that defines a function of a web file twice is asked again."""

from topcoat_hub.fix_steps import _edit_step_check, doubled_definitions

PATH = "web/src/talk/scenes.ts"
ONE = "function cube(): Film {\n  return draw;\n}\n"
NEW = "function tesseract(): Film {\n  return draw;\n}\n"


def test_two_definitions_of_one_name_are_named() -> None:
    found = doubled_definitions({PATH: ONE}, {PATH: ONE + NEW + NEW}, PATH)
    assert len(found) == 1 and found[0].startswith("tesseract is defined 2 times")


def test_one_new_definition_overloads_and_old_doubles_are_fine() -> None:
    assert not doubled_definitions({PATH: ONE}, {PATH: ONE + NEW}, PATH)
    overloads = "function at(a: number): void;\nfunction at(a: string): void;\n"
    body = "function at(a: unknown): void {\n  use(a);\n}\n"
    assert not doubled_definitions({PATH: ""}, {PATH: overloads + body}, PATH)
    assert not doubled_definitions({PATH: NEW + NEW}, {PATH: NEW + NEW + ONE}, PATH)


def test_what_is_local_or_may_stand_twice_is_no_second_definition() -> None:
    def twice(first: str, second: str) -> list[str]:
        return doubled_definitions({PATH: first}, {PATH: first + second}, PATH)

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
    assert len(bad) == 1 and bad[0].startswith("tesseract is defined 2 times")
    assert (await check(answer(NEW)))[1] == []
    assert (await check(answer(NEW + NEW)))[1]
