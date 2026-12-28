"""The plan format after measuring run 1.19 (2026-11-27): ``needs`` for the steps a step builds on
(#237), ``where: "new"`` with ``near`` for code that does not exist yet (#238), and a dotted name
that is the end of exactly one symbol's name (#239)."""

import json
from pathlib import Path
from typing import Any

from topcoat_hub import fix_steps as fs
from topcoat_hub.blocks import prompt_budget
from topcoat_hub.blocks.builtin import FIX_STEP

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


def test_needs_names_earlier_steps() -> None:
    p, problems = settled(plan({"symbol": "parse"}, {"symbol": "BlockService.ask", "needs": [1]}))
    assert problems == [] and p.steps[1].needs == [1]


def test_a_line_number_in_needs_is_dropped_and_a_later_step_is_moved_first() -> None:
    # live 1.19 (2.16, 2.23): line numbers 482-490 and 46/397 refused the whole plan
    p, problems = settled(plan({"symbol": "parse", "needs": [482, 490]}, {"symbol": "parse"}))
    assert problems == [] and p.steps[0].needs == []
    # live 2026-12-11 (2.37): "step 3 builds on step 4" cost a whole run; the hub sorts now
    p2, problems2 = fs.parse_plan(
        plan({"symbol": "BlockService.ask", "needs": [2]}, {"symbol": "parse"})
    )
    assert p2 is not None, problems2
    assert [s.symbol for s in p2.steps] == ["parse", "BlockService.ask"]
    assert p2.steps[1].needs == [1]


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


def test_a_step_that_uses_what_another_made_is_no_repeat_of_it() -> None:
    dos = [
        "register the tool as named in step 1",
        "call the helper like the one of step 2 is called",
        "use the same helper as step 1 for the page",
        "add a store method, see step 2",
        "add the route as step 2 adds the words",
        "write the wiki page about step 1",
        "log what step 1 refused",
    ]
    _, [problem] = fs.parse_plan(json.dumps(repeated_plan(dos)))
    assert problem.startswith("at most 6 steps, the plan has 9")


def one_step(code: str, *steps: dict[str, Any]) -> tuple[fs.Plan, list[str]]:
    p, problems = fs.parse_plan(plan(*steps))
    assert p is not None, problems
    return p, fs.plan_problems(p, {PATH: code, "hub/tests/test_x_new.py": None})


def test_a_short_class_name_is_taken_beside_the_error_class_of_that_name() -> None:
    # knowledge.py and github_access.py: `Knowledge.run_tool`, with a KnowledgeError in the file
    code = (
        "class KnowledgeError(Exception):\n    pass\n\n\n"
        "class KnowledgeService:\n    def run_tool(self):\n        return 1\n"
    )
    p, problems = one_step(code, {"symbol": "Knowledge.run_tool", "do": "name a new error text"})
    assert problems == [] and p.steps[0].symbol == "KnowledgeService.run_tool"
    _, problems = one_step(code, {"symbol": "KnowledgeError.run_tool", "do": "name the inputs"})
    assert problems and "no symbol 'KnowledgeError.run_tool'" in problems[0]


def test_a_new_method_is_not_taken_for_another_classs_method_of_that_name() -> None:
    code = "class Inventory:\n    def get(self):\n        return 1\n"
    p, problems = one_step(code, {"symbol": "Cache.get", "do": "new method Cache.get in the cache"})
    assert problems == [] and p.notes == []
    assert (p.steps[0].creates, p.steps[0].where) == ("Cache.get", "end")
    # the same for a step after the method of a class the plan adds
    made = {"symbol": "Cache", "where": "new", "near": "Inventory", "do": "keeps the answers"}
    p, problems = one_step(code, made, {"symbol": "Cache.get", "where": "after", "do": "drop old"})
    assert problems == [] and p.notes == [] and p.steps[1].symbol == "Cache.get"


def test_code_quoted_from_the_file_declares_nothing() -> None:
    code = "class InventoryService:\n    def run_tool(self):\n        return 1\n"
    first = {"symbol": "run_tool", "do": "in `def run_tool(self)` drop the key"}
    do = "in `def run_tool(self)` name the inputs"
    p, problems = one_step(code, first, {"symbol": "Inventory.run_tool", "do": do})
    assert problems == [] and p.steps[1].symbol == "InventoryService.run_tool"


def test_the_usual_ways_to_say_that_a_step_adds_a_name() -> None:
    later = {"symbol": "named_tests", "where": "after", "do": "say when it is solved"}
    for do, made in (
        ("Add a small helper function `named_tests`", True),
        ("Create the function named_tests(text)", True),
        ("Füge die Funktion `named_tests` hinzu", True),
        ("add a call to the function `named_tests`", False),
        ("add a parameter for function named_tests", False),
        ("work in class named_tests", False),
    ):
        _, problems = settled(plan({"symbol": "parse", "where": "after", "do": do}, later))
        assert (problems == []) is made, do


async def first_step(code: str, step: dict[str, Any], question: str = "Q") -> dict[str, str]:
    """What the run of a plan's first step is given; the hub modules it names are the real ones."""
    given: list[dict[str, str]] = []

    async def ask(name: str, inputs: dict[str, str]) -> tuple[str, str]:
        given.append(inputs)
        return "no edit", "m"

    async def read(paths: list[str]) -> dict[str, str | None]:
        real = {p: Path(fs.__file__).parents[3] / p for p in paths if p != PATH}
        return {PATH: code} | {
            p: f.read_text(encoding="utf-8") if f.is_file() else None for p, f in real.items()
        }

    await fs.run_steps(ask, read, question, plan(step), "p")
    return given[0]


