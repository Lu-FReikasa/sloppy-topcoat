"""A fix draft fails only for what it does (issue_fixes.py): a workshop that is away, busy or left
in the middle of another draft leaves the draft waiting, and a draft that does not fit the live code
is planned anew instead of repaired."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import ADMIN, GOOD, USER, FakeTools, _issue, _service, settled
from topcoat_hub import issue_fixes as fx
from topcoat_hub.models import AgentTask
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

    async def _maybe_break(self, cap: str) -> dict[str, Any] | None:
        fault = self.breaks.pop(cap, None)
        if isinstance(fault, Exception):
            raise fault
        return {"ok": False, "error": {"message": fault}} if fault else None

    async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: dict[str, Any]) -> Any:
        if (broken := await self._maybe_break(cap)) is not None:
            return broken
        if cap == "repo.start":
            if self.changed and not data.get("discard"):
                return {"ok": False, "error": {"message": "the worktree has changes"}}
            self.branch, self.changed = f"topcoat/{data['topic']}", []
        if cap == "repo.commit":
            self.changed = []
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
    assert started["program"] == "issue_fix"  # planned anew: a repair could not apply it either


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
    await service.resume()
    await settled(service)
    assert tools.branch == "topcoat/live" and tools.changed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["somebody-else", "the-fix"])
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
    tools.branch = branch if where == "the-fix" else "topcoat/work-1"
    tools.changed = ["M hub/src/topcoat_hub/by_hand.py"]
    fix = await service.create(USER, issue.id, None, "y", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert tools.changed == ["M hub/src/topcoat_hub/by_hand.py"]
    waiting = await service.get(USER, fix.id)
    assert waiting.state == "draft" and "unsaved changes" in str(waiting.error)
    assert service.runs.started == []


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
    assert started["program"] == ("issue_steps" if program == "issue_repair" else "issue_fix")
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
