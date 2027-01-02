"""A fix in steps (fix_steps.py): the plan's symbols are held against the live code, each step is a
fresh run on the code as the steps before left it, a refused step runs once more with the reason,
and all edits become one draft."""

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import settled
from topcoat_hub import draft_checks
from topcoat_hub import fix_steps as fs
from topcoat_hub import issue_fixes as fx
from topcoat_hub.blocks import prompt_budget
from topcoat_hub.blocks.builtin import FIX_STEP
from topcoat_hub.blocks.engine import RunResult
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.project_store import ProjectStore

CODE = (
    "import re\n\n\n"
    "def check(text):\n    return text or None\n\n\n"
    "def parse(text):\n    return text.strip()\n\n\n"
    "class Service:\n    def run(self, text):\n        value = parse(text)\n        return value\n"
)
LIVE: dict[str, str | None] = {"hub/src/topcoat_hub/x.py": CODE}
PATH = "hub/src/topcoat_hub/x.py"


def plan(**over: Any) -> str:
    doc = {
        "summary": "Leere Texte werden abgelehnt",
        "steps": [
            {"path": PATH, "symbol": "parse", "do": "add a check", "needs": []},
            {"path": PATH, "symbol": "Service.run", "do": "use it", "needs": [1]},
        ],
        "test": {"path": "hub/tests/test_x_empty.py", "do": "an empty text is refused"},
        **over,
    }
    return json.dumps(doc)


def edit(old: str, new: str) -> str:
    return json.dumps({"edits": [{"path": PATH, "old": old, "new": new}], "files": []})


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: LIVE.get(p) for p in paths}


