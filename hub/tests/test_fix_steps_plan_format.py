"""The plan format after measuring run 1.19 (2026-11-27): ``needs`` for the steps a step builds on
(#237), ``where: "new"`` with ``near`` for code that does not exist yet (#238), and a dotted name
that is the end of exactly one symbol's name (#239)."""

import json
from typing import Any

from topcoat_hub import fix_steps as fs

PATH = "hub/src/topcoat_hub/x.py"
CODE = (
    "import re\n\n\n"
    "def parse(text):\n    return text.strip()\n\n\n"
    "class BlockService:\n    def ask(self, text):\n        return parse(text)\n\n\n"
    "class HubBlockPorts:\n    def run(self):\n        return 1\n"
)


def plan(*steps: dict[str, Any]) -> str:
    return json.dumps(
        {
            "summary": "s",
            "steps": [{"path": PATH, "do": "change it", **s} for s in steps],
            "test": {"path": "hub/tests/test_x_new.py", "do": "it fails today"},
        }
    )


def settled(text: str) -> tuple[fs.Plan, list[str]]:
    p, problems = fs.parse_plan(text)
    assert p is not None, problems
    return p, fs.plan_problems(p, {PATH: CODE, "hub/tests/test_x_new.py": None})


def test_needs_names_earlier_steps_and_after_still_works() -> None:
    for key in ("needs", "after"):
        p, problems = settled(plan({"symbol": "parse"}, {"symbol": "BlockService.ask", key: [1]}))
        assert problems == [] and p.steps[1].after == [1], key


def test_a_line_number_in_needs_is_dropped_and_a_later_step_is_moved_first() -> None:
    # live 1.19 (2.16, 2.23): line numbers 482-490 and 46/397 refused the whole plan
    p, problems = settled(plan({"symbol": "parse", "needs": [482, 490]}, {"symbol": "parse"}))
    assert problems == [] and p.steps[0].after == []
    # live 2026-12-11 (2.37): "step 3 builds on step 4" cost a whole run; the hub sorts now
    p2, problems2 = fs.parse_plan(
        plan({"symbol": "BlockService.ask", "needs": [2]}, {"symbol": "parse"})
    )
    assert p2 is not None, problems2
    assert [s.symbol for s in p2.steps] == ["parse", "BlockService.ask"]
    assert p2.steps[1].after == [1]


def test_a_cycle_of_needs_is_still_refused() -> None:
    p, problems = fs.parse_plan(
        plan({"symbol": "parse", "needs": [2]}, {"symbol": "BlockService.ask", "needs": [1]})
    )
    assert p is None and any("comes later" in x for x in problems)


def test_new_code_goes_after_near_or_at_the_end() -> None:
    # live 1.19 (3.3.6): the new function itself was the anchor
    p, problems = settled(
        plan(
            {"symbol": "_obsolete_pages", "where": "new", "near": "parse"},
            {"symbol": "_other_new", "where": "new"},
            {"symbol": "parse", "where": "new"},
        )
    )
    assert problems == []
    first, second, third = p.steps
    assert (first.symbol, first.where, first.anchor) == ("parse", "after", "def parse(text):")
    assert (second.symbol, second.where) == ("", "end")
    assert (third.symbol, third.where) == ("parse", "after")
    assert fs.where_text(first).startswith("new code right after")


def test_new_code_near_a_symbol_that_is_not_there_is_refused_with_names() -> None:
    _, problems = settled(plan({"symbol": "x_new", "where": "new", "near": "nope"}))
    assert problems and "no symbol 'nope'" in problems[0]


def test_a_dotted_name_that_ends_exactly_one_symbol_is_that_symbol() -> None:
    # live 1.19 (2.18): `Service.ask` for `BlockService.ask`
    p, problems = settled(plan({"symbol": "Service.ask"}))
    assert problems == [] and p.steps[0].symbol == "BlockService.ask"
    # another class with the same method name is no match: `Ports.ask` stays refused
    _, problems = settled(plan({"symbol": "Ports.ask"}))
    assert problems and "nearest names" in problems[0]


def test_another_classs_method_of_that_name_is_offered_first_but_not_taken() -> None:
    # live 1.19b (2.18, 2026-11-29): six rounds of `BlockService.ask`; the hint named only
    # BlockService's methods, never `HubBlockPorts.ask`, where the code is
    code = (
        "class HubBlockPorts:\n    async def ask(self, x):\n        return x\n\n\n"
        "class BlockService:\n    def start(self):\n        return 1\n\n"
        "    def stop(self):\n        return 2\n\n    def get(self):\n        return 3\n\n"
        "    def programs(self):\n        return 4\n\n    def runs_of(self):\n        return 5\n"
    )
    p, problems = fs.parse_plan(plan({"symbol": "BlockService.ask"}))
    assert p is not None, problems
    problems = fs.plan_problems(p, {PATH: code, "hub/tests/test_x_new.py": None})
    assert problems and "no symbol 'BlockService.ask'" in problems[0]
    assert problems[0].split("the nearest names: ", 1)[1].startswith("HubBlockPorts.ask")


# --- #982: repeats count once, short class names, symbols the plan makes itself ------------------

