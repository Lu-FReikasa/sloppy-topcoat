"""A fix draft fails only for what it does (issue_fixes.py): a workshop that is away, busy or left
in the middle of another draft leaves the draft waiting, and a draft that does not fit the live code
is planned anew instead of repaired."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import (
    ADMIN,
    GOOD,
    RED_LOG,
    USER,
    FakeTools,
    _blocked_items,
    _issue,
    _service,
    edit_no,
    red_log,
    settled,
)
from topcoat_hub import issue_fixes as fx
from topcoat_hub.failure_print import NO_ANSWER
from topcoat_hub.models import AgentTask, Node
from topcoat_hub.project_events import PERSON
from topcoat_hub.project_runs import RunService
from topcoat_hub.tools import Caller, ToolError

FIX_PATH = GOOD["edits"][0]["path"]
MISFIT = f"edit 1 ({FIX_PATH}): the old text is not in the file (copy it verbatim)"


class Workshop(FakeTools):
    """A workshop with a worktree that stays where the last call left it. ``breaks`` maps a
    capability to what its next call does instead: raise a ToolError or answer with an error."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.branch, self.changed = "topcoat/live", list[str]()
        self.breaks: dict[str, Any] = {}
        self.kept: set[str] = set()  # branches with a commit in the workshop's own repository
        self.folders: dict[str, list[str]] = {}  # what repo.list finds in a new folder

    async def _maybe_break(self, cap: str) -> dict[str, Any] | None:
        fault = self.breaks.pop(cap, None)
        if isinstance(fault, Exception):
            raise fault
        if isinstance(fault, dict):
            return {"ok": False, "error": fault}
        return {"ok": False, "error": {"message": fault}} if fault else None

    async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: dict[str, Any]) -> Any:
        if (broken := await self._maybe_break(cap)) is not None:
            return broken
        if cap == "repo.start":
            if self.changed and not data.get("discard"):
                return {"ok": False, "error": {"message": "the worktree has changes"}}
            self.branch, self.changed = f"topcoat/{data['topic']}", []
        if cap == "repo.commit":
            if self.branch in self.kept:
                message = "git push: rejected (non-fast-forward)"
                return {"ok": False, "error": {"code": "capability_failed", "message": message}}
            self.kept.add(self.branch)
            self.changed = []
        if cap == "repo.list":
            return {"ok": True, "output": {"files": self.folders.get(data["path"], [])}}
        out = await super().invoke(caller, node, cap, data)
        if cap == "repo.status":
            out["output"] |= {
                "branch": self.branch,
                "changed": self.changed,
                "clean": not self.changed,
            }
        return out

    async def execute_confirmed(self, *args: Any) -> Any:
        _caller, _node, cap, data, *_ = args
        if (broken := await self._maybe_break(cap)) is not None:
            return broken
        if cap in ("repo.edit", "repo.write"):
            self.changed.append(f"M {data['path']}")
        return await super().execute_confirmed(*args)

    def topics(self) -> list[str]:
        return [c[2]["topic"] for c in self.calls if c[1] == "repo.start"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cap", "fault"),
    [
        ("repo.status", ToolError(409, "node_offline", "the node is not connected")),
        ("repo.edit", ToolError(504, "timeout", "the node did not answer in time")),
        ("repo.test_status", ToolError(409, "node_offline", "the node is reconnecting")),
        ("repo.test_start", "this node already runs 3 test runs: wait for one to end"),
        ("repo.test_status", 'no test run "a" of repository "x" on this node'),
        ("repo.start", "git checkout did not finish in 1m0s"),
        ("repo.commit", {"code": "capability_failed", "message": "git commit: no space left"}),
    ],
)
async def test_a_workshop_that_is_away_or_busy_leaves_the_draft_waiting(
    client: TestClient, cap: str, fault: Any
) -> None:
    issue = await _issue(client)
    tools = Workshop()
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    tools.breaks[cap] = fault
    await service.apply(ADMIN, fix.id)
    await settled(service)
    waiting = await service.get(USER, fix.id)
    assert waiting.state == "draft" and str(waiting.error).startswith("infra: ")
    assert service.runs.started == []  # no model repairs code that is right
    # the next click takes the same draft through
    await service.apply(ADMIN, fix.id)
    await settled(service)
    done = await service.get(USER, fix.id)
    assert done.state == "passed", done.error