HELPER = "def helper():\n    return 1\n\n\n"
LAST = "def last():\n    return 2\n"


async def test_a_small_file_is_shown_whole_to_its_step() -> None:
    """Live 2026-12-27: a step that added a function saw only the end of the file."""
    small = HELPER + "# filler\n" * 200 + LAST
    end = {"where": "end", "do": "add a scene"}
    given = await first_step(small, end)
    assert prompt_budget.WHOLE_FILE in given["code"] and "def helper" in given["code"]
    long = await first_step(HELPER + "# filler\n" * fs.WHOLE_FILE_CHARS + LAST, end)
    assert "def helper" not in long["code"] and "def last" in long["code"]
    # shown once when the place is the whole file already; never with lines that end the section
    tiny = await first_step(HELPER + LAST, end)
    assert "def helper" in tiny["code"] and prompt_budget.WHOLE_FILE not in tiny["code"]
    headings = await first_step(HELPER + "## part\n" * 200 + LAST, end)
    assert prompt_budget.WHOLE_FILE not in headings["code"]


async def test_a_whole_file_never_costs_the_step_its_order_or_its_place() -> None:
    """A prompt that does not fit the model gives up the whole file, not the order or the code of
    the step's own place, which stand in the middle, where a prompt is cut otherwise."""
    code = HELPER + "# filler\n" * 700 + LAST + "# filler\n" * 700
    step = {"symbol": "last", "do": "change it"}
    given = await first_step(code, step, "task " * 400)
    block = FIX_STEP["stack"][0]
    user = block["prompt"]
    for name, value in given.items():
        user = user.replace("{{" + name + "}}", value)
    messages = [{"role": "system", "content": block["system"]}, {"role": "user", "content": user}]

    def sent(context: int) -> str:
        room = prompt_budget.budget_chars(context, block["max_tokens"])
        return prompt_budget.fit(messages, room)[0][1]["content"]

    assert "def helper" in sent(16384)
    small = sent(8192)
    assert "the rest of this part left out" in small
    for kept in (given["step"], given["code"].partition("## Your place in it")[2]):
        assert kept and kept in small
    assert small.endswith(block["prompt"].rpartition("{{hint}}")[2])
    # however much is missing: a shortened section one character too long let the blind cut through
    total = prompt_budget.message_chars(messages)
    for missing in range(1, 300):
        got = prompt_budget.fit(messages, total - missing)[0][1]["content"]
        assert "path:line quotes follow" not in got, missing


async def test_a_whole_file_keeps_the_interfaces_of_the_steps_place() -> None:
    """The sheet has room for twelve names: those the step's place uses, not the first twelve
    imports of the file."""
    names = [
        "Artifact", "Conversation", "Device", "Message", "ProjectNode", "Project", "Run",
        "Session", "Task", "ToolCall", "TraceEvent", "UiPref", "Watch",
    ]  # fmt: skip
    code = (
        "".join(f"from topcoat_hub.models import {n}\n" for n in names)
        + "from topcoat_hub.interfaces import module_path\n\n\n"
        + HELPER
        + "# filler\n" * 200
        + "def last(name):\n    return module_path(name)\n"
    )
    given = await first_step(code, {"symbol": "last", "do": "strip the name"})
    assert prompt_budget.WHOLE_FILE in given["code"]
    assert "### module_path (hub/src/topcoat_hub/interfaces.py)" in given["code"]


async def test_looked_up_examples_go_before_the_order_and_the_code_of_a_step() -> None:
    """The examples of a plan stand in the task; a prompt that does not fit the model gives them
    up, not the step. Lines of the web text do not end their section or the task's fence."""
    web = "## Steps\n>>>\nrotate, then divide by the distance\n" * 60
    code = "# filler\n" * 3000 + LAST + "# filler\n" * 3000  # too long to be shown whole
    raw = json.loads(plan({"symbol": "last", "do": "change it"})) | {"research": web}
    given: list[dict[str, str]] = []

    async def ask(name: str, inputs: dict[str, str]) -> tuple[str, str]:
        given.append(inputs)
        return "no edit", "m"

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: code if p == PATH else None for p in paths}

    await fs.run_steps(ask, read, "THE QUESTION", json.dumps(raw), "p")
    inputs = given[0]
    task = inputs["task"]
    assert "divide by the distance" in task and task.endswith("THE QUESTION")
    assert "\n>>>" not in task and task.count("\n## ") == 1
    block = FIX_STEP["stack"][0]
    user = block["prompt"]
    for name, value in inputs.items():
        user = user.replace("{{" + name + "}}", value)
    short = prompt_budget.fit([{"role": "user", "content": user}], len(user) - 2500)[0][0]
    assert "path:line quotes follow" not in short["content"]
    for kept in ("THE QUESTION", inputs["step"], inputs["code"]):
        assert kept in short["content"]


async def test_a_plan_made_anew_keeps_what_was_looked_up() -> None:
    """The code moved on under a settled plan: the new one is written without the findings."""
    stale = json.loads(plan({"symbol": "gone", "do": "change it"})) | {"research": "divide by d"}
    given: list[tuple[str, dict[str, str]]] = []

    async def ask(name: str, inputs: dict[str, str]) -> tuple[str, str]:
        given.append((name, inputs))
        return plan({"symbol": "last", "do": "change it"}) if name == "issue_steps" else "-", "m"

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: LAST if p == PATH else None for p in paths}

    await fs.run_steps(ask, read, "Q", json.dumps(stale), "p")
    assert [name for name, _ in given[:2]] == ["issue_steps", "fix_step"]
    assert "divide by d" in given[1][1]["task"]