SERVICES = ["inventory", "identity", "knowledge", "wiki", "trace", "github", "kb"]


def repeated_plan(dos: list[str], services: list[str] = SERVICES) -> dict[str, Any]:
    """A dispatcher change, a helper, and one step per service."""
    steps = [
        {"path": PATH, "symbol": "parse", "do": "drop the input that repeats the tool's name"},
        {"path": PATH, "symbol": "known", "where": "new", "do": "words for the known inputs"},
    ]
    steps += [
        {
            "path": f"hub/src/topcoat_hub/{name}.py",
            "symbol": f"{name.title()}.run_tool",
            "do": do,
        }
        for name, do in zip(services, dos, strict=True)
    ]
    return {
        "summary": "s",
        "steps": steps,
        "test": {"path": "hub/tests/test_x_new.py", "do": "it fails today"},
    }


def test_the_same_edit_in_seven_files_counts_once() -> None:
    # live (DF4): 9 steps, 7 of them the same line in seven services, "at most 6 steps"
    dos = [f"In `{n.title()}.run_tool` name the known inputs in the error" for n in SERVICES]
    p, problems = fs.parse_plan(json.dumps(repeated_plan(dos)))
    assert problems == [] and p is not None and len(p.steps) == 9
    files: dict[str, str | None] = {PATH: CODE, "hub/tests/test_x_new.py": None}
    for n in SERVICES:
        files[f"hub/src/topcoat_hub/{n}.py"] = (
            f"class {n.title()}Service:\n    def run_tool(self):\n        return 1\n"
        )
    assert fs.plan_problems(p, files) == []
    assert p.steps[2].symbol == "InventoryService.run_tool"
    assert len(p.notes) == 7 and "'InventoryService.run_tool'" in p.notes[0]
    # "as in step 3" is the same change too
    dos = [dos[0], *["the same change as in step 3"] * 6]
    assert fs.parse_plan(json.dumps(repeated_plan(dos)))[1] == []


def test_different_changes_and_repeats_on_one_file_still_count() -> None:
    kinds = ["a column", "a store method", "an API route", "a page", "a test hook", "a job", "docs"]
    _, [problem] = fs.parse_plan(json.dumps(repeated_plan([f"add {k} for the tag" for k in kinds])))
    assert problem.startswith("at most 6 steps, the plan has 9") and "counts once" in problem
    one_file = [{"symbol": f"f{n}", "do": "name the known inputs in the error"} for n in range(7)]
    _, [problem] = fs.parse_plan(plan(*one_file))
    assert problem.startswith("at most 6 steps, the plan has 7: join steps")


def test_repeats_have_a_limit_of_their_own() -> None:
    many = [f"s{chr(97 + n)}" for n in range(fs.MAX_ALL_STEPS)]
    doc = repeated_plan(["name the known inputs in the error"] * len(many), many)
    _, [problem] = fs.parse_plan(json.dumps(doc))
    assert problem.startswith(f"at most {fs.MAX_ALL_STEPS} steps in all")


def test_a_symbol_an_earlier_step_makes_is_found() -> None:
    # live: step 3 "after named_tests", which step 2 creates; refused three times
    makers: list[dict[str, Any]] = [
        {"symbol": "parse", "where": "after", "do": "Neue Funktion `named_tests` für die Tests"},
        {"symbol": "parse", "where": "after", "do": "add a new pure function named_tests(text)"},
        {"symbol": "parse", "where": "after", "do": "named_tests = re.compile(...)"},
        {"symbol": "named_tests", "where": "new", "near": "parse", "do": "finds the tests"},
    ]
    for maker in makers:
        later = {"symbol": "named_tests", "where": "after", "do": "Neue Funktion `solved`"}
        raw = json.loads(plan(maker, later))
        p, problems = settled(json.dumps(raw))
        assert problems == [], maker
        assert (p.steps[1].symbol, p.steps[1].where) == ("named_tests", "after")
        assert p.steps[1].anchor == "def parse(text):"
        # settled and stored, the plan passes the check again when it is carried out
        fs.settled_into(raw["steps"], p)
        assert settled(json.dumps(raw))[1] == [], maker
        # after the first step the code shown is the new function's, wherever it was put
        now = CODE + "\n\ndef named_tests(text):\n    return []\n"
        assert "def named_tests" in fs.code_at(now, p.steps[1], [])
    new_near = {"symbol": "solved", "where": "new", "near": "named_tests", "do": "says so"}
    p, problems = settled(plan(makers[0], new_near))
    assert problems == [] and (p.steps[1].symbol, p.steps[1].where) == ("named_tests", "after")


def test_a_symbol_no_earlier_step_makes_stays_refused() -> None:
    for do in ("call named_tests here", "a new call of named_tests", "new method B.named_tests"):
        _, problems = settled(
            plan({"symbol": "parse", "do": do}, {"symbol": "A.named_tests", "do": "use it"})
        )
        assert problems and "no symbol 'A.named_tests'" in problems[0], do
    # a step that comes later does not help an earlier one
    _, problems = settled(
        plan({"symbol": "named_tests"}, {"symbol": "parse", "do": "new function named_tests"})
    )
    assert problems and "no symbol 'named_tests'" in problems[0]