@pytest.mark.asyncio
async def test_a_sleeping_workshop_node_leaves_the_draft_waiting(client: TestClient) -> None:
    class Asleep(Workshop):
        async def proposable_tools(self, caller: Caller) -> list[dict[str, Any]]:
            return []

    async def nobody(node_id: uuid.UUID, model: str) -> int:
        return 0

    issue = await _issue(client)
    for waker in (None, nobody):
        service = _service(client, Asleep())
        service.waker = waker
        fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
        await service.apply(ADMIN, fix.id)
        await settled(service)
        assert (await service.get(USER, fix.id)).state == "draft"
        assert service.runs.started == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "exit_code", "end"),
    [("failed", 71, "draft"), ("failed", 1, "failed"), ("failed", 65, "failed")],
)
async def test_a_test_run_that_broke_off_is_not_the_drafts_failure(
    client: TestClient, state: str, exit_code: int, end: str
) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service._ended(ADMIN, fix.id, {"state": state, "exit_code": exit_code, "log": "x"})
    assert (await service.get(USER, fix.id)).state == end
    assert len(service.runs.started) == (0 if end == "draft" else 1)


@pytest.mark.asyncio
async def test_an_edit_the_draft_got_wrong_is_still_its_failure(client: TestClient) -> None:
    issue = await _issue(client)
    tools = Workshop()
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    tools.breaks["repo.edit"] = f"the old text does not occur in {FIX_PATH}"
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "failed"
    [started] = service.runs.started
    assert started["program"] == "issue_steps"  # planned anew: a repair could not apply it either


# --- a workshop left in the middle of a draft --------------------------------------------------


@pytest.mark.asyncio
async def test_a_draft_cut_off_in_the_workshop_does_not_stop_the_next_one(
    client: TestClient,
) -> None:
    """The node goes away between an edit and the commit, and does not hear the way back either."""
    issue = await _issue(client)
    tools = Workshop()
    service = _service(client, tools)
    cut = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    away = ToolError(409, "node_offline", "the node is not connected")
    normal = tools._maybe_break

    async def gone_at_the_commit(cap: str) -> Any:
        if cap == "repo.commit" or tools.changed:
            raise away
        return await normal(cap)

    tools._maybe_break = gone_at_the_commit  # type: ignore[method-assign]
    await service.apply(ADMIN, cut.id)
    await settled(service)
    assert tools.changed and tools.branch != "topcoat/live"
    tools._maybe_break = normal  # type: ignore[method-assign]
    other = await service.create(USER, (await _issue(client)).id, None, "y", GOOD["edits"], [])
    await service.apply(ADMIN, other.id)
    await settled(service)
    assert (await service.get(USER, other.id)).state == "passed"
    assert tools.branch == "topcoat/live"


@pytest.mark.asyncio
async def test_a_node_that_is_back_gets_its_workshop_on_the_live_code(client: TestClient) -> None:
    issue = await _issue(client)
    tools = Workshop()
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    tools.branch = str((await service.get(USER, fix.id)).branch)  # the hub stopped in the middle
    tools.changed = [f"M {FIX_PATH}"]
    await service._set(fix.id, commit=None)  # ... before the commit
    await service.resume()
    await settled(service)
    assert tools.branch == "topcoat/live" and tools.changed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [[], ["hub/src/topcoat_hub/fresh/by_hand.py"]])
