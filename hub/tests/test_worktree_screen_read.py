"""The workshop's scratch copy carries the screen-read mark (D131, #477 option a): a run that read
the screen and changed the shared copy marks it, and tests of agents and programs with a network
are refused on it until a reset or a new work branch leaves it clean."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_dev_workshop import ADMIN_ID, _runner, dev_node, repos  # noqa: F401
from tests.test_tools import audit_rows, set_config
from topcoat_hub import screen_reads
from topcoat_hub.screen_reads import (
    branch_carried,
    branch_marked,
    listed_marked,
    repository_new,
    worktree_after,
    worktree_before,
    worktree_marked,
    worktree_pushed,
)

# --- the mark itself ------------------------------------------------------------------------------


def test_a_marked_change_marks_the_copy_until_a_reset_or_a_new_branch() -> None:
    st = worktree_before(None, "repo.edit")
    assert worktree_marked(st)
    assert worktree_after(st, "repo.reset", {}, {"clean": True}, False) is None
    st = worktree_before(None, "repo.write")
    assert worktree_after(st, "repo.start", {"topic": "x"}, {"branch": "topcoat/x"}, False) is None
    # reads and unmarked calls leave it alone
    assert worktree_before(None, "repo.read") == {}
    assert not worktree_marked(worktree_before(None, "repo.read"))


def test_a_marked_commit_marks_its_branch_and_a_reset_keeps_that() -> None:
    st = worktree_before(None, "repo.commit")
    st = worktree_after(st, "repo.commit", {}, {"branch": "topcoat/a", "kept": True}, True)
    assert worktree_marked(st) and st is not None and st["branches"] == ["topcoat/a"]
    # the reset throws away nothing that was committed: the copy is still on the marked branch
    st = worktree_after(st, "repo.reset", {}, {"clean": True}, False)
    assert worktree_marked(st)
    # another branch from the default branch is clean, the marked one is still known
    st = worktree_after(st, "repo.start", {"topic": "b"}, {"branch": "topcoat/b"}, False)
    assert not worktree_marked(st) and st is not None and st["branches"] == ["topcoat/a"]
    # going on with the marked branch as it is marks the copy again
    back = worktree_after(
        st,
        "repo.start",
        {"topic": "a", "continue": True},
        {"branch": "topcoat/a", "continued": True},
        False,
    )
    assert worktree_marked(back)
    # starting it again from the default branch cleans the copy
    again = worktree_after(st, "repo.start", {"topic": "a"}, {"branch": "topcoat/a"}, False)
    assert not worktree_marked(again)


def test_a_commit_without_a_branch_or_an_unknown_branch_stays_marked() -> None:
    st = worktree_after(worktree_before(None, "repo.commit"), "repo.commit", {}, {}, True)
    assert worktree_marked(st)
    assert worktree_marked({"branches": ["topcoat/a"], "current": None})
    # an unmarked run's commit marks nothing
    assert worktree_after(None, "repo.commit", {}, {"branch": "topcoat/c"}, False) is None


def test_an_unmarked_commit_of_marked_changes_marks_its_branch() -> None:
    """``repo.commit`` keeps every change of the copy (``git add -A``): when an unmarked run or the
    person commits what a marked run left, the branch holds it and must stay marked after a new
    branch, or going back to it with ``continue`` would test it with a network."""
    st = worktree_before(None, "repo.edit")  # e.g. a confirmed proposal of a marked run
    st = worktree_after(st, "repo.commit", {}, {"branch": "topcoat/v-1", "kept": True}, False)
    assert worktree_marked(st) and st is not None and st["branches"] == ["topcoat/v-1"]
    assert not st["changed"]  # the commit took every change along
    st = worktree_after(st, "repo.start", {"topic": "other"}, {"branch": "topcoat/other"}, False)
    assert not worktree_marked(st)
    back = worktree_after(
        st,
        "repo.start",
        {"topic": "v-1", "continue": True},
        {"branch": "topcoat/v-1", "continued": True},
        False,
    )
    assert worktree_marked(back)


def test_a_push_of_marked_changes_marks_its_branch() -> None:
    """``repo.push`` commits the copy's changes on the branch, and that commit stays there when
    the push after it fails: a reset or another branch in between does not clear it."""
    st = worktree_pushed(worktree_before(None, "repo.edit"), "topcoat/v-1")
    assert worktree_marked(worktree_after(st, "repo.reset", {}, {"clean": True}, False))
    st = worktree_after(st, "repo.start", {"topic": "b"}, {"branch": "topcoat/b"}, False)
    assert not worktree_marked(st) and st is not None and st["branches"] == ["topcoat/v-1"]
    # a push of unmarked changes marks nothing
    assert worktree_pushed(None, "topcoat/v-1") is None
    assert worktree_pushed(st, "topcoat/b") == st


def test_a_branch_is_marked_by_a_commit_and_by_what_it_took_over() -> None:
    st = {"branches": ["topcoat/a"], "current": "topcoat/b", "changed": False}
    assert branch_marked(st, "topcoat/a")
    assert not branch_marked(st, "topcoat/b") and not branch_marked(None, "main")
    assert branch_carried(st, "topcoat/b", "main") == st and branch_carried(None, "a", "b") is None
    taken = branch_carried(st, "topcoat/a", "main")
    assert branch_marked(taken, "main") and branch_marked(taken, "topcoat/a")
    assert branch_carried(taken, "topcoat/a", "main") == taken
    # marked changes without a known commit count for the work branch the copy is on
    changed = worktree_before(None, "repo.commit")
    assert branch_marked(changed, "topcoat/b") and not branch_marked(changed, "main")
    on_b = {**changed, "current": "topcoat/b"}
    assert branch_marked(on_b, "topcoat/b") and not branch_marked(on_b, "topcoat/c")


def test_a_topic_started_again_leaves_the_repositorys_branch_marked() -> None:
    """``repo.start`` resets the copy's branch; the repository's own one keeps its commits."""
    st = {"branches": ["topcoat/a"], "current": "topcoat/a", "changed": False}
    start = {"branch": "topcoat/a", "based_on": "origin/main"}
    again = worktree_after(st, "repo.start", {"topic": "a"}, start, False)
    assert branch_marked(again, "topcoat/a") and not worktree_marked(again)
    assert worktree_after(again, "repo.start", {"topic": "a"}, start, False) == again
    later = worktree_after(again, "repo.start", {"topic": "b"}, {**start, "branch": "b"}, False)
    assert branch_marked(later, "topcoat/a") and not branch_marked(later, "b")


def test_a_commit_whose_answer_was_lost_leaves_its_branch_marked() -> None:
    lost = worktree_before(
        {"branches": [], "current": "topcoat/a", "changed": False}, "repo.commit"
    )
    for step, answer in (("repo.reset", {}), ("repo.start", {"branch": "topcoat/b"})):
        st = worktree_after(lost, step, {}, answer, False)
        assert branch_marked(st, "topcoat/a") and not branch_marked(st, "topcoat/b")
        assert not worktree_marked(st)


def test_a_new_repository_has_no_marked_branch_of_an_old_one() -> None:
    st = {"branches": ["main", "topcoat/a"], "kept": ["topcoat/c"], "current": "topcoat/b"}
    assert repository_new(st) is None and repository_new(None) is None
    left = repository_new({**st, "changed": True})
    assert worktree_marked(left) and not branch_marked(left, "main")


def test_a_work_branch_from_a_marked_default_branch_is_marked() -> None:
    st = {"branches": ["main"], "current": "topcoat/a", "changed": False}
    start = {"branch": "topcoat/b", "based_on": "origin/main"}
    st = worktree_after(st, "repo.start", {"topic": "b"}, start, False) or {}
    assert branch_marked(st, "topcoat/b") and branch_marked(st, "main")
    assert not worktree_marked(st)  # what may run with a network stays as it was


def test_the_nodes_counts_show_a_step_whose_answer_was_lost() -> None:
    def listed(ahead: int, behind: int) -> list[dict[str, Any]]:
        return [
            {"name": "main", "default": True, "ahead": 0, "behind": 0},
            {"name": "topcoat/a", "ahead": ahead, "behind": 1},
            {"name": "feature", "ahead": 2, "behind": behind},
        ]

    st = {"branches": ["topcoat/a"], "current": "topcoat/a", "changed": False}
    assert listed_marked(st, listed(1, 0)) == {"topcoat/a"}
    assert listed_marked(st, listed(0, 1)) == {"topcoat/a", "main"}
    assert listed_marked(st, listed(0, 0)) == {"topcoat/a", "main", "feature"}
    assert listed_marked(None, listed(0, 0)) == set()
    # changes without a commit are not in the default branch
    changed = {"changed": True, "current": "topcoat/a"}
    assert listed_marked(changed, listed(0, 0)) == {"topcoat/a"}


# --- through the tool service ------------------------------------------------------------------


def _calls(client: TestClient, connect: Any, repos: Any) -> tuple[str, Any, Any]:  # noqa: F811
    repos("app", "acme/app", "test-branch", "pytest")
    node_id, node = dev_node(client, connect)
    node.capability_answers.update(
        {
            "repo.write": {"bytes": 5},
            "repo.reset": {"repo": "app", "clean": True},
            "repo.start": {"repo": "app", "branch": "topcoat/new"},
            "repo.test_start": {"job_id": "j1"},
        }
    )

    def on(cfg: dict[str, Any]) -> None:
        _runner("workshop-net", ["pytest"])(cfg)
        cfg["capabilities"] = [*cfg.get("capabilities", []), "repo.write", "repo.reset"]
        cfg["capabilities"].append("repo.start")

    set_config(client, node_id, on)
    tools = client.app.state.tools

    def call(via: str, capability: str, tool_input: dict[str, Any], offline: bool = False) -> Any:
        from topcoat_hub.tools import Caller

        caller = Caller(user_id=ADMIN_ID, admin=True, via=via)

        async def go() -> dict[str, Any]:
            return await tools.invoke(
                caller, uuid.UUID(node_id), capability, tool_input, offline=offline
            )

        return client.portal.call(go)

    return node_id, node, call


@pytest.mark.parametrize("capability", ["repo.test", "repo.test_start"])
def test_an_unmarked_run_tests_no_marked_copy_with_a_network(
    client: TestClient,
    connect: Any,
    repos: Any,  # noqa: F811
    capability: str,
) -> None:
    from topcoat_hub.tools import ToolError

    node_id, node, call = _calls(client, connect, repos)
    assert call("agent", capability, {"repo": "app"})["ok"] is True  # nothing marked yet
    # a run that read the screen writes into the shared copy
    assert call("agent", "repo.write", {"repo": "app", "path": "a.py", "content": "x"}, True)["ok"]
    with pytest.raises(ToolError) as refused:
        call("agent", capability, {"repo": "app"})  # a later run that read nothing
    assert refused.value.status == 403
    assert refused.value.code == screen_reads.WORKTREE_REFUSED_CODE
    assert audit_rows(node_id)[-1]["code"] == screen_reads.WORKTREE_REFUSED_CODE
    assert node.capability_calls[-1]["capability"] == "repo.write"
    # the person's own run from the page is not an agent's: it goes on
    assert call("gui", capability, {"repo": "app"})["ok"] is True
    # without a network for the template it goes on too
    set_config(client, node_id, _runner("workshop-net", ["make-check"]))
    assert call("agent", capability, {"repo": "app"})["ok"] is True
    set_config(client, node_id, _runner("workshop-net", ["pytest"]))
    with pytest.raises(ToolError):
        call("agent", capability, {"repo": "app"})
    # a reset leaves the copy clean
    assert call("gui", "repo.reset", {"repo": "app"})["ok"] is True
    assert call("agent", capability, {"repo": "app"})["ok"] is True


def test_a_new_branch_leaves_the_copy_clean_and_a_failed_change_still_marks(
    client: TestClient,
    connect: Any,
    repos: Any,  # noqa: F811
) -> None:
    from topcoat_hub.tools import ToolError

    _, node, call = _calls(client, connect, repos)
    node.capability_answers["repo.write"] = {
        "error": {"code": "capability_failed", "message": "disk full"}
    }
    out = call("agent", "repo.write", {"repo": "app", "path": "a.py", "content": "x"}, True)
    assert out["ok"] is False  # it may have written a part
    with pytest.raises(ToolError):
        call("agent", "repo.test", {"repo": "app"})
    assert call("agent", "repo.start", {"repo": "app", "topic": "new"})["ok"]
    assert call("agent", "repo.test", {"repo": "app"})["ok"] is True
    # an unmarked run's change marks nothing
    node.capability_answers["repo.write"] = {"bytes": 5}
    assert call("agent", "repo.write", {"repo": "app", "path": "b.py", "content": "y"})["ok"]
    assert call("agent", "repo.test", {"repo": "app"})["ok"] is True


def test_every_dev_node_has_a_mark_of_its_own(
    client: TestClient,
    connect: Any,
    repos: Any,  # noqa: F811
) -> None:
    from topcoat_hub.tools import Caller

    first, _, call = _calls(client, connect, repos)
    second, _ = dev_node(client, connect, "dev-beta")
    devrepos, tools = client.app.state.devrepos, client.app.state.tools
    caller = Caller(user_id=ADMIN_ID, admin=True, via="agent")

    def marked() -> tuple[bool, bool]:
        async def go() -> tuple[bool, bool]:
            return (
                await devrepos.worktree_marked(ADMIN_ID, uuid.UUID(first), "app"),
                await devrepos.worktree_marked(ADMIN_ID, uuid.UUID(second), "app"),
            )

        return client.portal.call(go)

    def edit_on_second() -> None:
        async def go() -> None:
            args = {"repo": "app", "path": "VERSION"}
            await tools.invoke(caller, uuid.UUID(second), "repo.edit", args, offline=True)

        client.portal.call(go)

    edit_on_second()
    assert marked() == (False, True)
    assert call("agent", "repo.test", {"repo": "app"})["ok"] is True  # the first copy is clean
    # a new branch or a reset on the first node says nothing about the copy on the second
    assert call("agent", "repo.start", {"repo": "app", "topic": "new"})["ok"] is True
    assert call("gui", "repo.reset", {"repo": "app"})["ok"] is True
    assert marked() == (False, True)


def test_a_name_that_is_added_again_finds_the_mark_of_its_copy(
    client: TestClient,
    connect: Any,
    repos: Any,  # noqa: F811
) -> None:
    from topcoat_hub.tools import ToolError

    _, _, call = _calls(client, connect, repos)
    assert call("agent", "repo.write", {"repo": "app", "path": "a.py", "content": "x"}, True)["ok"]
    assert client.delete("/api/dev/repos/app", headers=AUTH).status_code == 204
    repos("app", "acme/app", "test-branch", "pytest")
    with pytest.raises(ToolError) as refused:
        call("agent", "repo.test", {"repo": "app"})
    assert refused.value.code == screen_reads.WORKTREE_REFUSED_CODE
    assert call("gui", "repo.reset", {"repo": "app"})["ok"] is True  # clean from here on
    assert call("agent", "repo.test", {"repo": "app"})["ok"] is True


# --- the runs pass their mark on changes ---------------------------------------------------------


def test_a_confirmed_change_a_marked_run_proposed_marks_the_copy(
    client: TestClient,
    connect: Any,
    repos: Any,  # noqa: F811
) -> None:
    """D99: a run proposes its file changes and the person confirms each; when the run read the
    screen, its text is in the shared copy after the click."""
    from tests.test_screen_read_mark import _desktop_read
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.tools import Caller

    repos("app", "acme/app", "test-branch", "pytest")
    node_id, _ = dev_node(client, connect)
    store = client.app.state.sessionmaker
    devrepos = client.app.state.devrepos

    async def task(read: bool) -> uuid.UUID:
        async with store() as db:
            t = await AgentStore(db, ADMIN_ID).create_task("p", None, "gui")
            if read:
                _desktop_read(db, ADMIN_ID, t.id)
            await db.commit()
            return t.id

    def confirm(task_id: uuid.UUID | None) -> bool:
        caller = Caller(user_id=ADMIN_ID, admin=True, via="gui")

        async def go() -> bool:
            out = await client.app.state.tools.execute_confirmed(
                caller, uuid.UUID(node_id), "repo.edit", {"repo": "app", "path": "VERSION"},
                uuid.uuid4(), "a" * 64, task_id,
            )  # fmt: skip
            assert out["ok"] is True
            return await devrepos.worktree_marked(ADMIN_ID, uuid.UUID(node_id), "app")

        return client.portal.call(go)

    assert not confirm(None)
    assert not confirm(client.portal.call(task, False))
    assert confirm(client.portal.call(task, True))


def test_a_block_program_that_read_the_screen_passes_its_mark_on_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from types import SimpleNamespace

    from topcoat_hub.blocks import service

    offline: dict[str, bool] = {}

    class Tools:
        async def available(self, caller: Any) -> list[dict[str, Any]]:
            return [
                {"capability": c, "node": "pc", "node_id": "00000000-0000-0000-0000-000000000001"}
                for c in ("desktop.windows", "repo.write", "repo.read")
            ]

        async def invoke(
            self, caller: Any, node_id: Any, capability: str, given: Any, **kw: Any
        ) -> Any:
            offline[capability] = kw.get("offline", False)
            return {"ok": True, "output": {"windows": []}}

    class Agents:
        tools = Tools()

        async def _within_application(self, user: Any, app: Any, scope: Any) -> None:
            return None

    monkeypatch.setattr(service.tool_groups, "apply_scope", lambda usable, scope: usable)
    settings = SimpleNamespace(agent_tools_wait_seconds=60.0)
    person = SimpleNamespace(uuid="u", is_admin=True, via_key=False)
    ports = service.HubBlockPorts(None, Agents(), None, settings, person)  # type: ignore[arg-type]

    async def run() -> None:
        await ports.tool("repo.write", {"repo": "app", "path": "a", "content": "x"}, None, "dev")
        assert offline["repo.write"] is False
        await ports.tool("desktop.windows", {}, None, "dev")
        await ports.tool("repo.read", {"repo": "app", "path": "a"}, None, "dev")
        await ports.tool("repo.write", {"repo": "app", "path": "a", "content": "y"}, None, "dev")

    asyncio.run(run())
    assert offline["repo.write"] is True and offline["repo.read"] is False
