"""The workshop is held only while a draft is applied and checked quickly (issue_fixes._apply):
another draft's quick check runs while one draft's whole suite runs, the suites run one at a time,
and a quick check of several test files is one run (live 2026-12-12: drafts waited up to 17
minutes behind another issue's seven-minute suite; four quick files ran the gate four times)."""

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import ADMIN, GOOD, USER, FakeTools, _issue, _service
from topcoat_hub import issue_fixes as fx
from topcoat_hub.tools import Caller

TWO_TESTS = [
    {"path": "hub/tests/test_x.py", "content": "def test_x():\n    assert True\n"},
    {"path": "hub/tests/test_y.py", "content": "def test_y():\n    assert True\n"},
]


class GatedTools(FakeTools):
    """A workshop whose whole suites run until ``gate`` is set; quick runs pass at once."""

    def __init__(self, paths_ok: bool = True) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.jobs: dict[str, str] = {}
        self.paths_ok = paths_ok

    def starts(self, kind: str) -> list[dict[str, Any]]:
        return [
            c[2]
            for c in self.calls
            if c[1] == "repo.test_start"
            and ("path" in c[2] or "paths" in c[2]) == (kind == "quick")
        ]

    async def invoke(self, caller: Caller, node: Any, cap: str, data: dict[str, Any]) -> Any:
        if cap == "repo.test_start":
            self.calls.append(("invoke", cap, data))
            if "paths" in data and not self.paths_ok:
                return {"ok": False, "error": {"message": 'additional property "paths"'}}
            job = f"{len(self.jobs) + 1:024d}"
            self.jobs[job] = "quick" if ("path" in data or "paths" in data) else "suite"
            return {"ok": True, "output": {"job_id": job, "state": "running"}}
        if cap == "repo.test_status":
            self.calls.append(("invoke", cap, data))
            if self.jobs.get(data["job_id"]) == "suite" and not self.gate.is_set():
                return {"ok": True, "output": {"running": True, "state": "running", "log": ""}}
            return {"ok": True, "output": {"running": False, "state": "passed", "log": "1 passed"}}
        return await super().invoke(caller, node, cap, data)


async def _until(check: Any, what: str) -> None:
    for _ in range(500):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"never: {what}")


@pytest.mark.asyncio
async def test_a_quick_check_runs_while_another_drafts_suite_runs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fx, "TEST_POLL_PAUSE", 0.01)
    tools = GatedTools()
    service = _service(client, tools)
    first = await service.create(
        USER, (await _issue(client)).id, None, "a", GOOD["edits"], GOOD["files"]
    )
    second = await service.create(
        USER, (await _issue(client)).id, None, "b", GOOD["edits"], GOOD["files"]
    )
    await service.apply(ADMIN, first.id)
    # the lock goes a few awaits after the suite starts (a slow database made the second apply
    # come too early in a full run): wait for both, as the test is about the free workshop
    await _until(
        lambda: len(tools.starts("suite")) == 1 and not service._lock.locked(),
        "the first suite starts and the workshop is free",
    )
    # the workshop is free while the suite runs: the second draft is applied and checked
    await service.apply(ADMIN, second.id)
    await _until(lambda: len(tools.starts("quick")) == 2, "the second quick check starts")
    await asyncio.sleep(0.1)
    assert len(tools.starts("suite")) == 1  # its suite waits for the first one
    assert (await service.get(USER, first.id)).state == "testing"
    tools.gate.set()
    await _until(lambda: len(tools.starts("suite")) == 2, "the second suite starts")
    await asyncio.gather(*list(service._tasks))
    await _until(lambda: not service._tasks, "all work ends")
    assert (await service.get(USER, first.id)).state == "passed"
    assert (await service.get(USER, second.id)).state == "passed"
    assert not service._lock.locked() and not service._suite.locked()


@pytest.mark.asyncio
async def test_several_quick_test_files_are_one_run(client: TestClient) -> None:
    tools = GatedTools()
    tools.gate.set()
    service = _service(client, tools)
    fix = await service.create(USER, (await _issue(client)).id, None, "x", GOOD["edits"], TWO_TESTS)
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*list(service._tasks))
    assert tools.starts("quick") == [
        {"repo": fx.LIVE_REPO, "paths": ["tests/test_x.py", "tests/test_y.py"]}
    ]
    done = await service.get(USER, fix.id)
    assert done.state == "passed" and "tests/test_x.py, tests/test_y.py" in done.tests["quick"]


@pytest.mark.asyncio
async def test_a_node_without_paths_gets_one_file_at_a_time(client: TestClient) -> None:
    tools = GatedTools(paths_ok=False)
    tools.gate.set()
    service = _service(client, tools)
    fix = await service.create(USER, (await _issue(client)).id, None, "x", GOOD["edits"], TWO_TESTS)
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*list(service._tasks))
    quick = tools.starts("quick")
    assert quick[1:] == [
        {"repo": fx.LIVE_REPO, "path": "tests/test_x.py"},
        {"repo": fx.LIVE_REPO, "path": "tests/test_y.py"},
    ]
    assert (await service.get(USER, fix.id)).state == "passed"


@pytest.mark.asyncio
async def test_a_suite_that_does_not_start_frees_the_suite_slot(client: TestClient) -> None:
    class NoSuite(GatedTools):
        async def invoke(self, caller: Caller, node: Any, cap: str, data: dict[str, Any]) -> Any:
            if cap == "repo.test_start" and "path" not in data and "paths" not in data:
                self.calls.append(("invoke", cap, data))
                return {"ok": False, "error": {"message": "the runner is gone"}}
            return await super().invoke(caller, node, cap, data)

    tools = NoSuite()
    service = _service(client, tools)
    fix = await service.create(
        USER, (await _issue(client)).id, None, "x", GOOD["edits"], GOOD["files"]
    )
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*list(service._tasks))
    assert (await service.get(USER, fix.id)).state in ("failed", "draft")
    assert not service._suite.locked() and not service._lock.locked()