async def test_a_new_folder_of_a_cut_off_draft_is_looked_into(
    client: TestClient, extra: list[str]
) -> None:
    """git names a folder that is new as a whole, not the draft's file in it."""
    issue = await _issue(client)
    tools = Workshop()
    service = _service(client, tools)
    new = "hub/src/topcoat_hub/fresh/a.py"
    fix = await service.create(USER, issue.id, None, "x", [], [{"path": new, "content": "a = 1\n"}])
    tools.branch, tools.changed = (
        f"topcoat/issue-x-{fix.id.hex[:6]}",
        ["? hub/src/topcoat_hub/fresh/"],
    )
    tools.folders = {"hub/src/topcoat_hub/fresh": [new, *extra]}
    await service._set(fix.id, branch=tools.branch, state="failed", decided_by=USER)
    await service.resume()
    await settled(service)
    assert tools.branch.startswith("topcoat/issue-x") if extra else tools.branch == "topcoat/live"


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["somebody-else", "the-fix", "after-its-commit"])
async def test_changes_that_are_not_the_drafts_stay_and_the_draft_waits(
    client: TestClient, where: str
) -> None:
    issue = await _issue(client)
    tools = Workshop()
    service = _service(client, tools)
    old = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, old.id)
    await settled(service)
    branch = str((await service.get(USER, old.id)).branch)
    tools.branch = "topcoat/work-1" if where == "somebody-else" else branch
    theirs = f"M {FIX_PATH if where == 'after-its-commit' else 'hub/src/topcoat_hub/by_hand.py'}"
    if where == "the-fix":
        await service._set(old.id, commit=None)
    tools.changed = [theirs]
    fix = await service.create(USER, issue.id, None, "y", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert tools.changed == [theirs]
    waiting = await service.get(USER, fix.id)
    assert waiting.state == "draft" and "unsaved changes" in str(waiting.error)
    assert service.runs.started == []


# --- a waiting draft that a scope applies (D144) -----------------------------------------------


async def _scoped(client: TestClient, service: fx.FixService, name: str) -> Any:
    from topcoat_hub import fix_selftest
    from topcoat_hub.project_store import ProjectStore

    issue = await _issue(client)
    async with client.app.state.sessionmaker() as db:
        if await db.get(Node, service.tools.node) is None:
            db.add(Node(id=service.tools.node, name=f"dev-{service.tools.node.hex[:6]}",
                        os="linux", arch="amd64", config={}, config_hash="x",
                        public_key=service.tools.node.hex, state="available"))  # fmt: skip
            await db.commit()
    await ProjectStore(client.app.state.sessionmaker).create_mandate(
        USER, issue.project_id, repo=fx.LIVE_REPO, push=False, days=fix_selftest.DAYS,
        branch=fix_selftest.selftest_branch(issue.number), actions=[fix_selftest.ACTION],
    )  # fmt: skip
    return await service.create(
        USER, issue.id, await _run_of(client, "issue_fix"), name, GOOD["edits"], []
    )


@pytest.mark.asyncio
async def test_a_draft_whose_runs_keep_breaking_off_is_not_started_for_ever(
    client: TestClient,
) -> None:
    """A test that hangs, or that takes the node down, looks like the workshop's fault each time."""
    tools = Workshop(test_state="timed_out_idle")
    service = _service(client, tools)
    fix = await _scoped(client, service, "hangs")
    for _ in range(fx.AUTO_RETRIES + 3):  # a node connects, over and over
        await service.resume()
        await settled(service)
    assert sum(1 for c in tools.calls if c[1] == "repo.test_start") == fx.AUTO_RETRIES + 1
    waiting = await service.get(USER, fix.id)
    assert waiting.state == "draft" and "waits for a click" in str(waiting.error)
    assert waiting.tests["state"] == "timed_out_idle" and waiting.tests["output"]
    assert service.runs.started == []
    tools.test_state = "passed"
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "passed"


@pytest.mark.asyncio
async def test_every_draft_that_waited_for_the_node_gets_its_turn(client: TestClient) -> None:
    service = _service(client, Workshop())
    waiting = [await _scoped(client, service, n) for n in ("first", "second", "third")]
    for fix in waiting:
        await service._infra(fix.id, "the node is not connected")
    await service.resume()  # one connect
    await settled(service)
    assert [(await service.get(USER, f.id)).state for f in waiting] == ["passed"] * 3


@pytest.mark.asyncio
async def test_an_older_node_that_takes_one_file_runs_them_one_by_one(client: TestClient) -> None:
    class Older(Workshop):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap == "repo.test_start" and "paths" in data:
                raise ToolError(422, "invalid_input", "('paths' was unexpected)")
            return await super().invoke(caller, node, cap, data)

    issue = await _issue(client)
    tools = Older()
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    repo = {"repo": fx.LIVE_REPO}
    # None: the caller runs them one by one
    assert await service._start_quick(ADMIN, tools.node, fix, repo, ["a.py", "b.py"]) is None


# --- a draft that does not fit the live code ---------------------------------------------------


async def _run_of(client: TestClient, program: str) -> uuid.UUID:
    """A run of ``program`` the hub started by itself (it follows another run, #264)."""
    first, run = uuid.uuid4(), uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=first, user_id=USER, prompt="p", title="t", status="done"))
        await db.flush()
        db.add(
            AgentTask(
                id=run,
                user_id=USER,
                prompt="p",
                title="t",
                status="done",
                parent_run_id=first,
                diagnosis={"program": program},
            )
        )
        await db.commit()
    return run


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("program", "why"),
    [
        ("issue_fix", f"die Edits passen nicht zum Code: {MISFIT}"),
        ("issue_repair", f"der Entwurf passt nicht mehr zum Code: {MISFIT}"),
    ],
)
async def test_a_draft_that_does_not_fit_the_code_is_planned_anew(
    client: TestClient, program: str, why: str
) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed"))
    for n in range(fx.AUTO_RETRIES + 1):  # red drafts before it: the rounds of the repair
        red = await service.create(USER, issue.id, None, f"r{n}", GOOD["edits"], [])
        await service._set(red.id, state="failed", error=f"red {n}", tests={"output": f"E {n}"})
    fix = await service.create(
        USER, issue.id, await _run_of(client, program), "x", GOOD["edits"], []
    )
    await service.refuse_draft(fix.id, why)
    await service.next_draft(await service.get(USER, fix.id), why)
    [started] = service.runs.started
    assert started["program"] == "issue_steps"
    row = await service.of_issue(USER, issue.id)
    assert not fx.repairable(row[-1]) and fx.repairable(row[0])


