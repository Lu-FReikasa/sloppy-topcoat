"""An issue can be about a measuring repository instead of the live code (work_repo.py, #979): its
runs and its fixes stay in it, several of them go on at the same time, and nothing of it reaches
the hub."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import ADMIN, GOOD, USER, FakeTools, _issue, _service, settled
from topcoat_hub import issue_fixes as fx
from topcoat_hub import work_repo
from topcoat_hub.blocks import builtin
from topcoat_hub.issue_probes import ProbeRunner
from topcoat_hub.models import ProjectNode
from topcoat_hub.project_events import PERSON
from topcoat_hub.project_runs import RunService
from topcoat_hub.tools import Caller, ToolError
from topcoat_hub.work_repo import LIVE_REPO

A, B = "topcoat-eval-df1-a", "topcoat-eval-df1-b"
REPO_ISSUE = {"application": "dev", "program": "issue_investigate", "result": ["Diagnose"]}


async def issue_in(client: TestClient, repo: str | None) -> Any:
    issue = await _issue(client)
    if repo:
        async with client.app.state.sessionmaker() as db:
            row = await db.get(ProjectNode, issue.id)
            row.run = {**REPO_ISSUE, "repo": repo}
            await db.commit()
    return issue


class Gated(FakeTools):
    """The test runs of a closed repository go on; ``repos``: every repository a call named."""

    def __init__(self) -> None:
        super().__init__()
        self.closed: set[str] = set()
        self.repos: list[str] = []

    async def invoke(self, caller: Caller, node: Any, cap: str, data: dict[str, Any]) -> Any:
        self.repos.append(data["repo"])
        if cap == "repo.test_status" and data["repo"] in self.closed:
            return {"ok": True, "output": {"running": True, "state": "running", "log": ""}}
        return await super().invoke(caller, node, cap, data)

    async def execute_confirmed(self, *args: Any) -> Any:
        self.repos.append(args[3]["repo"])
        return await super().execute_confirmed(*args)


@pytest.mark.asyncio
async def test_two_measuring_cases_go_on_beside_the_live_code(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fx, "TEST_POLL_PAUSE", 0.01)
    tools = Gated()
    tools.closed = {A}  # its quick check goes on: it holds its own scratch copy only
    service = _service(client, tools)
    fixes = {}
    for repo in (A, B, None):
        issue = await issue_in(client, repo)
        fixes[repo] = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    for repo in (A, B, None):
        await service.apply(ADMIN, fixes[repo].id)
    for _ in range(1000):
        states = {r: (await service.get(USER, fixes[r].id)).state for r in fixes}
        if states[B] == states[None] == "passed":
            break
        await asyncio.sleep(0.01)
    assert states == {A: "testing", B: "passed", None: "passed"}
    second = await service.create(
        USER, (await issue_in(client, A)).id, None, "y", GOOD["edits"], GOOD["files"]
    )
    with pytest.raises(fx.FixError, match="another fix"):  # one repository, one fix at a time
        await service.apply(ADMIN, second.id)
    tools.closed = set()
    await settled(service)
    assert (await service.get(USER, fixes[A].id)).state == "passed"
    assert set(tools.repos) == {A, B, LIVE_REPO}


@pytest.mark.asyncio
async def test_a_measuring_fix_never_reaches_the_hub(client: TestClient, tmp_path: Any) -> None:
    tools = Gated()
    spool = tmp_path / "spool"
    spool.mkdir()
    service = _service(client, tools, spool)
    issue = await issue_in(client, A)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert set(tools.repos) == {A}
    async with client.app.state.sessionmaker() as db:  # what ran where stays with the fix
        (await db.get(ProjectNode, issue.id)).run = REPO_ISSUE
        await db.commit()
    done = await service.get(USER, fix.id)
    assert done.state == "passed" and done.tests["repo"] == A
    with pytest.raises(fx.FixError) as refused:
        await service.rollout(ADMIN, fix.id, fx.diff_hash(done.diff))
    assert refused.value.code == "measuring"
    assert list(spool.iterdir()) == []


@pytest.mark.asyncio
async def test_a_fix_followed_again_after_a_restart_keeps_its_repository(
    client: TestClient,
) -> None:
    tools = Gated()
    service = _service(client, tools)
    fix = await service.create(
        USER, (await issue_in(client, A)).id, None, "x", GOOD["edits"], GOOD["files"]
    )
    await service._set(
        fix.id, state="testing", decided_by=USER, tests={"job_id": "a" * 24, "state": "running"}
    )
    await service.resume()
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "passed"
    assert A in tools.repos and work_repo.current() == LIVE_REPO


@pytest.mark.asyncio
async def test_a_run_of_a_measuring_issue_starts_its_program_on_its_repository(
    client: TestClient,
) -> None:
    started: list[tuple[str, dict[str, Any]]] = []

    class Blocks:
        def programs(self) -> dict[str, Any]:
            return builtin.PROGRAMS

        def start(self, user: Any, program: Any, inputs: Any, **kw: Any) -> Any:
            started.append((work_repo.current(), program))
            raise RuntimeError("seen")

    runs = RunService(client.app.state.sessionmaker, SimpleNamespace(), PERSON)
    runs.blocks = Blocks()
    for repo in (A, None):
        issue = await issue_in(client, repo)
        with pytest.raises(Exception, match="seen"):
            await runs.start_node(USER, issue.id, program="issue_check" if not repo else None)
    (mine, measured), (theirs, live) = started
    assert mine == A and A in str(measured) and LIVE_REPO not in str(measured)
    assert theirs == LIVE_REPO and LIVE_REPO in str(live)


@pytest.mark.asyncio
async def test_a_measuring_run_reads_no_other_repository_and_has_no_scope(
    client: TestClient,
) -> None:
    tools = client.app.state.tools
    caller = Caller(USER, True, "gui")
    node = uuid.uuid4()
    with work_repo.working_on(A):
        for name in (LIVE_REPO, B, None):
            assert work_repo.refusal("repo.read", {"repo": name} if name else {})
        assert work_repo.refusal("repo.read", {"repo": A}) is None
        assert work_repo.refusal("files.read", {}) is None
        assert await ProbeRunner(None, None).mandate(USER, uuid.uuid4(), "1") is None
        with pytest.raises(ToolError):
            await tools.invoke(caller, node, "repo.read", {"repo": LIVE_REPO})
    assert work_repo.refusal("repo.read", {"repo": B}) is None


def test_only_a_measuring_name_is_taken() -> None:
    from topcoat_hub.task_run import RunError, check

    assert check({"repo": A}) == {"repo": A}
    for name in (LIVE_REPO, "topcoat-eval-", "topcoat-eval-../x", "topcoat-eval-A", 3, ""):
        with pytest.raises(RunError, match=r"run\.repo"):
            check({"repo": name})
    assert work_repo.repo_of(SimpleNamespace(run={"repo": "other"})) == LIVE_REPO
