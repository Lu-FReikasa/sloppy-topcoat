"""A step's answer that defines a function of a web file twice is asked again."""

from topcoat_hub.fix_steps import doubled_definitions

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