@pytest.mark.asyncio
async def test_a_draft_that_never_fits_stops_after_the_automatic_plans(client: TestClient) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    for n in range(fx.AUTO_RETRIES + 1):
        why = f"die Edits passen nicht zum Code: edit 1 ({'abc'[n]}.py): the old text is not there"
        run = await _run_of(client, "issue_fix")
        fix = await service.create(USER, issue.id, run, f"x{n}", GOOD["edits"], [])
        await service.refuse_draft(fix.id, why + "abc"[n])
        await service.next_draft(await service.get(USER, fix.id), why)
    assert len(service.runs.started) == fx.AUTO_RETRIES


def test_a_fault_a_reader_found_in_the_draft_is_still_repaired() -> None:
    from types import SimpleNamespace

    why = "die Edits passen nicht zum Code: hub/tests/test_x.py:3: os is imported but never used"
    assert fx.repairable(SimpleNamespace(edits=GOOD["edits"], files=[], error=why))


@pytest.mark.asyncio
async def test_a_repair_round_that_leaves_the_draft_as_it_was_ends_the_repair(
    client: TestClient,
) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed", log=RED_LOG))
    before = len(await _blocked_items(client))
    red = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, red.id)
    await settled(service)
    assert len(service.runs.started) == 1  # its first round
    # the round's two answers did not fit: project_runs files the old draft with its old test run
    red = await service.get(USER, red.id)
    why = "die Reparatur passte zweimal nicht: REPLACE SYMBOL 'f' is several symbols"
    run = await _run_of(client, fx.REPAIR_PROGRAM)
    same = await service.create(USER, issue.id, run, "x", red.edits, [])
    await service.refuse_draft(same.id, why, red.tests)
    await service.next_draft(await service.get(USER, same.id), why)
    assert len(service.runs.started) == 1
    items = await _blocked_items(client)
    assert len(items) == before + 1
    assert items[-1].summary == f"the last two drafts are the same: {why}"