class Asker:
    """Answers in order; keeps what each run was given."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, name: str, inputs: dict[str, Any]) -> tuple[str, str]:
        self.calls.append((name, inputs))
        return self.answers.pop(0), f"model-{len(self.calls)}"


TEST_FILE = json.dumps(
    {"edits": [], "files": [{"path": "hub/tests/test_x_empty.py", "content": "def test(): pass\n"}]}
)


def test_a_plan_is_read_and_its_places_held_against_the_code() -> None:
    p, problems = fs.parse_plan(plan())
    assert problems == [] and p is not None and [s.n for s in p.steps] == [1, 2]
    assert p.steps[1].needs == [1]
    assert fs.plan_problems(p, dict(LIVE)) == []
    # a symbol that is not there, a test file that exists
    bad, _ = fs.parse_plan(plan(steps=[{"path": PATH, "symbol": "parze", "do": "x"}]))
    assert bad is not None
    large = "x" * (fs.WHOLE_FILE_CHARS + 1)  # too large to take the new test in
    problems = fs.plan_problems(bad, {**LIVE, "hub/tests/test_x_empty.py": large})
    assert "no symbol 'parze'" in problems[0] and "parse" in problems[0].split("names:")[1]
    assert any("exists already" in m for m in problems)
    # gpt-oss, live 2026-11-19: a step that names itself is no error
    own, refused = fs.parse_plan(
        plan(steps=[{"path": PATH, "symbol": "parse", "do": "x", "needs": [1]}])
    )
    assert refused == [] and own is not None and own.steps[0].needs == []
    # form: a path outside, no test
    _, problems = fs.parse_plan(
        plan(steps=[{"path": "web/a.ts", "symbol": "a", "do": "x", "needs": [2]}], test={})
    )
    assert len(problems) == 2 and "web/a.ts" in problems[0]


def test_the_older_fields_of_a_step_are_refused_with_the_field_to_use() -> None:
    """One form of a plan (#605): no anchor line, and the steps it builds on only in ``needs``."""
    _, [problem] = fs.parse_plan(plan(steps=[{"path": PATH, "anchor": "def parse(text):",
                                              "do": "x"}]))  # fmt: skip
    assert "name the symbol" in problem
    first = {"path": PATH, "symbol": "check", "do": "x"}
    _, [problem] = fs.parse_plan(plan(steps=[first, {**first, "symbol": "parse", "after": [1]}]))
    assert problem.startswith("step 2") and "in needs, not in after" in problem


def test_a_stored_plan_is_read_in_todays_form() -> None:
    """Plans filed before ``needs`` and with the anchor the hub once wrote beside the symbol."""
    old = {
        "summary": "s",
        "steps": [
            {"path": PATH, "symbol": "check", "anchor": "def check(text):", "do": "a", "after": []},
            {"path": PATH, "symbol": "parse", "anchor": "def parse(text):", "do": "b",
             "after": [1]},
            {"path": PATH, "where": "end", "anchor": "return value", "do": "c", "needs": [2],
             "after": [1]},
        ],
        "test": {"path": "hub/tests/test_x_empty.py", "do": "t"},
    }  # fmt: skip
    new = fs.current_form(old)
    assert not any({"anchor", "after"} & set(s) for s in new["steps"])
    assert "after" in old["steps"][1]  # the stored row itself is not changed
    p, problems = fs.parse_plan(json.dumps(new))
    assert problems == [] and p is not None and [s.needs for s in p.steps] == [[], [1], [2]]
    assert fs.current_form(new) == new
    # only an anchor: no symbol can be made of it, so the plan is refused with what to give
    bare = fs.current_form({**old, "steps": [{"path": PATH, "anchor": "def f():", "do": "x"}]})
    assert "name the symbol" in fs.parse_plan(json.dumps(bare))[1][0]


@pytest.mark.asyncio
async def test_each_step_sees_the_code_as_the_steps_before_left_it() -> None:
    """Step 2 quotes the line step 1 wrote: held against the live file it would be refused."""
    asker = Asker(
        [
            edit(
                "def parse(text):\n    return text.strip()",
                "def parse(text):\n    return check(text.strip())",
            ),
            # the first answer of step 2 misquotes; the second gets the reason and the real lines
            edit("    value = parse(txt)", "x"),
            edit("        value = parse(text)\n", "        value = parse(text) or None\n"),
            TEST_FILE,
        ]
    )
    out = await fs.run_steps(asker, read, "Leere Texte", plan(), "planner-model")
    assert out.failed == "" and len(out.edits) == 2 and out.files[0]["path"].endswith("x_empty.py")
    # step 2 was shown the code with step 1 applied, and the diff of step 1
    step2 = asker.calls[1][1]
    assert "return check(text.strip())" in step2["code"] and "+    return check" in step2["done"]
    retry = asker.calls[2][1]
    assert "REFUSED" in retry["hint"] and "value = parse(text)" in retry["hint"]
    # the edits in order apply to the live code
    _, problems, after = fx.check_edits(out.edits, dict(LIVE))
    assert problems == [] and "parse(text) or None" in after[PATH] and "check(" in after[PATH]
    assert out.log[0] == "Plan (planner-model): ok"
    assert out.log[2].endswith("ok im 2. Versuch") and out.log[-1].startswith("Test (")


def test_a_step_answers_in_marker_blocks_code_with_quotes_survives() -> None:
    """Live 2026-11-19: a step's JSON broke on the escaping of a docstring and kept no edit."""
    answer = (
        "<<<<<<< OLD\n    def run(self, text):\n        value = parse(text)\n=======\n"
        '    def run(self, text):\n        """A "quoted" docstring."""\n'
        "        value = parse(text)\n>>>>>>> NEW\n"
    )
    edits, files, problems = fs.read_answer(answer, PATH)
    assert problems == [] and files == [] and edits[0]["path"] == PATH
    assert '"""A "quoted" docstring."""' in edits[0]["new"]
    _, misfit, after = fx.check_edits(edits, dict(LIVE))
    assert misfit == [] and after[PATH].count('"""') == 2
    test = fs.read_answer("<<<<<<< FILE\ndef test_x():\n    pass\n>>>>>>> END", "hub/tests/t.py")
    assert test == ([], [{"path": "hub/tests/t.py", "content": "def test_x():\n    pass\n"}], [])
    # the path and a marker written into the content are dropped (gpt-oss, live)
    junk = "<<<<<<< FILE\nhub/tests/t.py\n=======\nimport uuid\n>>>>>>> END"
    assert fs.read_answer(junk, "hub/tests/t.py")[1][0]["content"] == "import uuid\n"
    # a block left open, and an answer in the old JSON form
    assert "no '>>>>>>> NEW'" in fs.read_answer("<<<<<<< OLD\nx\n=======\ny", PATH)[2][0]
    assert fs.read_answer(edit("a", "b"), PATH)[0] == [{"path": PATH, "old": "a", "new": "b"}]


@pytest.mark.asyncio
async def test_a_plan_that_misses_the_code_is_planned_once_more_with_the_reason() -> None:
    wrong = plan(steps=[{"path": PATH, "symbol": "parze", "do": "x"}])
    good = plan(steps=[{"path": PATH, "symbol": "parse", "do": "x"}])
    asker = Asker([good, edit("    return text.strip()", "    return text"), TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", wrong, "p")
    assert out.failed == "" and asker.calls[0][0] == "issue_steps"
    assert (
        "ABGELEHNT" in asker.calls[0][1]["question"] and "'parze'" in asker.calls[0][1]["question"]
    )
    # twice wrong: no steps run at all
    asker = Asker([wrong])
    out = await fs.run_steps(asker, read, "Frage", wrong, "p")
    assert out.failed.startswith("der Plan passt nicht") and len(asker.calls) == 1
    # a second answer that is no plan at all is shown
    asker = Asker(["Ich kann das nicht planen."])
    out = await fs.run_steps(asker, read, "Frage", wrong, "p")
    assert "Ich kann das nicht planen." in out.failed


@pytest.mark.asyncio
async def test_a_refused_plan_is_kept_whole_in_the_log_and_short_in_the_error() -> None:
    wrong = plan(steps=[{"path": PATH, "symbol": "parze", "do": "x"}])
    prose = "Ich kann das so nicht planen, weil " + "die Datei viel zu lang ist. " * 60
    out = await fs.run_steps(Asker([prose]), read, "Frage", wrong, "p")
    logged = [line for line in out.log if line.startswith(fs.REFUSED_ANSWER)]
    # both refused answers: the first plan and the second answer, the second one whole
    assert len(logged) == 2 and logged[0] == fs.REFUSED_ANSWER + wrong.strip()
    assert logged[1] == fs.REFUSED_ANSWER + prose.strip()
    assert prose.strip() not in out.failed and len(out.failed) < 1000
    huge = "x" * (fs.MAX_REFUSED_ANSWER + 50)
    assert fs._refused_answer(huge).endswith("(50 more characters)")


@pytest.mark.asyncio
async def test_a_repair_builds_on_the_red_draft() -> None:
    """Live 2026-11-19: issue 2.7's first draft had the right code and a wrong test; the repair,
    planned anew, threw the code away. A repair keeps the draft's edits and may be only a test."""
    first = {"path": PATH, "old": "    return text.strip()\n", "new": "    return check(text)\n"}
    old_test = {"path": "hub/tests/test_x_empty.py", "content": "broken\n"}
    only_test = plan(steps=[])
    asker = Asker([TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", only_test, "p", base=([first], [old_test]))
    assert out.failed == "" and out.edits == [first]
    assert out.files == [{"path": "hub/tests/test_x_empty.py", "content": "def test(): pass\n"}]
    assert "return check(text)" in asker.calls[0][1]["done"]  # the test sees the draft's change
    # a repair step sees the code with the draft applied
    step = plan(steps=[{"path": PATH, "symbol": "parse", "do": "strip it"}])
    asker = Asker([edit("    return check(text)", "    return check(text.strip())"), TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", step, "p", base=([first], [old_test]))
    assert out.failed == "" and len(out.edits) == 2
    _, problems, after = fx.check_edits(out.edits, dict(LIVE))
    assert problems == [] and "check(text.strip())" in after[PATH]
    # a step whose work the draft did already says NOTHING and is passed (live 2026-11-19)
    again = plan(steps=[{"path": PATH, "symbol": "parse", "do": "call check"}])
    asker = Asker(["NOTHING", TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", again, "p", base=([first], [old_test]))
    assert out.failed == "" and out.edits == [first] and "nichts zu tun" in out.log[-2]
    # without a draft a plan with no steps is still refused
    assert fs.parse_plan(only_test)[1] == ["the plan has no steps"]


@pytest.mark.asyncio
async def test_a_step_that_misses_twice_ends_the_fix_with_its_reason() -> None:
    asker = Asker(
        [
            edit("nope", "x"),
            json.dumps({"edits": [{"path": "hub/other.py", "old": "a", "new": "b"}]}),
        ]
    )
    out = await fs.run_steps(asker, read, "Frage", plan(), "p")
    assert out.failed.startswith("Schritt 1") and "must change" in out.failed and out.edits == []
    assert "die letzte Antwort begann mit" in out.failed and "hub/other.py" in out.failed


# --- through the project: a run of issue_steps becomes one draft ----------------------------------


class StepBlocks:
    """issue_steps / fix_step runs that answer from a list."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = answers
        self.started: list[tuple[str, dict[str, Any]]] = []

    def programs(self) -> dict[str, dict[str, Any]]:
        from topcoat_hub.blocks.builtin import PROGRAMS

        return PROGRAMS

    def start(self, user: Any, program: dict[str, Any], inputs: dict[str, Any]) -> Any:
        self.started.append((program["name"], inputs))
        result = RunResult(status="ok", vars={"draft": self.answers.pop(0)}, authors={"draft": "m"})
        task: asyncio.Future[None] = asyncio.get_event_loop().create_future()
        task.set_result(None)
        return SimpleNamespace(result=result, task=task)


class LiveTools:
    node = uuid.uuid4()

    async def proposable_tools(self, caller: Any) -> list[dict[str, Any]]:
        return [{"capability": "repo.edit", "node_id": str(self.node)}]

    async def invoke(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
        text = LIVE.get(data.get("path", "")) if cap == "repo.read" else None
        if text is None:
            return {"ok": False, "error": {"message": "not a file of this repository"}}
        return {"ok": True, "output": {"text": text.rstrip("\n"), "end_line": 11}}


@pytest.mark.asyncio
async def test_a_run_of_issue_steps_becomes_one_draft(client: TestClient) -> None:
    from topcoat_hub.models import AgentTask
    from topcoat_hub.project_events import PERSON
    from topcoat_hub.project_runs import RunService

    sm = client.app.state.sessionmaker
    store = ProjectStore(sm)
    project = await store.create_project(USER, title=f"Steps {uuid.uuid4().hex[:6]}")
    issue = await store.create_node(
        USER, project.id, kind="task", title="Leere Texte",
        body="Art: issue\n", fields={"run": {"application": "dev", "result": ["Diagnose"]}},
    )  # fmt: skip
    runs = RunService(sm, SimpleNamespace(), PERSON)
    service = fx.FixService(sm, LiveTools(), SimpleNamespace(fix_spool_dir=""))
    runs.fixes = service
    runs.blocks = StepBlocks(
        [
            edit(
                "def parse(text):\n    return text.strip()",
                "def parse(text):\n    return check(text)",
            ),
            edit("    return check(text)", "    return check(text.strip())"),
            TEST_FILE,
        ]
    )
    task_id = uuid.uuid4()
    async with sm() as db:
        db.add(AgentTask(id=task_id, user_id=USER, prompt="fix", title="fix", status="done"))
        await db.commit()
    await runs._store.set_run(USER, issue.id, status="in_progress", task_id=task_id, reason="x")
    text, problems = await runs._fix_in_steps(USER, task_id, plan(), "planner")
    assert problems == [] and "**Schritte:**" in text and "in der Werkstatt getestet" in text
    assert [name for name, _ in runs.blocks.started] == ["fix_step"] * 3
    [fix] = await service.of_issue(USER, issue.id)
    assert (
        fix.state == "draft" and len(fix.edits) == 2 and fix.files[0]["path"].endswith("empty.py")
    )
    await settled(service)


EMPTY_PATH = "hub/src/topcoat_hub/x_empty.py"
EMPTY_CODE = "def is_empty(text):\n    return not text\n"


def new_file(path: str, content: str) -> str:
    return json.dumps({"edits": [], "files": [{"path": path, "content": content}]})


def three_steps() -> str:
    """An edit, a new module, and a step that the tests let fail."""
    return plan(
        steps=[
            {"path": PATH, "symbol": "parse", "do": "call check"},
            {"path": EMPTY_PATH, "where": "file", "do": "write is_empty"},
            {"path": PATH, "symbol": "Service.run", "do": "use it"},
        ]
    )


FIRST_EDIT = edit("    return text.strip()", "    return check(text)")


@pytest.mark.asyncio
async def test_what_fitted_before_a_failed_step_is_kept_and_built_on() -> None:
    asker = Asker(
        [FIRST_EDIT, new_file(EMPTY_PATH, EMPTY_CODE), edit("nope", "x"), edit("no", "x")]
    )
    half = await fs.run_steps(asker, read, "Frage", three_steps(), "p")
    assert half.failed.startswith("Schritt 3") and len(half.edits) == 1
    assert half.files == [{"path": EMPTY_PATH, "content": EMPTY_CODE}]
    base = (half.edits, half.files)
    # the next plan has the missing step only: it and the test are shown what stands already
    rest = plan(steps=[{"path": PATH, "symbol": "Service.run", "do": "use it"}])
    asker = Asker([edit("value = parse(text)", "value = parse(text) or None"), TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", rest, "p", base=base)
    assert out.failed == "" and len(out.edits) == 2
    assert [f["path"] for f in out.files] == [EMPTY_PATH, "hub/tests/test_x_empty.py"]
    for _, inputs in asker.calls:
        assert "def is_empty(text):" in inputs["done"] and "return check(text)" in inputs["done"]
    # a step on the new module writes it again, from the text it has, and replaces it
    longer = EMPTY_CODE + "\n\ndef is_full(text):\n    return bool(text)\n"
    again = plan(steps=[{"path": EMPTY_PATH, "symbol": "is_empty", "do": "add is_full"}])
    asker = Asker([new_file(EMPTY_PATH, longer), TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", again, "p", base=base)
    assert "def is_empty(text):" in asker.calls[0][1]["code"]
    assert out.failed == "" and out.files[0] == {"path": EMPTY_PATH, "content": longer}
    assert len(out.files) == 2 and out.edits == half.edits
    # a plan that does not fit twice does not lose it either
    wrong = plan(steps=[{"path": PATH, "symbol": "nothing_like_it", "do": "x"}])
    out = await fs.run_steps(Asker([wrong]), read, "Frage", wrong, "p", base=base)
    assert out.failed.startswith("der Plan passt nicht") and (out.edits, out.files) == base


@pytest.mark.asyncio
async def test_the_next_draft_builds_on_the_steps_that_fitted(client: TestClient) -> None:
    """Step 3 of a run misses twice: the next run is a plan (no repair of half a fix), and its
    draft holds the edit and the new module of the steps before."""
    from topcoat_hub.models import AgentTask
    from topcoat_hub.project_events import PERSON
    from topcoat_hub.project_runs import RunService

    sm = client.app.state.sessionmaker
    store = ProjectStore(sm)
    project = await store.create_project(USER, title=f"Steps {uuid.uuid4().hex[:6]}")
    issue = await store.create_node(
        USER, project.id, kind="task", title="Leere Texte",
        body="Art: issue\n", fields={"run": {"application": "dev", "result": ["Diagnose"]}},
    )  # fmt: skip
    runs = RunService(sm, SimpleNamespace(), PERSON)
    service = fx.FixService(sm, LiveTools(), SimpleNamespace(fix_spool_dir=""))
    runs.fixes = service
    started: list[dict[str, Any]] = []

    async def start_node(user_id: Any, node_id: Any, **kw: Any) -> None:
        started.append(kw)

    service.runs = SimpleNamespace(start_node=start_node)

    async def run(parent: uuid.UUID | None, doc: str, answers: list[str]) -> uuid.UUID:
        task_id = uuid.uuid4()
        async with sm() as db:
            db.add(AgentTask(id=task_id, user_id=USER, prompt="fix", title="fix", status="done",
                             parent_run_id=parent,
                             diagnosis={"program": "issue_steps"}))  # fmt: skip
            await db.commit()
        await runs._store.set_run(USER, issue.id, status="in_progress", task_id=task_id, reason="x")
        runs.blocks = StepBlocks(answers)
        await runs._fix_in_steps(USER, task_id, doc, "planner")
        await runs._store.set_run(USER, issue.id, status="in_review", task_id=task_id, reason="x")
        return task_id

    first = await run(
        None,
        three_steps(),
        [FIRST_EDIT, new_file(EMPTY_PATH, EMPTY_CODE), edit("nope", "x"), edit("no", "x")],
    )
    # as the end of the run does it, with the row from before the refusal
    await service.next_draft(*runs._refused_fixes.pop(first))
    [following] = started
    assert following["program"] == "issue_steps" and following["parent_run"] == first
    feedback = (await store.get_node(USER, issue.id)).next_iteration["feedback"]
    assert "bleiben" in feedback and "is_empty" in feedback
    assert "alle nach ihm" in feedback  # the steps after the third were never carried out
    assert "wird er abgelehnt" not in feedback  # the file of step 3 may keep what stands in it

    rest = plan(steps=[{"path": PATH, "symbol": "Service.run", "do": "use it"}])
    await run(first, rest, ["NOTHING", TEST_FILE])  # step 3 was not needed after all
    fix = (await service.of_issue(USER, issue.id))[-1]
    assert fix.state == "draft", fix.error
    assert "return check(text)" in fix.edits[0]["new"]
    assert [f["path"] for f in fix.files] == [EMPTY_PATH, "hub/tests/test_x_empty.py"]
    await settled(service)

    # a run that does not follow the half-made draft was told nothing of it: it starts afresh
    await service.discard(USER, fix.id)
    alone = await run(
        None, rest, [edit("value = parse(text)", "value = parse(text) or 1"), TEST_FILE]
    )
    fix = (await service.of_issue(USER, issue.id))[-1]
    assert fix.run_id == alone and len(fix.edits) == 1 and len(fix.files) == 1
    await settled(service)


@pytest.mark.asyncio
async def test_a_kept_module_may_import_what_the_missing_step_adds() -> None:
    """The new module of step 2 imports a function that step 3 adds, and step 3 fails: the module
    stays, although its import finds nothing yet."""
    code = (
        "from topcoat_hub.x import is_blank\n\n\ndef is_empty(text):\n    return is_blank(text)\n"
    )
    asker = Asker([FIRST_EDIT, new_file(EMPTY_PATH, code), edit("nope", "x"), edit("no", "x")])
    half = await fs.run_steps(asker, read, "Frage", three_steps(), "p")
    rest = plan(steps=[{"path": PATH, "symbol": "parse", "where": "before", "do": "add is_blank"}])
    blank = "def is_blank(text):\n    return not text\n\n\ndef parse(text):"
    asker = Asker([edit("def parse(text):", blank), TEST_FILE])
    base = (half.edits, half.files)
    out = await fs.run_steps(asker, read, "Frage", rest, "p", base=base)
    assert out.failed == "" and out.files[0] == {"path": EMPTY_PATH, "content": code}
    assert not any("verworfen" in line or "Statische" in line for line in out.log)


@pytest.mark.asyncio
async def test_half_made_drafts_end_and_a_start_by_hand_is_told_nothing_of_them(
    client: TestClient,
) -> None:
    """Runs that follow each other and all stop half way: after AUTO_RETRIES of them the person
    decides. A next run that could not start leaves no order behind that says the edits stay."""
    from topcoat_hub.models import AgentTask

    sm = client.app.state.sessionmaker
    store = ProjectStore(sm)
    project = await store.create_project(USER, title=f"Steps {uuid.uuid4().hex[:6]}")
    issue = await store.create_node(
        USER, project.id, kind="task", title="Leere Texte",
        body="Art: issue\n", fields={"run": {"application": "dev", "result": ["Diagnose"]}},
    )  # fmt: skip
    service = fx.FixService(sm, LiveTools(), SimpleNamespace(fix_spool_dir=""))
    started: list[Any] = []
    refuse = False

    async def start_node(user_id: Any, node_id: Any, **kw: Any) -> None:
        if refuse:
            raise RuntimeError("no model")
        started.append(kw["program"])

    service.runs = SimpleNamespace(start_node=start_node)
    parent = None
    faults = ["KeyError: 'one'", "ValueError: two", "TypeError: three", "OSError: four"]
    for n, fault in enumerate(faults):
        run = uuid.uuid4()
        async with sm() as db:
            db.add(AgentTask(id=run, user_id=USER, prompt="fix", title="fix", status="done",
                             parent_run_id=parent,
                             diagnosis={"program": "issue_steps"}))  # fmt: skip
            await db.commit()
        edits = [{"path": PATH, "old": "a", "new": f"b{n}"}]
        fix = await service.create(USER, issue.id, run, "s", edits, [])
        why = f"Schritt 2 ({PATH}) passte zweimal nicht: {fault}"
        await service.refuse_draft(fix.id, why)
        await service.next_draft(fix, why)
        parent = run
    assert started == ["issue_steps"] * fx.AUTO_RETRIES

    refuse = True
    async with sm() as db:
        (await db.get(AgentTask, parent)).parent_run_id = None  # a row of its own again
        await db.commit()
    await service.next_draft(fix, why)
    assert (await store.get_node(USER, issue.id)).next_iteration is None


def test_a_test_file_among_the_steps_becomes_the_plans_test() -> None:
    """Live 2026-11-21 (issue 2.10): gpt-oss put the new GUI test among the steps four times and
    named a Python test for a change of web/ only; the plan was refused each time."""
    doc = {
        "summary": "collapse",
        "steps": [
            {"path": "web/src/project/ProjectPage.tsx", "symbol": "a", "do": "collapse"},
            {"path": "web/src/project/ListView.tsx", "symbol": "b", "do": "count", "needs": [1]},
            {"path": "web/src/project/collapse.test.tsx", "symbol": "N/A", "do": "renders 5"},
        ],
        "test": {"path": "hub/tests/test_collapse.py", "do": "python"},
    }
    plan, problems = fs.parse_plan(json.dumps(doc))
    assert problems == [] and plan is not None
    assert [s.path for s in plan.steps] == [
        "web/src/project/ProjectPage.tsx", "web/src/project/ListView.tsx",
    ]  # fmt: skip
    assert plan.test_path == "web/src/project/collapse.test.tsx" and plan.test_do == "renders 5"


def test_a_test_step_in_the_middle_keeps_the_needs_of_the_others() -> None:
    doc = {
        "steps": [
            {"path": "hub/src/topcoat_hub/a.py", "symbol": "x", "do": "one"},
            {"path": "hub/tests/test_new.py", "symbol": "y", "do": "the test"},
            {"path": "hub/src/topcoat_hub/b.py", "symbol": "z", "do": "two", "needs": [1]},
        ],
        "test": {"path": "hub/tests/test_given.py", "do": "given"},
    }
    plan, problems = fs.parse_plan(json.dumps(doc))
    assert problems == [] and plan is not None
    assert [(s.n, s.needs) for s in plan.steps] == [(1, []), (2, [1])]
    assert plan.test_path == "hub/tests/test_given.py"  # a valid test of the plan stays


def test_a_plan_the_person_gave_may_have_finer_steps() -> None:
    """Live 2026-11-21: the plan of issue 2.10 needed ten small steps; six is the models' limit."""
    steps = [{"path": PATH, "symbol": f"f{n}", "do": "x"} for n in range(1, 11)]
    doc = {"summary": "s", "steps": steps, "test": {"path": "hub/tests/test_x.py", "do": "t"}}
    _plan, [problem] = fs.parse_plan(json.dumps(doc))
    # live 2026-12-18, 2.56: the bare limit was refused twice; the refusal says what to join
    assert problem.startswith(f"at most {fs.MAX_FIX_STEPS} steps, the plan has 10: join steps")
    assert f"{PATH} (steps 1, 2, 3, 4, 5, 6, 7, 8, 9, 10)" in problem
    plan, problems = fs.parse_plan(json.dumps({**doc, "given": True}))
    assert problems == [] and plan is not None and len(plan.steps) == 10


# --- symbols instead of anchors (plan step 1.10, code_symbols.py) ---------------------------------

HUB_SRC = fs.__file__.rsplit("fix_steps.py", 1)[0]


def _live(*rels: str) -> dict[str, str | None]:
    """Real files of the hub as the live code (the refused plans of 2026-11-23 were about them)."""
    out: dict[str, str | None] = {}
    for rel in rels:
        with open(HUB_SRC + rel, encoding="utf-8") as f:
            out["hub/src/topcoat_hub/" + rel] = f.read()
    return out


def _symbol_plan(steps: list[dict[str, Any]]) -> fs.Plan:
    p, problems = fs.parse_plan(
        json.dumps({"summary": "s", "steps": steps, "test": {"path": "hub/tests/test_new_x.py",
                                                            "do": "it holds"}})
    )  # fmt: skip
    assert problems == [] and p is not None, problems
    return p


def test_the_refused_plans_of_2026_11_23_as_symbol_plans_are_taken() -> None:
    """2.18.3 named "147-148" as places, 2.16.1 a call that stands three times and an import
    line it remembered wrong, 2.19.3 line numbers again: by symbol they all fit."""
    svc = "hub/src/topcoat_hub/blocks/service.py"
    api = "hub/src/topcoat_hub/api/project.py"
    runs = "hub/src/topcoat_hub/project_runs.py"
    files = _live("blocks/service.py", "api/project.py", "project_runs.py")
    plan_218 = _symbol_plan([{"path": svc, "symbol": "HubBlockPorts.ask", "where": "in",
                              "do": "a cut answer is asked once more elsewhere"}])  # fmt: skip
    plan_216 = _symbol_plan([
        {"path": api, "symbol": "iterate_node", "do": "ProgramsBusy answers 429"},
        {"path": api, "symbol": "imports", "do": "import ProgramsBusy"},
    ])  # fmt: skip
    plan_219 = _symbol_plan([{"path": runs, "symbol": "_finish_checklist", "where": "in",
                              "do": "keep rows whose second look did not run"}])  # fmt: skip
    for p in (plan_218, plan_216, plan_219):
        assert fs.plan_problems(p, files) == []
    # the hub settles the names as the file has them, the anchor is the symbol's head line
    assert plan_219.steps[0].symbol == "RunService._finish_checklist"
    assert plan_219.steps[0].anchor.startswith("async def _finish_checklist(")
    assert plan_216.steps[1].anchor.startswith(("from ", "import "))
    # the step is shown the whole symbol, not 60 lines around a guess
    code = fs.code_at(files[svc] or "", plan_218.steps[0], [])
    assert "async def ask(" in code and "return text, model" in code
    assert "in `HubBlockPorts.ask`" not in fs.plan_text(plan_218)  # the words, not the code
    assert "inside `HubBlockPorts.ask`" in fs.plan_text(plan_218)


def test_a_symbol_that_is_not_there_names_the_nearest_ones() -> None:
    p = _symbol_plan([{"path": PATH, "symbol": "Service.runn", "do": "x"}])
    [problem] = fs.plan_problems(p, dict(LIVE))
    assert "no symbol 'Service.runn'" in problem and "Service.run" in problem
    assert not any(ch.isdigit() for ch in problem.split("nearest names:")[1])  # names, no lines
    end = _symbol_plan([{"path": PATH, "where": "end", "do": "add a helper"}])
    assert fs.plan_problems(end, dict(LIVE)) == [] and end.steps[0].anchor == "return value"


def test_replace_symbol_writes_a_small_function_whole() -> None:
    answer = (
        "<<<<<<< REPLACE SYMBOL parse\n"
        "def parse(text):\n    if not text:\n        raise ValueError\n    return text.strip()\n"
        ">>>>>>> END\n"
    )
    edits, files, problems = fs.read_answer(answer, PATH)
    assert problems == [] and files == [] and edits[0]["symbol"] == "parse"
    plain, problems = fs.symbol_edits(edits, CODE, PATH)
    assert problems == [] and plain[0]["old"] == "def parse(text):\n    return text.strip()\n"
    _, misfit, after = fx.check_edits(plain, dict(LIVE))
    assert misfit == [] and "raise ValueError" in (after[PATH] or "")
    long = "def big():\n" + "    x = 1\n" * 100
    _, problems = fs.symbol_edits(
        [{"path": PATH, "symbol": "big", "new": "def big():\n    pass\n"}], long, PATH
    )
    assert problems and "OLD/NEW" in problems[0]


@pytest.mark.asyncio
async def test_a_symbol_step_runs_with_replace_symbol() -> None:
    sym_plan = json.dumps({
        "summary": "Leere Texte werden abgelehnt",
        "steps": [{"path": PATH, "symbol": "parse", "where": "in", "do": "refuse empty"}],
        "test": {"path": "hub/tests/test_x_empty.py", "do": "an empty text is refused"},
    })  # fmt: skip
    asker = Asker([
        "<<<<<<< REPLACE SYMBOL parse\ndef parse(text):\n    if not text:\n        raise "
        "ValueError\n    return text.strip()\n>>>>>>> END\n",
        TEST_FILE,
    ])  # fmt: skip
    out = await fs.run_steps(asker, read, "Leere Texte", sym_plan, "planner-model")
    assert out.failed == "" and len(out.edits) == 1
    step = asker.calls[0][1]
    assert "inside `parse`" in step["step"] and "def parse(text):" in step["code"]


# --- a test file that exists takes the new test in; a large one gets a free name (1.15) -----------


@pytest.mark.asyncio
async def test_a_test_file_that_exists_is_extended_and_a_large_one_gets_the_next_name() -> None:
    large = "x" * (fs.WHOLE_FILE_CHARS + 1)
    live = {
        "hub/tests/test_x.py": large,
        "hub/tests/test_x_2.py": "old",
        "hub/tests/test_s.py": "s",
    }

    async def read_live(paths: list[str]) -> dict[str, str | None]:
        return {p: live.get(p) for p in paths}

    assert await fs.free_test_path("hub/tests/test_new.py", read_live) == (
        "hub/tests/test_new.py",
        "",
    )
    small, note = await fs.free_test_path("hub/tests/test_s.py", read_live)
    assert small == "hub/tests/test_s.py" and "ergänzt" in note
    path, note = await fs.free_test_path("hub/tests/test_x.py", read_live)
    assert path == "hub/tests/test_x_3.py" and "test_x.py gibt es schon" in note
    assert fs._numbered("web/src/a/Panel.test.tsx", 2) == "web/src/a/Panel2.test.tsx"
    # in a plan: no refusal either way
    for named, taken in (("test_x.py", "test_x_3.py"), ("test_s.py", "test_s.py")):
        raw = json.loads(plan(test={"path": f"hub/tests/{named}", "do": "t"}))
        p, _ = fs.parse_plan(json.dumps(raw))
        assert p is not None
        await fs.settle_test(p, raw, read_live)
        assert p.test_path == raw["test"]["path"] == f"hub/tests/{taken}"
        assert fs.plan_problems(p, {**LIVE, **(await read_live([p.test_path]))}) == []


@pytest.mark.asyncio
async def test_the_new_test_goes_into_the_existing_file_which_keeps_its_tests() -> None:
    old = "def test_old() -> None:\n    assert True\n"
    test_path = "hub/tests/test_old.py"
    only_new = "<<<<<<< FILE\ndef test_new() -> None:\n    assert 1\n>>>>>>> END"
    both = f"<<<<<<< FILE\n{old}\n\ndef test_new() -> None:\n    assert 1\n>>>>>>> END"
    answers = ["NOTHING", "NOTHING", only_new, both]
    seen: list[dict[str, str]] = []

    async def ask(name: str, inputs: dict[str, Any]) -> tuple[str, str]:
        seen.append(inputs)
        return answers.pop(0), "m"

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: {**LIVE, test_path: old}.get(p) for p in paths}

    out = await fs.run_steps(ask, read, "q", plan(test={"path": test_path, "do": "t"}), "p")
    assert out.failed == "" and out.files == []
    [edit] = [e for e in out.edits if e["path"] == test_path]
    assert edit["old"] == old and "def test_old" in edit["new"] and "def test_new" in edit["new"]
    assert "EXISTING test file" in seen[-1]["step"] and old in seen[-1]["code"]
    assert "loses tests it has (test_old)" in seen[-1]["hint"]


@pytest.mark.asyncio
async def test_an_existing_test_file_may_be_extended_with_an_edit_block() -> None:
    """Live 2027-01-01, issue 2.88: asked to extend, the model answered twice with an edit."""
    old = "def test_old() -> None:\n    assert True\n"
    test_path = "hub/tests/test_old.py"
    edit_block = (
        "<<<<<<< OLD\n    assert True\n=======\n    assert True\n\n\n"
        "def test_new() -> None:\n    assert 1\n>>>>>>> NEW"
    )
    answers = ["NOTHING", "NOTHING", edit_block]

    async def ask(name: str, inputs: dict[str, Any]) -> tuple[str, str]:
        return answers.pop(0), "m"

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: {**LIVE, test_path: old}.get(p) for p in paths}

    out = await fs.run_steps(ask, read, "q", plan(test={"path": test_path, "do": "t"}), "p")
    assert out.failed == "" and answers == []
    [edit] = [e for e in out.edits if e["path"] == test_path]
    assert edit["old"] == old and edit["new"].startswith(old)
    assert "def test_new" in edit["new"]


def test_the_test_step_sees_what_uses_the_changed_function() -> None:
    """Live 2027-01-01, issue 2.88: the changed function was not exported."""
    text = (
        "function smoke(x: number) {\n  return x;\n}\n\n"
        "function plume() {\n  return smoke(1);\n}\n\n"
        "export function draw() {\n  return plume();\n}\n\n"
        "export function other() {\n  return 0;\n}\n"
    )
    path = "web/src/a.ts"
    step = fs.Step(n=1, path=path, symbol="smoke", anchor="", do="d", where="in")
    [shown] = fs.related_sections(fs.Plan("s", [step], "web/src/a.test.ts", "t"), {path: text})
    assert "function plume" in shown and "function draw" in shown and "function other" not in shown


@pytest.mark.asyncio
async def test_the_test_step_sees_the_signatures_and_the_nearest_test() -> None:
    """Live 2026-12-10: tests called functions with the wrong arguments and imported fakes from
    the module under test; the test step now sees both the signatures and the existing test."""
    p, _ = fs.parse_plan(plan())
    assert p is not None
    existing = "from tests.conftest import AUTH\n\n\nclass FakeTools:\n    pass\n"

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {x: existing if x == "hub/tests/test_x.py" else None for x in paths}

    shown = await fs.test_context(p, {PATH: CODE}, read)
    assert "def parse(text):" in shown and "class Service:" in shown
    assert "hub/tests/test_x.py" in shown and "class FakeTools:" in shown


@pytest.mark.asyncio
async def test_the_test_step_sees_the_test_file_the_issue_names_and_its_helpers() -> None:
    """Live 2026-12-20, issue 2.77: the issue put the test into test_order_retry.py, whose setup
    comes from tests.test_secretary; the step saw only the test named after the module and wrote
    its own setup twice. The named file comes first, with the signatures of its helpers."""
    p, _ = fs.parse_plan(plan())
    assert p is not None
    named = "from tests.test_secretary import _hand_on\n\n\nasync def _end(client):\n    pass\n"
    helpers = "async def _hand_on(client, report: bool = False) -> tuple:\n    return ()\n"
    texts = {
        "hub/tests/test_order_retry.py": named,
        "hub/tests/test_secretary.py": helpers,
        "hub/tests/test_x.py": "class FakeTools:\n    pass\n",
    }

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {x: texts.get(x) for x in paths}

    question = "Test in hub/tests/test_order_retry.py.\nDateien: hub/tests/test_order_retry.py"
    shown = await fs.test_context(p, {PATH: CODE}, read, None, question)
    assert "The head of the existing test hub/tests/test_order_retry.py" in shown
    assert "async def _hand_on(client, report: bool = …) -> tuple" in shown
    assert "class FakeTools:" not in shown  # one head only: the named file's
    assert fs.named_tests(question) == ["hub/tests/test_order_retry.py"]


@pytest.mark.asyncio
async def test_the_planner_is_given_the_places_of_the_files_the_issue_names(
    client: TestClient,
) -> None:
    """Live 2026-12-11, 2.37: the planner invented ``node_summary`` in api/gui.py twice; it now
    gets the named places of every file the issue names, read by the hub itself."""
    from types import SimpleNamespace as NS

    from topcoat_hub.project_events import PERSON
    from topcoat_hub.project_runs import RunService

    runs = RunService(client.app.state.sessionmaker, NS(), PERSON)

    async def read_live(user_id: Any, paths: list[str]) -> dict[str, str | None]:
        return {p: CODE if p == PATH else None for p in paths}

    runs.fixes = NS(read_live=read_live)
    node = NS(title="Leere Texte", body=f"Ort: {PATH}\nDateien: {PATH}, hub/gone.py\n")
    shown = await runs._named_places(USER, node)
    assert PATH in shown and "function parse" in shown and "Service.run" in shown
    assert await runs._named_places(USER, NS(title="x", body="no files")) == ""


def test_a_step_that_reasons_before_nothing_has_nothing_to_do() -> None:
    """Live 2026-12-11, 2.34: prose, then the word; and prose alone is told the block form."""
    said = "Looking at the code, the import is already there (a step before added it).\n\nNOTHING"
    assert fs.read_answer(said, PATH) == ([], [], [])
    _, _, [problem] = fs.read_answer("Looking at the code, it is already done.", PATH)
    assert "no edit block" in problem and "NOTHING" in problem and "JSON" not in problem


@pytest.mark.asyncio
async def test_a_repair_drops_a_file_of_the_red_draft_that_does_not_read_clean() -> None:
    """Live 2026-12-11, 2.32: every repair carried the red draft's test file, which imported a
    fake from the module under test; such a file is dropped, a clean one is kept (its unused
    imports taken out), and a name the red draft's own edits added counts."""
    answers = [plan(), "NOTHING", "NOTHING", TEST_FILE]

    async def ask(name: str, inputs: dict[str, Any]) -> tuple[str, str]:
        return answers.pop(0), "m"

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: LIVE.get(p) for p in paths}

    base_edits = [
        {
            "path": PATH,
            "old": "class Service:",
            "new": "def helper():\n    pass\n\n\nclass Service:",
        }
    ]
    bad = {
        "path": "hub/tests/test_old_bad.py",
        "content": "from topcoat_hub.x import FakeTools\n\nFakeTools()\n",
    }
    good = {
        "path": "hub/tests/test_old_good.py",
        "content": "import re\nfrom topcoat_hub.x import helper\n\n\ndef test_h():\n    helper()\n",
    }
    out = await fs.run_steps(ask, read, "q", answers.pop(0), "p", (base_edits, [bad, good]))
    paths = [f["path"] for f in out.files]
    assert "hub/tests/test_old_bad.py" not in paths and "hub/tests/test_old_good.py" in paths
    kept = next(f for f in out.files if f["path"] == "hub/tests/test_old_good.py")
    assert "import re" not in kept["content"]
    assert any("test_old_bad.py verworfen" in line for line in out.log)


def test_the_planner_sees_what_a_class_holds_on_self() -> None:
    """Live 2026-12-11, 2.34: a plan used RunService._gateway, which does not exist."""
    from topcoat_hub.project_runs import class_attributes

    text = (
        "class RunService:\n"
        "    limit: int = 3\n"
        "    def __init__(self, sm):\n"
        "        self._sessionmaker = sm\n"
        "        self.second_look: object = None\n"
        "        if sm:\n            self.blocks = None\n"
        "    def run(self):\n        self.later = 1\n"
    )
    assert class_attributes("hub/x.py", text) == [
        ("RunService", ["limit", "_sessionmaker", "second_look", "blocks"])
    ]


def test_search_replace_blocks_are_read_as_edit_blocks() -> None:
    # live 2026-12-11 (2.34): a step answered in SEARCH/REPLACE blocks and failed twice
    path = "hub/src/topcoat_hub/x.py"
    answer = "<<<<<<< SEARCH\na = 1\n=======\na = 2\n>>>>>>> REPLACE\n"
    edits, files, problems = fs.read_answer(answer, path)
    assert problems == [] and files == []
    assert edits == [{"path": path, "old": "a = 1\n", "new": "a = 2\n"}]
    # a whole symbol written anew still is a symbol block, not an edit
    sym = "<<<<<<< REPLACE SYMBOL parse\ndef parse(t):\n    return t\n>>>>>>> END\n"
    edits, _, problems = fs.read_answer(sym, path)
    assert problems == [] and edits[0]["symbol"] == "parse"


def test_the_test_step_sees_the_fields_of_the_data_classes() -> None:
    """Live 2026-12-11 (2.47, 2.48): the red tests built objects wrong; the step saw only the
    class lines."""
    from topcoat_hub.fix_steps import data_shapes

    text = (
        "from dataclasses import dataclass\n\n\n"
        "@dataclass\nclass Plan:\n    summary: str\n    test_path: str\n\n    def n(self) -> int:\n"
        "        return 1\n\n\nclass Plain:\n    a: int\n"
    )
    [shape] = data_shapes("hub/src/topcoat_hub/x.py", text)
    assert shape == "@dataclass\nclass Plan:\n    summary: str\n    test_path: str"
    assert data_shapes("web/src/x.ts", text) == []


NEW_MODULE = "hub/src/topcoat_hub/y_tools.py"


@pytest.mark.asyncio
async def test_a_step_writes_a_new_module_whole_and_later_steps_see_it() -> None:
    """Live 2026-12-12 (2.54): a plan with a new module was refused three times, because every
    step on it "does not exist in the live code". A step with where "file" writes it whole."""
    doc = {
        "summary": "Neues Modul",
        "steps": [
            {"path": NEW_MODULE, "where": "file", "do": "a module with def tools()"},
            {"path": PATH, "symbol": "imports", "do": "import the module", "needs": [1]},
        ],
        "test": {"path": "hub/tests/test_y_tools.py", "do": "tools() lists one tool"},
    }
    module = json.dumps(
        {"edits": [], "files": [{"path": NEW_MODULE, "content": "def tools():\n    return [1]\n"}]}
    )
    new_test = {"path": "hub/tests/test_y_tools.py", "content": "def test(): pass\n"}
    test = json.dumps({"edits": [], "files": [new_test]})
    step2 = edit(
        "import re\n", "import re\n\nfrom topcoat_hub import y_tools\n\nTOOLS = y_tools.tools()\n"
    )
    asker = Asker([module, step2, test])
    out = await fs.run_steps(asker, read, "Neues Modul", json.dumps(doc), "p")
    assert out.failed == "", out.failed
    assert [f["path"] for f in out.files] == [NEW_MODULE, "hub/tests/test_y_tools.py"]
    assert len(out.edits) == 1 and "y_tools" in out.edits[0]["new"]
    assert "NEW file" in asker.calls[0][1]["step"]
    assert "def tools()" in asker.calls[2][1]["code"]  # the test step reads the new module


def test_a_new_file_step_on_an_existing_file_appends_and_a_second_one_merged() -> None:
    plan_, problems = fs.parse_plan(
        json.dumps(
            {
                "summary": "s",
                "steps": [
                    {"path": PATH, "where": "file", "do": "x"},
                    {"path": NEW_MODULE, "where": "file", "do": "y"},
                    {"path": NEW_MODULE, "symbol": "tools", "do": "z"},
                ],
                "test": {"path": "hub/tests/test_y.py", "do": "t"},
            }
        )
    )
    assert plan_ is not None and problems == []
    # the second step on the new module is merged into its file step
    assert [(st.path, st.where) for st in plan_.steps] == [(PATH, "file"), (NEW_MODULE, "file")]
    found = fs.plan_problems(plan_, {PATH: CODE, NEW_MODULE: None})
    # an existing file is not written new: its step appends at the end (2.56, 2026-12-17)
    assert found == []
    assert plan_.steps[0].where == "end"


def test_new_file_steps_one_per_function_become_one_file_step() -> None:
    """Live 2026-12-12 (2.54): seven steps, five of them "new" with the symbol "new file" in one
    new module, were refused as too many. They are one step that writes the module whole."""
    new = [
        {"path": NEW_MODULE, "symbol": "new file", "where": "new", "do": f"add part {i}"}
        for i in range(5)
    ]
    rest = [
        {"path": PATH, "symbol": "imports", "where": "in", "do": "import it", "needs": [5]},
        {"path": PATH, "symbol": "Service.run", "where": "in", "do": "use it", "needs": [6]},
    ]
    doc = {
        "summary": "s",
        "steps": new + rest,
        "test": {"path": "hub/tests/test_y.py", "do": "t"},
    }
    plan_, problems = fs.parse_plan(json.dumps(doc))
    assert plan_ is not None, problems
    assert [(s.n, s.path, s.where) for s in plan_.steps] == [
        (1, NEW_MODULE, "file"),
        (2, PATH, "in"),
        (3, PATH, "in"),
    ]
    assert plan_.steps[0].do.count("add part") == 5
    assert plan_.steps[1].needs == [1] and plan_.steps[2].needs == [2]


@pytest.mark.asyncio
async def test_a_new_file_with_an_unused_import_is_mended_not_refused() -> None:
    """Live 2026-12-12 (2.54): the new module was refused twice for imports it did not use."""
    doc = {
        "summary": "Neues Modul",
        "steps": [{"path": NEW_MODULE, "where": "file", "do": "a module with def tools()"}],
        "test": {"path": "hub/tests/test_y_tools.py", "do": "tools() lists one tool"},
    }
    content = "import os\n\n\ndef tools():\n    return [1]\n"
    module = json.dumps({"edits": [], "files": [{"path": NEW_MODULE, "content": content}]})
    new_test = {"path": "hub/tests/test_y_tools.py", "content": "def test(): pass\n"}
    asker = Asker([module, json.dumps({"edits": [], "files": [new_test]})])
    out = await fs.run_steps(asker, read, "Neues Modul", json.dumps(doc), "p")
    assert out.failed == "", out.failed
    assert "import os" not in out.files[0]["content"] and "def tools()" in out.files[0]["content"]


def test_a_step_on_a_file_that_is_not_there_writes_it_new() -> None:
    """Live 2026-12-12 (2.54): the new module planned as an "in" step was refused."""
    plan_, problems = fs.parse_plan(
        json.dumps(
            {
                "summary": "s",
                "steps": [
                    {"path": NEW_MODULE, "symbol": "SheetTools", "where": "in", "do": "a class"},
                    {"path": NEW_MODULE, "symbol": "tools", "where": "after", "do": "a function"},
                    {"path": PATH, "symbol": "imports", "where": "in", "do": "import it"},
                ],
                "test": {"path": "hub/tests/test_y.py", "do": "t"},
            }
        )
    )
    assert plan_ is not None, problems
    assert fs.plan_problems(plan_, {PATH: CODE, NEW_MODULE: None}) == []
    assert [(st.n, st.path, st.where) for st in plan_.steps] == [
        (1, NEW_MODULE, "file"),
        (2, PATH, "in"),
    ]


@pytest.mark.asyncio
async def test_the_test_is_read_statically_and_mended_in_the_same_round() -> None:
    """Live 2026-12-16 (2.58): a test that copied the exception its code catches cost three
    workshop rounds; read after the test step, it is mended by one more model call."""
    doc = {
        "summary": "Neues Modul",
        "steps": [{"path": NEW_MODULE, "where": "file", "do": "a module with def tools()"}],
        "test": {"path": "hub/tests/test_y_tools.py", "do": "tools() catches the error"},
    }
    content = (
        "from topcoat_hub.gateway import GatewayError\n\n\n"
        "def tools():\n    try:\n        return [1]\n    except GatewayError:\n        return []\n"
    )
    module = json.dumps({"edits": [], "files": [{"path": NEW_MODULE, "content": content}]})
    copied = (
        "from topcoat_hub.y_tools import tools\n\n\n"
        "class GatewayError(Exception):\n    pass\n\n\n"
        "def test():\n    assert tools() == [1]\n"
    )
    new_test = {"path": "hub/tests/test_y_tools.py", "content": copied}
    mend = json.dumps(
        {
            "edits": [
                {
                    "path": "hub/tests/test_y_tools.py",
                    "old": "class GatewayError(Exception):\n    pass\n",
                    "new": "from topcoat_hub.gateway import GatewayError  # noqa: F401\n",
                }
            ],
            "files": [],
        }
    )
    asker = Asker([module, json.dumps({"edits": [], "files": [new_test]}), mend])
    out = await fs.run_steps(asker, read, "Neues Modul", json.dumps(doc), "p")
    assert out.failed == "", out.failed
    test = next(f for f in out.files if f["path"] == "hub/tests/test_y_tools.py")
    assert "class GatewayError" not in test["content"]
    assert any(line.startswith("Statische Prüfung nach dem Test") for line in out.log), out.log
    assert len(asker.calls) == 3


def test_many_edits_become_one_per_file_with_the_same_result() -> None:
    """Live 2026-12-16 (2.58): runs built on the red draft before them until it had over 30 edits
    and was refused for their number alone."""
    live = {PATH: "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n", "hub/src/topcoat_hub/y.py": "x = 1\n"}
    edits = [
        {"path": PATH, "old": "a = 1\n", "new": "a = 10\n"},
        {"path": PATH, "old": "d = 4\n", "new": "d = 40\n"},
        {"path": PATH, "old": "a = 10\n", "new": "a = 100\n"},
        {"path": "hub/src/topcoat_hub/y.py", "old": "x = 1\n", "new": "x = 2\n"},
    ]
    short = fx.compact_edits(edits, dict(live))
    assert short is not None and [e["path"] for e in short] == [PATH, "hub/src/topcoat_hub/y.py"]
    _, misfit, after = fx.check_edits(short, dict(live))
    _, _, want = fx.check_edits(edits, dict(live))
    assert misfit == [] and after == want
    assert short[0]["old"] == "a = 1\nb = 2\nc = 3\nd = 4\n"
    # an insertion widens to a line that stands once; edits that do not fit give None
    ins = [{"path": PATH, "old": "c = 3\n", "new": "c = 3\nc2 = 3\n"}]
    [one] = fx.compact_edits(ins, dict(live)) or [{}]
    assert one["old"] and live[PATH].count(one["old"]) == 1
    assert fx.check_edits([one], dict(live))[2] == fx.check_edits(ins, dict(live))[2]
    assert fx.compact_edits([{"path": PATH, "old": "zzz", "new": "y"}], dict(live)) is None


WEB = "web/src/talk/scenes.ts"
WEB_TEST = "web/src/talk/Art.test.tsx"
WEB_LIVE: dict[str, str | None] = {
    WEB: "export function cube() {\n  return 1;\n}\n",
    WEB_TEST: 'import { SCENES } from "./scenes";\n// every scene stays inside the picture\n',
}


def covered_plan(test_path: str = WEB_TEST) -> str:
    return json.dumps(
        {
            "summary": "Eine Szene mehr",
            "steps": [{"path": WEB, "symbol": "cube", "where": "after", "do": "add tesseract"}],
            "test": {"path": test_path, "do": "the scene list test covers it", "covered": True},
        }
    )


async def read_web(paths: list[str]) -> dict[str, str | None]:
    return {p: WEB_LIVE.get(p) for p in paths}


@pytest.mark.asyncio
async def test_an_existing_test_that_covers_the_change_needs_no_test_step() -> None:
    """Live 2026-12-28: "no new test needed" became a second, broken copy of the test file."""
    made = {
        "path": WEB,
        "old": "  return 1;\n}\n",
        "new": "  return 1;\n}\n\nexport function t() {}\n",
    }
    asker = Asker([json.dumps({"edits": [made], "files": []})])
    out = await fs.run_steps(asker, read_web, "Mehr Szenen", covered_plan(), "p")
    assert out.failed == "" and out.files == [] and len(asker.calls) == 1
    assert "every scene stays inside the picture" in asker.calls[0][1]["task"]


def test_a_covering_test_must_exist_and_be_a_test_file() -> None:
    p, problems = fs.parse_plan(covered_plan("web/src/talk/Missing.test.tsx"))
    assert p is not None, problems
    found = fs.plan_problems(p, {**WEB_LIVE, "web/src/talk/Missing.test.tsx": None})
    assert any("does not exist" in x for x in found)
    assert fs.parse_plan(covered_plan(WEB))[0] is None


def test_a_web_test_the_issue_names_is_recognised() -> None:
    assert fs.named_tests(f"Dateien: {WEB}, {WEB_TEST}") == [WEB_TEST]


def test_typescript_types_are_shown_with_their_fields() -> None:
    code = (
        "export interface IdleScene {\n  name: string;\n  draw: () => { a: number };\n}\n\n"
        "type Pair = {\n  x: number;\n};\n\nexport function f() {}\n"
    )
    shapes = fs.data_shapes("web/src/talk/scenes.ts", code)
    assert shapes[0].endswith("draw: () => { a: number };\n}")
    assert shapes[1] == "type Pair = {\n  x: number;\n};"


def test_a_type_that_is_cut_says_that_it_goes_on() -> None:
    rows = "".join(f"  f{n}: number;\n" for n in range(40))
    (shape,) = fs.data_shapes("web/src/talk/scenes.ts", f"export interface Big {{\n{rows}}}\n")
    assert "f39" not in shape and shape.endswith("not shown]")


def test_a_file_that_is_no_test_covers_nothing() -> None:
    plan, problems = fs.parse_plan(covered_plan("hub/tests/conftest.py"))
    assert plan is None and "is no test file" in problems[0]


def test_a_plan_that_changes_a_test_file_gets_a_test_written() -> None:
    """The step on a test file leaves the steps; with "covered" kept, its change would be lost."""
    doc = json.loads(covered_plan())
    doc["steps"].append({"path": WEB_TEST, "symbol": "x", "where": "end", "do": "check the hue"})
    plan, problems = fs.parse_plan(json.dumps(doc))
    assert plan is not None, problems
    assert [s.path for s in plan.steps] == [WEB]
    assert not plan.test_covered and plan.test_do == "check the hue"


@pytest.mark.asyncio
async def test_the_covering_test_goes_before_the_order_and_the_code_of_a_step() -> None:
    """At a 12k context a long existing test must not push the step's own order out."""
    lines = [f"  // case {n}: the scene stays inside" for n in range(600)]
    lines[3:3] = [">>>", "## Another part"]
    live = {**WEB_LIVE, WEB_TEST: "\n".join(lines)}

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: live.get(p) for p in paths}

    asker = Asker(["NOTHING"])
    await fs.run_steps(asker, read, "Mehr Szenen " * 900, covered_plan(), "p")
    (_, inputs) = asker.calls[0]
    assert "the rest of the file is not shown" in inputs["task"]
    ask = FIX_STEP["stack"][0]
    prompt = ask["prompt"]
    for key, value in inputs.items():
        prompt = prompt.replace("{{" + key + "}}", value)
    chars = prompt_budget.budget_chars(12288, ask["max_tokens"])
    assert len(prompt) > chars
    (sent,), left_out = prompt_budget.fit([{"role": "user", "content": prompt}], chars)
    assert left_out and "// case 0:" in sent["content"]
    assert inputs["step"] in sent["content"] and inputs["code"] in sent["content"]
    assert inputs["task"].split("## The task itself")[1] in sent["content"]


def test_an_existing_test_does_not_cover_a_change_of_existing_code() -> None:
    """Live 2026-12-28 (issue 2.86): a test that never clicked twice was taken as covering a
    change of behaviour. It covers only a new entry of a list it walks, plus new code."""
    changed = json.loads(covered_plan())
    changed["steps"] = [{"path": WEB, "symbol": "cube", "where": "in", "do": "return 2"}]
    listed = json.loads(covered_plan())
    listed["steps"].append({"path": WEB, "symbol": "SCENES", "where": "in", "do": "add it"})
    code = {
        WEB: "export function cube() {\n  return 1;\n}\n\nexport const SCENES = [cube];\n",
        WEB_TEST: 'import { SCENES } from "./scenes";\n',
    }
    for doc, refused in ((changed, True), (listed, False)):
        p, problems = fs.parse_plan(json.dumps(doc))
        assert p is not None, problems
        found = fs.plan_problems(p, code)
        assert any("new test" in x for x in found) is refused, found


def test_a_block_that_holds_another_block_s_markers_is_refused() -> None:
    answer = (
        "<<<<<<< OLD\nconst a = 1;\n=======\nconst a = 2;\n<<<<<<< OLD\nconst b = 1;\n"
        "=======\nconst b = 2;\n>>>>>>> NEW\n"
    )
    edits, _, problems = fs.parse_blocks(answer, "web/src/a.ts")
    assert edits == []
    assert problems and "marker" in problems[0]


@pytest.mark.asyncio
async def test_a_file_that_could_not_be_read_stops_the_steps_with_that_reason() -> None:
    """Live 2026-12-31 (Tesseract run 3): the steps saw empty files, and the fix failed with
    "REPLACE SYMBOL 'boxed' is not in the file"."""

    async def nothing(paths: list[str]) -> dict[str, str | None]:
        return {}

    asker = Asker([])
    out = await fs.run_steps(asker, nothing, "Frage", plan(), "p")
    assert out.failed.startswith(fs.UNREAD)
    assert not out.edits


def test_a_prompt_label_copied_into_a_block_is_dropped() -> None:
    """Live 2026-12-31: OLD began with the prompt's "## The whole file" and fit nowhere."""
    answer = (
        "<<<<<<< OLD\n## The whole file\na = 1\n=======\n## The whole file\na = 2\n>>>>>>> NEW\n"
    )
    edits, _, problems = fs.parse_blocks(answer, "hub/x.py")
    assert problems == []
    assert edits == [{"path": "hub/x.py", "old": "a = 1\n", "new": "a = 2\n"}]


def test_a_step_that_replaces_an_existing_file_whole_takes_a_file_block() -> None:
    """Live 2026-12-31: planned as "file", settled to "end", the FILE answer was refused."""
    step = fs.Step(
        n=1,
        path="hub/x.py",
        anchor="",
        do="Die ganze Datei durch diesen Inhalt ersetzen",
        where="file",
    )
    plan = fs.Plan("s", [step], "hub/tests/test_y.py", "do")
    assert fs.plan_problems(plan, {"hub/x.py": "a = 1\n", "hub/tests/test_y.py": None}) == []
    assert step.whole and "FILE block" in fs.where_text(step)
    answer = "<<<<<<< FILE\nb = 2\n>>>>>>> END"
    (fitted, after), bad = fs.check_step_answer(
        answer, "hub/x.py", {"hub/x.py": "a = 1\n"}, 1, True
    )
    assert bad == [] and after["hub/x.py"] == "b = 2\n" and fitted[0]["old"] == "a = 1\n"
    _, bad = fs.check_step_answer(answer, "hub/x.py", {"hub/x.py": "a = 1\n"}, 1)
    assert bad


def test_a_step_is_given_the_lines_about_its_file_that_the_cut_left_out() -> None:
    middle = "- hub/src/x.py:12 returns None\n- hub/src/xx.py:3 other\n"
    question = "Task\n" + "a\n" * 4000 + middle + "b\n" * 4000
    got = fs.cut_quotes(question, fs.task_text(question), "hub/src/x.py")
    assert "x.py:12 returns None" in got and "xx.py" not in got
    assert fs.cut_quotes("short x.py:1", "short x.py:1", "hub/src/x.py") == ""


def test_a_whole_file_step_shows_the_file_form_only_and_takes_the_file_named_as_symbol() -> None:
    """Live 2026-12-31: offered both forms, the model sent the file as REPLACE SYMBOL <path>."""
    prompt = FIX_STEP["stack"][0]["prompt"]
    assert prompt.endswith("{{form}}") and "OLD" not in prompt
    answer = "<<<<<<< REPLACE SYMBOL hub/x.py\nb = 2\n>>>>>>> END"
    (_, after), bad = fs.check_step_answer(answer, "hub/x.py", {"hub/x.py": "a = 1\n"}, 1, True)
    assert bad == [] and after["hub/x.py"] == "b = 2\n"


def test_a_given_plan_keeps_its_test_file_step_beside_its_own_test() -> None:
    step = {"path": "web/src/a.test.ts", "where": "file", "do": "replace the whole file"}
    code = {"path": "web/src/a.ts", "symbol": "a", "do": "change it"}
    doc = {"steps": [step, code], "test": {"path": "web/src/b.test.ts", "do": "t"}}
    assert len(fs.tests_out_of_steps({**doc, "given": True})["steps"]) == 2
    assert len(fs.tests_out_of_steps(doc)["steps"]) == 1


@pytest.mark.asyncio
async def test_a_component_without_a_test_is_shown_the_test_that_renders_it() -> None:
    """Live 2027-01-01, issue 2.57: ProgramWindow has no test; Desktop's tests render it."""
    component = "web/src/desktop/ProgramWindow.tsx"
    live = {
        "web/src/desktop/Desktop.test.tsx": 'import { Desktop } from "./Desktop";\n// dashboard',
        "web/src/desktop/Desktop.single.test.tsx": (
            'import { Desktop } from "./Desktop";\nfunction showSingle() {} // Chat start'
        ),
    }
    uses = {"ProgramWindow": ["web/src/desktop/Desktop.tsx"], "Desktop": list(live)}

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: live.get(p) for p in paths}

    async def search(pattern: str, path: str) -> list[str]:
        return next(v for k, v in uses.items() if f"/{k}[" in pattern)

    step = fs.Step(1, component, "ProgramWindow", "", "a click on Chat goes to the start", "in")
    plan = fs.Plan("s", [step], "web/src/desktop/ProgramWindow.test.tsx", "click Chat in single")
    shown = await fs.test_context(plan, {component: "x"}, read, search)
    assert "Desktop.single.test.tsx, which renders " + component in shown
    assert "showSingle" in shown


async def test_a_test_only_plan_is_shown_a_template_the_commit_check_accepts() -> None:
    """Live 2027-01-02, issue 2.57: the second plan wrote only the test, which was then taken for
    the component, and the template of the first one held `token: "t"`, which the step copied and
    the commit check refused."""
    component = "web/src/desktop/ProgramWindow.tsx"
    new_test = "web/src/desktop/navChatReset.test.tsx"
    live = {
        "web/src/desktop/Desktop.test.tsx": (
            'import { Desktop } from "./Desktop";\nconst api = new ApiClient({ token: "t" });'
        ),
    }

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: live.get(p) for p in paths}

    async def search(pattern: str, path: str) -> list[str]:
        return list(live) if "/Desktop[" in pattern else ["web/src/desktop/Desktop.tsx"]

    step = fs.Step(1, new_test, "", "file", "a click on Chat goes to the start", "in")
    plan = fs.Plan("s", [step], new_test, "click Chat")
    shown = await fs.test_context(plan, {component: "x", new_test: None}, read, search)
    assert "which renders " + component in shown
    assert 'new ApiClient({ token: "" })' in shown
    assert draft_checks.secret_lookalikes(new_test, shown.splitlines()) == []


async def test_a_dummy_secret_in_a_test_is_emptied_not_refused() -> None:
    """Live 2027-01-02, issue 2.57: the step wrote `token: "t"` as the real tests do, the commit
    check refused it three times, and the rewrite it asked for did not type check."""
    path = "web/src/desktop/nav.test.tsx"
    text = 'const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });\nit("x", () => {});\n'
    mended, note = draft_checks.without_test_secrets(path, text)
    assert 'token: "", fetchImpl' in mended and mended.endswith("\n") and note
    assert draft_checks.secret_lookalikes(path, mended.splitlines()) == []
    # a line the file already has stays, and code that is no test is still refused
    assert draft_checks.without_test_secrets(path, text, before=text) == (text, "")
    assert draft_checks.without_test_secrets("web/src/desktop/nav.tsx", text) == (text, "")
    # the placeholder the node reads a dummy as: shown and written as an empty value
    seen = 'new ApiClient({ token: "«masked:secret_key»" });\n'
    assert draft_checks.plain_secrets(seen) == 'new ApiClient({ token: "" });\n'
    assert draft_checks.without_test_secrets(path, seen)[0] == 'new ApiClient({ token: "" });\n'
    # anything that could be real stays and is refused
    real = 'const api = new ApiClient({ token: "q8Zr2LmVx0pTnB7c" });\n'
    assert draft_checks.without_test_secrets(path, real) == (real, "")
    assert draft_checks.secret_lookalikes(path, real.splitlines())


async def test_the_template_shows_the_helpers_and_the_case_that_fits() -> None:
    """Live 2027-01-02, issue 2.57: the first 60 lines held no whole case, so the new test did not
    get the button it clicks to appear."""
    helpers = "\n".join(f"const h{n} = {n};" for n in range(70))
    other = '  it("opens the gear", () => {\n    gear();\n  });\n'
    fits = '  it("switches the view from its navigation", () => {\n    showChat();\n  });\n'
    text = f'{helpers}\nfunction show() {{}}\n\ndescribe("Desktop", () => {{\n{other}{fits}}});\n'
    shown = fs.shown_test(text, "click Chat in the navigation to switch the view")
    assert "function show() {}" in shown and "showChat();" in shown and "gear();" not in shown
