"""An issue can be about a measuring repository instead of the live code (work_repo.py, #979): its
runs and its fixes stay in it, several of them go on at the same time, and nothing of it reaches
the hub."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_agent import tools_node
from tests.test_issue_fixes import ADMIN, GOOD, USER, FakeTools, _issue, _service, settled
from topcoat_hub import decompose as dc
from topcoat_hub import issue_fixes as fx
from topcoat_hub import vorhaben, work_repo
from topcoat_hub.blocks import builtin
from topcoat_hub.inbox import InboxStore
from topcoat_hub.issue_probes import ProbeRunner
from topcoat_hub.models import ProjectNode
from topcoat_hub.project_events import PERSON
from topcoat_hub.project_runs import RunService
from topcoat_hub.project_store import ProjectStore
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
    # one repository, one fix at a time: the second click stands in line
    assert (await service.apply(ADMIN, second.id)).state == "waiting"
    tools.closed = set()
    await settled(service)
    assert (await service.get(USER, fixes[A].id)).state == "passed"
    assert (await service.get(USER, second.id)).state == "passed"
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
    for name in (
        LIVE_REPO,
        "topcoat-eval-",
        "topcoat-eval-../x",
        "topcoat-eval-A",
        f"{A}\n",
        3,
        "",
    ):
        with pytest.raises(RunError, match=r"run\.repo"):
            check({"repo": name})
    assert work_repo.repo_of(SimpleNamespace(run={"repo": "other"})) == LIVE_REPO


@pytest.mark.asyncio
async def test_a_draft_belongs_to_its_repository_before_any_test_ran(client: TestClient) -> None:
    """The issue's setting is gone before the click: the draft goes to its own repository all the
    same, no scope for the live code starts it, and naming the repository is no test of it."""
    tools = Gated()
    service = _service(client, tools)
    issue = await issue_in(client, A)
    fix = await service.create(USER, issue.id, uuid.uuid4(), "x", GOOD["edits"], GOOD["files"])
    assert fix.tests == {"repo": A} and not fx.tested(fix)
    async with client.app.state.sessionmaker() as db:
        (await db.get(ProjectNode, issue.id)).run = REPO_ISSUE
        await db.commit()
    assert await service._self_apply(fix) is None
    await service.apply(ADMIN, fix.id)
    await settled(service)
    done = await service.get(USER, fix.id)
    assert set(tools.repos) == {A} and done.tests["repo"] == A and fx.tested(done)
    assert fx.rollout_refusal(done) is not None


@pytest.mark.asyncio
async def test_a_diff_by_hand_is_held_against_the_measuring_repository(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(client, Gated())
    seen: list[str] = []

    async def verify(user: Any, edits: Any, files: Any) -> Any:
        seen.append(work_repo.current())
        return edits, []

    monkeypatch.setattr(service, "verify", verify)
    diff = (
        "diff --git a/hub/src/topcoat_hub/x.py b/hub/src/topcoat_hub/x.py\n"
        "--- a/hub/src/topcoat_hub/x.py\n+++ b/hub/src/topcoat_hub/x.py\n"
        "@@ -1 +1 @@\n-a = 1\n+a = 2\n"
    )
    for repo in (A, None):
        fix = await service.create_from_diff(ADMIN, (await issue_in(client, repo)).id, "x", diff)
        assert (fix.tests or {}).get("repo") == repo
    assert seen == [A, LIVE_REPO]


@pytest.mark.asyncio
async def test_after_a_restart_every_scratch_copy_is_looked_at(client: TestClient) -> None:
    """The newest fix was a measuring one: the live scratch copy may still stand on a draft."""
    tools = Gated()
    service = _service(client, tools)
    for repo in (None, B, A):  # A is the newest
        issue = await issue_in(client, repo)
        fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
        await service._set(fix.id, state="failed", branch="topcoat/issue-x", decided_by=USER)
    await service._tidy_after_restart()
    assert {A, B, LIVE_REPO} <= set(tools.repos)


@pytest.mark.asyncio
async def test_settings_written_anew_keep_the_measuring_repository(client: TestClient) -> None:
    """The form and the models write ``run`` whole and do not know ``repo``."""
    store = ProjectStore(client.app.state.sessionmaker)

    async def write(run: Any) -> Any:
        node = await store.get_node(USER, issue.id)
        node = await store.update_node(USER, node.id, revision=node.revision, fields={"run": run})
        return node.run

    issue = await issue_in(client, A)
    assert await write({**REPO_ISSUE, "models": {"judge": "small"}}) == {
        **REPO_ISSUE, "models": {"judge": "small"}, "repo": A,
    }  # fmt: skip
    assert await write(None) == {"repo": A}
    assert await write({**REPO_ISSUE, "repo": B}) == {**REPO_ISSUE, "repo": B}
    assert await write({**REPO_ISSUE, "repo": None}) == REPO_ISSUE  # said, so taken away
    assert await write(REPO_ISSUE) == REPO_ISSUE


def test_a_part_of_a_measuring_task_stays_in_it() -> None:
    sub = dc.Subtask("b", "B", "goal", "backend")
    assert vorhaben.run_for(sub, SimpleNamespace(run={"repo": A}))["repo"] == A
    assert "repo" not in vorhaben.run_for(sub, SimpleNamespace(run={}))


def test_an_agent_run_keeps_its_repository_after_a_restart(
    client: TestClient, connect: Any
) -> None:
    """A free run of a measuring issue: the hub starts anew, "continue" and a node that comes back
    schedule it from work that knows nothing of the case. And a run of the live code that is
    scheduled at the end of a measuring one is no measuring run."""
    tools_node(client, connect, "vm-docker")  # a run needs a tool to start
    agents = client.app.state.agents
    seen: list[tuple[uuid.UUID, str]] = []

    async def run(task_id: uuid.UUID, *_: Any) -> None:
        seen.append((task_id, work_repo.current()))

    async def go() -> tuple[uuid.UUID, uuid.UUID]:
        user = await client.app.state.project_runs._user(USER)
        with work_repo.working_on(A):
            mine = await agents.start(user, "x", None)
        theirs = await agents.start(user, "y", None)
        await asyncio.gather(*agents._running.values())
        assert await agents.recover() == 2
        await asyncio.gather(*agents._running.values())
        with work_repo.working_on(A):
            agents._schedule(theirs.id, USER)
        await asyncio.gather(*agents._running.values())
        return mine.id, theirs.id

    kept, agents.loop.run = agents.loop.run, run
    try:
        mine, theirs = client.portal.call(go)
    finally:
        agents.loop.run = kept
    assert sorted(seen, key=str) == sorted([(mine, A)] * 2 + [(theirs, LIVE_REPO)] * 3, key=str)


def test_a_measuring_run_proposes_nothing_for_another_repository(client: TestClient) -> None:
    service = client.app.state.proposals
    tool = {"node": "dev", "capability": "repo.push", "input_schema": {"type": "object"}}

    def why(repo: str) -> str:
        item = {"node": "dev", "capability": "repo.push", "input": {"repo": repo}}
        with work_repo.working_on(A):
            return service._check(Caller(USER, True, "agent"), uuid.uuid4(), item, [tool], {}, {})[
                1
            ]

    assert A in why(LIVE_REPO) and "missing" in why(A)
    with work_repo.working_on(A):  # the live code's repository on GitHub holds the fix too
        assert work_repo.refusal("github.read", {"what": "file", "repo": "x/topcoat"})


@pytest.mark.asyncio
async def test_a_measuring_draft_set_aside_unapplied_settles_no_notice(client: TestClient) -> None:
    service = _service(client, Gated())
    issue = await issue_in(client, A)
    red = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    red = await service._set(red.id, state="failed", error="the tests ended failed")
    await service._blocked(red, "3 drafts failed in a row")
    aside = await service.create(USER, issue.id, None, "y", GOOD["edits"], GOOD["files"])
    await service._set(aside.id, state="discarded")
    async with client.app.state.sessionmaker() as db:
        assert await InboxStore(db, USER).settle_stopped() == 0