@pytest.mark.asyncio
async def test_two_repaired_drafts_refused_for_one_reason_end_the_repair(
    client: TestClient,
) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    for n, found in enumerate(("1: io", "9: os", "9: re", "4: re")):
        why = f"die Edits passen nicht zum Code: hub/x.py:{found} is imported but never used"
        run = await _run_of(client, fx.REPAIR_PROGRAM)
        fix = await service.create(USER, issue.id, run, "x", edit_no(n), [])
        await service.refuse_draft(fix.id, why)
        await service.next_draft(await service.get(USER, fix.id), why)
    assert len(service.runs.started) == 3  # another name each time; then the same one again
    [item] = [i for i in await _blocked_items(client) if i.ref["node_id"] == str(issue.id)]
    assert item.summary.startswith("the last two drafts were refused for the same reason: ")


async def _silent_round(client: TestClient, service: Any, issue: Any, red: Any) -> None:
    """A repair round no model answered, as project_runs files it: the old draft, its test run."""
    why = f"{NO_ANSWER}the node is away"
    run = await _run_of(client, fx.REPAIR_PROGRAM)
    fix = await service.create(USER, issue.id, run, "x", red.edits, [])
    await service.refuse_draft(fix.id, why, red.tests)
    await service.next_draft(await service.get(USER, fix.id), why)


@pytest.mark.asyncio
async def test_a_round_no_model_answered_gets_one_more(client: TestClient) -> None:
    issue = await _issue(client)
    tools = FakeTools(test_state="failed", log=RED_LOG)
    service = _service(client, tools)
    before = len(await _blocked_items(client))
    # two drafts red in the same test: a third one would end the repair
    for n in range(2):
        tools.log = red_log(n)
        red = await service.create(USER, issue.id, None, "x", edit_no(n), [])
        await service.apply(ADMIN, red.id)
        await settled(service)
    red = await service.get(USER, red.id)
    assert len(service.runs.started) == 2
    await _silent_round(client, service, issue, red)
    assert len(service.runs.started) == 3  # no draft, so not the third one
    await _silent_round(client, service, issue, red)
    assert len(service.runs.started) == 3
    items = await _blocked_items(client)
    assert len(items) == before + 1
    assert items[-1].summary.startswith("no model answered two repair rounds in a row: ")


@pytest.mark.asyncio
async def test_a_silent_round_does_not_hide_that_the_next_one_changed_nothing(
    client: TestClient,
) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed", log=RED_LOG))
    red = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, red.id)
    await settled(service)
    red = await service.get(USER, red.id)
    await _silent_round(client, service, issue, red)
    assert len(service.runs.started) == 2
    why = "die Reparatur passte zweimal nicht: the answer has no edit block"
    run = await _run_of(client, fx.REPAIR_PROGRAM)
    same = await service.create(USER, issue.id, run, "x", red.edits, [])
    await service.refuse_draft(same.id, why, red.tests)
    await service.next_draft(await service.get(USER, same.id), why)
    assert len(service.runs.started) == 2
    assert (await _blocked_items(client))[-1].summary.startswith("the last two drafts are the same")


@pytest.mark.asyncio
async def test_the_round_after_a_silent_one_repairs_the_red_draft_with_its_own_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue = await _issue(client)
    sm = client.app.state.sessionmaker  # type: ignore[attr-defined]
    runs = RunService(sm, SimpleNamespace(), PERSON)
    runs.fixes = service = _service(client, FakeTools())
    refusal = "die Edits passen nicht zum Code: hub/x.py:3: os is imported but never used"
    red = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.refuse_draft(red.id, refusal)  # never tested: its error is all there is
    shown: list[str] = []

    async def asker(*_a: Any) -> Any:
        async def ask(_name: str, inputs: dict[str, Any]) -> tuple[str, str]:
            shown.append(inputs["failure"])
            return "", ""

        return ask

    async def live(_user: uuid.UUID, paths: list[str]) -> dict[str, str | None]:
        return {p: "a = 1\n" if p == FIX_PATH else None for p in paths}

    monkeypatch.setattr(runs, "_asker", asker)
    monkeypatch.setattr(service, "read_live", live)
    for _ in range(2):
        run = await _run_of(client, fx.REPAIR_PROGRAM)
        await runs._store.set_run(USER, issue.id, status="in_progress", task_id=run, reason="x")
        _, [problem] = await runs._repair(USER, run)
        assert problem.startswith(NO_ANSWER)
    assert shown == [refusal] * 4
