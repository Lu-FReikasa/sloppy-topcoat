"""A test that is red without a draft too is not the draft's failure (known_red.py): the red tests
of its whole suite run once more on the live code."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import ADMIN, GOOD, USER, FakeTools, _issue, _service, settled
from topcoat_hub import known_red as kr
from topcoat_hub.models import AgentTask, ProjectNode
from topcoat_hub.tools import Caller

OLD = "FAILED tests/test_clock.py::test_the_year_ends - AssertionError: assert 2026 == 2027"
MINE = "FAILED tests/test_layout.py::test_the_window_stays - assert 3 == 2"


def run_of(*lines: str, passed: int = 40) -> str:
    """The end of a workshop run: the summary, then the list again (run-tests.sh)."""
    return "\n".join(
        [
            *lines,
            f"======= {len(lines)} failed, {passed} passed in 61.20s (0:01:01) =======",
            "=== hub failures (again)",
            *lines,
            "=== the errors behind them (times seen)",
            "      1 E   AssertionError: assert 2026 == 2027",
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
    ],
)
async def test_an_unclear_run_of_the_live_code_excuses_nothing(
    client: TestClient, live: str, state: str
) -> None:
    service, fix = await judged(client, TwoRuns(run_of(OLD), live, live_state=state))
    assert fix.state == "failed" and "known_red" not in fix.tests
    assert len(service.runs.started) == 1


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
    for where in ("issue", "plan"):
        issue = await _issue(client)
        async with maker() as db:
            if where == "issue":
                node = await db.get(ProjectNode, issue.id)
                node.body = "`test_the_year_ends` is red since January."
            else:
                plan = {"steps": [], "test": "turns tests/test_clock.py green"}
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


def test_the_list_of_red_tests_is_whole_or_empty() -> None:
    assert set(kr.red_tests(run_of(OLD, MINE))) == {OLD.split(" - ")[0], MINE.split(" - ")[0]}
    assert kr.red_tests(run_of(OLD).replace("1 failed", "1 failed, 1 error")) == {}
    assert kr.red_tests("ERROR [topcoat_hub.x] tests/test_a.py::b\n3 passed in 1s") == {}
    test = "FAILED tests/test_a.py::TestX::test_b[1 - 2]"
    assert kr.file_of(test) == "hub/tests/test_a.py"
    assert kr.named_in(test, "see `test_b`") and kr.named_in(test, "in tests/test_a.py")
    assert not kr.named_in(test, "test_bc and test_aa.py")
