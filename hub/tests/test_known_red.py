"""A test that is red without a draft too is not the draft's failure (known_red.py): the red tests
of its whole suite run once more on the live code."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import ADMIN, GOOD, USER, FakeTools, _issue, _service, settled
from topcoat_hub import failure_print
from topcoat_hub import issue_fixes as fx
from topcoat_hub import known_red as kr
from topcoat_hub.models import AgentTask, ProjectNode
from topcoat_hub.tools import Caller

OLD = "FAILED tests/test_clock.py::test_the_year_ends - AssertionError: assert 2026 == 2027"
MINE = "FAILED tests/test_layout.py::test_the_window_stays - assert 3 == 2"


YEAR = "AssertionError: assert 2026 == 2027"


def run_of(*lines: str, passed: int = 40, errors: tuple[str, ...] = (YEAR,)) -> str:
    """The end of a workshop run: the summary, then the list again (run-tests.sh)."""
    return "\n".join(
        [
            *lines,
            f"======= {len(lines)} failed, {passed} passed in 61.20s (0:01:01) =======",
            "=== hub failures (again)",
            *lines,
            kr.ERRORS_MARK,
            *(f"      1 {e}" for e in errors),
        ]
    )


class TwoRuns(FakeTools):
    """The whole suite ends with ``suite``; a run of named files on the live code with ``live``."""

    def __init__(self, suite: str, live: str, *, live_state: str = "failed") -> None:
        super().__init__(test_state="failed", log=suite)
        self.live, self.live_state = live, live_state
        self.live_runs: list[list[str]] = []
        self.moved = False
        self.whole = False
        self.on_live = True

    async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: dict[str, Any]) -> Any:
        out = await super().invoke(caller, node, cap, data)
        if cap == "repo.start":
            self.on_live = data["topic"] == "live"
        if cap == "repo.test_start":
            paths = data.get("paths") or [p for p in [data.get("path")] if p]
            if not paths:
                self.whole = True
                out["output"]["job_id"] = "b" * 24
            elif self.whole:
                assert self.on_live
                self.live_runs.append(paths)
                out["output"]["job_id"] = "c" * 24
        if cap == "repo.status" and self.whole and self.moved:
            out["output"]["head"] = "f" * 12
        if cap == "repo.test_status":
            if data["job_id"] == "a" * 24:  # the quick check before the suite
                out["output"] |= {"state": "passed", "log": "1 passed"}
            elif data["job_id"] == "c" * 24:
                out["output"] |= {"state": self.live_state, "log": self.live}
        return out


async def judged(client: TestClient, tools: TwoRuns, issue: Any = None) -> tuple[Any, Any]:
    issue = issue or await _issue(client)
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert not service._suite.locked() and not service._lock.locked()
    return service, await service.get(USER, fix.id)


@pytest.mark.asyncio
async def test_a_test_that_is_red_without_the_draft_too_does_not_fail_it(
    client: TestClient,
) -> None:
    tools = TwoRuns(run_of(OLD), run_of(OLD, passed=3))
    service, fix = await judged(client, tools)
    assert fix.state == "passed" and fix.error is None
    assert fix.tests["known_red"] == ["tests/test_clock.py::test_the_year_ends"]
    assert fix.tests["notes"] == []  # notes say the diff is not whole: they stop the roll-out
    assert tools.live_runs == [["tests/test_clock.py"]]
    assert service.runs.started == []


@pytest.mark.asyncio
@pytest.mark.parametrize("end", [fx.NODE_OK, fx.NODE_FAILED])
async def test_the_nodes_checks_after_the_hubs_change_nothing_for_a_hub_draft(
    client: TestClient, end: str
) -> None:
    """The workshop's script puts the node's part before the list of red tests and its result
    behind it (D155)."""
    noise = "".join(f"ok  \ttopcoat/node/internal/p{i}\t0.004s\n" for i in range(400))
    node = f"=== node: gofmt, vet, test\n--- FAIL: TestGo (0.00s)\n{noise}=== hub failures (again)"
    red = run_of(OLD).replace("=== hub failures (again)", node) + f"\n{end}\n"
    _, fix = await judged(client, TwoRuns(red, run_of(OLD, passed=3)))
    assert fix.state == "passed"
    assert fix.tests["known_red"] == ["tests/test_clock.py::test_the_year_ends"]

    web = f"40 passed in 61.20s\n{fx.WEB_MARK}\na.tsx(3,1): error TS2307\n{node}\n{end}\n"
    _, fix = await judged(client, TwoRuns(web, ""))
    assert fix.state == "passed" and "TS2307" in fix.tests["web"]

    mine = run_of(MINE).replace("=== hub failures (again)", node) + f"\n{end}\n"
    _, fix = await judged(client, TwoRuns(mine, "4 passed in 1.2s", live_state="passed"))
    assert fix.state == "failed" and "TestGo" not in failure_print.of_fix(fix)
    assert "TestGo" not in fix.tests["output"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("end", "state"), [(fx.NODE_OK, "passed"), (fx.NODE_FAILED, "failed")])
async def test_a_node_draft_is_not_failed_by_the_images_web_part(
    client: TestClient, end: str, state: str
) -> None:
    """The node's own lines must not push the hub's summary and the web part out of what is read."""
    noise = "".join(f"ok  \ttopcoat/node/internal/p{i}\t0.004s\n" for i in range(400))
    log = (
        f"40 passed in 61.20s\n{fx.WEB_MARK}\na.tsx(3,1): error TS2307\n"
        f"=== node: gofmt, vet, test\n{noise}=== hub failures (again)\n40 passed in 61.20s\n"
        f"{kr.ERRORS_MARK}\n{end}\n"
    )
    service = _service(client, TwoRuns(log, ""))
    files = [{"path": "node/internal/gguf/a_test.go", "content": "package gguf\n"}]
    issue = await _issue(client)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], files)
    await service.apply(ADMIN, fix.id)
    await settled(service)
    fix = await service.get(USER, fix.id)
    assert fix.state == state
    assert ("TS2307" in fix.tests.get("web", "")) == (state == "passed")


@pytest.mark.asyncio
async def test_a_repair_is_told_which_red_tests_are_not_the_drafts(client: TestClient) -> None:
    other = "ERROR tests/test_other.py::test_b[a b] - KeyError: 'x'"
    tools = TwoRuns(run_of(OLD, other), run_of(OLD))
    service, fix = await judged(client, tools)
    assert fix.state == "failed" and len(service.runs.started) == 1
    assert fix.tests["known_red"] == ["tests/test_clock.py::test_the_year_ends"]
    assert "test_the_year_ends" in fix.error and "test_b" not in fix.error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("live", "state"),
    [
        ("4 passed in 1.2s", "passed"),  # the draft broke it, or it fails now and then
        (run_of(OLD.replace("2026", "1999")), "failed"),  # red for another reason
        (run_of(OLD).replace("1 failed", "2 failed"), "failed"),  # a list that is cut
        ("ruff: 1 error", "failed"),
        (run_of(OLD, errors=("KeyError: 'x'",)), "failed"),  # the same words, another error behind
    ],
)
async def test_an_unclear_run_of_the_live_code_excuses_nothing(
    client: TestClient, live: str, state: str
) -> None:
    service, fix = await judged(client, TwoRuns(run_of(OLD), live, live_state=state))
    assert fix.state == "failed" and "known_red" not in fix.tests
    assert len(service.runs.started) == 1


@pytest.mark.asyncio
async def test_a_suite_that_stopped_before_its_tests_excuses_nothing(client: TestClient) -> None:
    alone = run_of(OLD, passed=0)
    tools = TwoRuns(alone, alone)
    _, fix = await judged(client, tools)
    assert fix.state == "failed" and tools.live_runs == []
    # the file on the live code may hold that one test only
    _, fix = await judged(client, TwoRuns(run_of(OLD), alone))
    assert fix.state == "passed"


@pytest.mark.asyncio
async def test_a_live_code_that_moved_excuses_nothing(client: TestClient) -> None:
    tools = TwoRuns(run_of(OLD), run_of(OLD))
    tools.moved = True
    _, fix = await judged(client, tools)
    assert tools.live_runs and fix.state == "failed"


@pytest.mark.asyncio
async def test_the_drafts_own_test_and_the_tests_it_was_asked_for_stay_its_failure(
    client: TestClient,
) -> None:
    own = GOOD["files"][0]["path"].removeprefix("hub/")
    line = f"FAILED {own}::test_new - assert 1 == 2"
    tools = TwoRuns(run_of(OLD, line), run_of(OLD, line))
    _, fix = await judged(client, tools)
    assert fix.state == "failed" and tools.live_runs == []

    maker = client.app.state.sessionmaker
    for where in ("issue", "parent", "feedback", "requirement", "plan"):
        issue = await _issue(client)
        async with maker() as db:
            node = await db.get(ProjectNode, issue.id)
            red = "Seen in January:\ntest_the_year_ends is red."
            if where == "issue":
                node.body = red
            elif where == "requirement":
                node.requirements = [{"text": red, "from": 1}]
            elif where in ("parent", "feedback"):
                other = ProjectNode(
                    user_id=USER,
                    project_id=node.project_id,
                    kind="task" if where == "parent" else "report",
                    number=f"{node.number}.90",
                    title="x",
                    body=red if where == "parent" else "",
                    feedback=None if where == "parent" else red,
                )
                db.add(other)
                await db.flush()
                if where == "parent":
                    node.parent_id = other.id
                else:
                    other.parent_id = node.id
            else:
                plan = {"steps": [], "test": red}
                db.add(
                    AgentTask(
                        user_id=USER,
                        prompt="x",
                        title="x",
                        status="done",
                        diagnosis={
                            "program": "issue_investigate",
                            "node": str(issue.id),
                            "report": {"text": "", "plan": plan},
                        },
                    )
                )
            await db.commit()
        tools = TwoRuns(run_of(OLD), run_of(OLD))
        _, fix = await judged(client, tools, issue)
        assert fix.state == "failed" and tools.live_runs == [], where


@pytest.mark.asyncio
async def test_the_hubs_own_feedback_names_no_test_the_draft_was_asked_for(
    client: TestClient,
) -> None:
    issue = await _issue(client)
    async with client.app.state.sessionmaker() as db:
        node = await db.get(ProjectNode, issue.id)
        text = f"{fx.FEEDBACK_REPAIR}the tests ended failed (test_the_year_ends)"
        db.add(
            ProjectNode(
                user_id=USER,
                project_id=node.project_id,
                parent_id=node.id,
                kind="report",
                number=f"{node.number}.90",
                title="x",
                feedback=text,
            )
        )
        await db.commit()
    _, fix = await judged(client, TwoRuns(run_of(OLD), run_of(OLD)), issue)
    assert fix.state == "passed"


@pytest.mark.parametrize(
    ("output", "new"),
    [
        (run_of(OLD), False),
        (run_of(OLD) + "\n=== node: ok\n", False),  # the node's result stands behind the list
        (run_of(OLD, errors=(YEAR, "KeyError: 'x'")), True),
        (run_of(OLD, errors=(YEAR, "ValueError: I/O operation on closed file.")), False),
        (run_of(OLD, errors=(YEAR, "ValueError: I/O operation on the socket")), True),
        (run_of(OLD).replace(kr.ERRORS_MARK, "=== the errors behind them (times seen)"), True),
        (run_of(OLD, errors=(YEAR,) * kr.MAX_ERRORS), True),
        (run_of(OLD, errors=("KeyError: " + "x" * 290,)), True),
    ],
)
def test_an_error_the_live_code_does_not_show_is_new(output: str, new: bool) -> None:
    # the live run shows its errors as pytest writes them; the last case shows the cut one too
    live = f"E       {YEAR}\nE   KeyError: {'x' * 290}\n1 failed, 3 passed in 1.2s"
    assert kr.new_errors(output, live) is new


def test_an_address_or_a_worker_is_no_other_failure() -> None:
    a, b = "KeyError: <X at 0x7f01> in popen-gw1/a", "KeyError: <X at 0x9abc> in a"
    assert not kr.new_errors(run_of(OLD, errors=(a,)), f"E   {b}")


def test_drafts_that_fail_in_different_ways_are_not_the_same_failure() -> None:
    def fix(own: str) -> Any:
        tests = {"output": run_of(OLD, own), "known_red": ["tests/test_clock.py::test_the_year"]}
        tests["known_red"].append(OLD.split(" - ")[0].removeprefix("FAILED "))
        return SimpleNamespace(error="the tests ended failed", tests=tests)

    longer = "FAILED tests/test_clock.py::test_the_year_starts - KeyError: 'x'"
    prints = [failure_print.of_fix(fix(line)) for line in (MINE, longer)]
    assert "test_the_window_stays" in prints[0] and "test_the_year_starts" in prints[1]


def test_the_list_of_red_tests_is_whole_or_empty() -> None:
    assert set(kr.red_tests(run_of(OLD, MINE))) == {OLD.split(" - ")[0], MINE.split(" - ")[0]}
    assert kr.red_tests(run_of(OLD).replace("1 failed", "1 failed, 1 error")) == {}
    assert kr.red_tests("ERROR [topcoat_hub.x] tests/test_a.py::b\n3 passed in 1s") == {}
    assert set(kr.red_tests(run_of("FAILED tests/test_a.py::b - assert 1...")).values()) == {""}
    test = "FAILED tests/test_a.py::TestX::test_b[1 - 2]"
    assert kr.file_of(test) == "hub/tests/test_a.py"
    assert kr.named_in(test, "see `test_b`") and kr.named_in(test, "in tests/test_a.py")
    assert not kr.named_in(test, "test_bc and test_aa.py")
