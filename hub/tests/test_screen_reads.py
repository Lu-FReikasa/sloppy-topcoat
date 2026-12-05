"""Screen text stays on the network (D131, #344): once a ``desktop.*`` capability has answered in a
run, nothing of that run goes to the internet (no ``web.*`` call, no report picture)."""

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import FakeNode, eventually, pair, tools_inventory
from tests.test_agent import finish, tool, use, wait_for
from tests.test_dev_workshop import repos as repos  # a fixture
from tests.test_web_access import FETCHED, SEARCHED
from topcoat_hub import screen_reads, web_access
from topcoat_hub.blocks.engine import BlockFailure

WINDOWS = {"windows": [{"title": "Bank statement - Viewer", "process": "viewer.exe"}]}


def test_the_budget_closes_the_internet_after_a_screen_read() -> None:
    budget = web_access.WebBudget()
    for cap in ("web.search", "web.fetch", "web.images", "research.report.image", "github.read"):
        assert not budget.closed(cap)
    budget.note_result("docker.ps", {}, "E1")
    assert budget.refusal("web.search", {"query": "x"}) is None
    budget.note_result("desktop.windows", WINDOWS, "E2")
    for cap in ("web.search", "web.fetch", "web.images", "research.report.image", "github.read"):
        assert budget.refusal(cap, {"query": "x", "url": "https://example.org"}) == (
            screen_reads.REFUSAL
        )
        assert budget.closed(cap), cap
    # the machine's own reads go on
    assert budget.refusal("docker.ps", {}) is None and not budget.closed("docker.ps")


def test_what_leaves_the_network() -> None:
    # github.* sends its query, repository and path to GitHub (#362)
    for cap in ("web.search", "web.fetch", "web.images", "research.report.image", "github.read"):
        assert screen_reads.leaves_network(cap), cap
    for cap in ("desktop.windows", "docker.ps", "repo.status", "research.report", "githubx.read"):
        assert not screen_reads.leaves_network(cap), cap


def test_which_workshop_runs_have_a_network() -> None:
    def config(network: str, templates: list[str]) -> dict[str, Any]:
        runner = {"type": "docker", "network": network, "network_templates": templates}
        return {"tools": {"workshop": {"runner": runner}}}

    on = config("workshop-net", ["pytest", "build-node"])
    for cap in ("repo.test", "repo.test_start"):
        assert screen_reads.may_leave_network(cap)
        assert screen_reads.run_has_network(on, cap, "pytest")
        assert not screen_reads.run_has_network(on, cap, "make-check")
        assert not screen_reads.run_has_network(on, cap, None)
    # the build's key is the runner's build-node, whatever the repository's test template
    assert screen_reads.run_has_network(on, "repo.build_node", "make-check")
    assert not screen_reads.run_has_network(
        config("workshop-net", ["pytest"]), "repo.build_node", ""
    )
    # no network at all, no workshop config, a capability that runs no code
    assert not screen_reads.run_has_network(config("", ["pytest"]), "repo.test", "pytest")
    assert not screen_reads.run_has_network({}, "repo.test", "pytest")
    assert not screen_reads.run_has_network(None, "repo.test", "pytest")
    assert not screen_reads.run_has_network({"tools": {"workshop": None}}, "repo.test", "pytest")
    for cap in ("repo.test_status", "repo.read", "repo.diff", "web.search"):
        assert not screen_reads.may_leave_network(cap)
        assert not screen_reads.run_has_network(on, cap, "pytest")


def a_screen_node(client: TestClient, connect) -> tuple[str, FakeNode]:
    """A tool node with the web and the desktop helper; desktop.* switched on by hand."""
    node_id, key = pair(client, "tools-alpha", role="tools")
    node = connect(node_id, key)
    inv = tools_inventory()
    for name in ("web.search", "web.fetch", "desktop.windows"):
        inv["capabilities"].append(
            {
                "name": name,
                "description": f"{name} (test)",
                "read_only": True,
                "input_schema": {"type": "object", "additionalProperties": True},
            }
        )
    node.inventory = inv
    node.capability_answers["web.search"] = SEARCHED
    node.capability_answers["web.fetch"] = FETCHED
    node.capability_answers["desktop.windows"] = WINDOWS
    node.handshake()
    node.serve()

    def offered() -> None:
        listed = client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["offered"]
        assert listed

    eventually(offered)
    cfg = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["config"]
    cfg["capabilities"] = sorted({*cfg["capabilities"], "desktop.windows"})
    r = client.put(f"/api/nodes/{node_id}/config", headers=AUTH, json=cfg)
    assert r.status_code == 200, r.text
    return node_id, node


def _start(client: TestClient, **kw: Any) -> str:
    from topcoat_hub.auth import CurrentUser
    from topcoat_hub.models import DEV_ADMIN_ID

    admin = CurrentUser(id=str(DEV_ADMIN_ID), name="admin", role="admin")
    agents = client.app.state.agents

    async def go() -> str:
        return str((await agents.start(admin, "what is on my screen?", None, **kw)).id)

    return eventually(lambda: client.portal.call(go))


def _refused(t: dict[str, Any]) -> list[dict[str, Any]]:
    obs = [s["data"] for s in t["steps"] if s["kind"] == "observation"]
    return [o for o in obs if (o.get("tool") or {}).get("code") == "web_limit"]


def test_a_run_that_read_the_screen_asks_the_web_nothing(client: TestClient, connect) -> None:
    _, node = a_screen_node(client, connect)
    use(
        client,
        tool("tools-alpha", "desktop.windows"),
        tool("tools-alpha", "web.search", query="Bank statement viewer"),
        tool("tools-alpha", "web.fetch", url="https://docs.example.org/oom"),
        finish("A bank statement is open."),
    )
    t = wait_for(client, _start(client), "done")
    assert [c["capability"] for c in node.capability_calls] == ["desktop.windows"]
    refused = _refused(t)
    assert len(refused) == 2 and all("read the person's screen" in o["text"] for o in refused)


def test_the_web_stays_open_before_the_screen_and_when_the_helper_did_not_answer(
    client: TestClient, connect
) -> None:
    _, node = a_screen_node(client, connect)
    node.capability_answers["desktop.windows"] = {
        "error": {"code": "capability_failed", "message": "no desktop helper runs"}
    }
    use(
        client,
        tool("tools-alpha", "web.search", query="container oom restart"),
        tool("tools-alpha", "desktop.windows"),
        tool("tools-alpha", "web.fetch", url="https://docs.example.org/oom"),
        finish("Raise the memory limit."),
    )
    t = wait_for(client, _start(client), "done")
    assert [c["capability"] for c in node.capability_calls] == [
        "web.search",
        "desktop.windows",
        "web.fetch",
    ]
    assert _refused(t) == []


def test_a_task_a_block_program_starts_after_its_screen_read_asks_the_web_nothing(
    client: TestClient, connect
) -> None:
    _, node = a_screen_node(client, connect)
    use(client, tool("tools-alpha", "web.search", query="Bank statement"), finish("Done."))
    t = wait_for(client, _start(client, screen_read=True), "done")
    assert node.capability_calls == []
    assert len(_refused(t)) == 1


def test_a_screen_read_of_one_check_closes_the_web_for_the_coordinators_other_checks(
    client: TestClient,
) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.models import DEV_ADMIN_ID, ToolCall

    sm = client.app.state.sessionmaker
    other = uuid.uuid4()

    async def go() -> dict[str, bool]:
        async with sm() as db:
            store = AgentStore(db, DEV_ADMIN_ID)
            coordinator = await store.create_task("p", None, "gui", kind="coordinator")
            reader = await store.create_task("p", None, "gui", parent_id=coordinator.id)
            sibling = await store.create_task("p", None, "gui", parent_id=coordinator.id)
            alone = await store.create_task("p", None, "gui")
            failed = await store.create_task("p", None, "gui")
            ids = {
                "coordinator": coordinator.id,
                "reader": reader.id,
                "sibling": sibling.id,
                "alone": alone.id,
                "failed": failed.id,
            }
            row = dict(user_id=DEV_ADMIN_ID, node_name="n", input={}, via="agent")
            db.add(ToolCall(capability="desktop.focus", task_id=reader.id, ok=True, **row))
            db.add(ToolCall(capability="desktop.windows", task_id=failed.id, ok=False, **row))
            db.add(ToolCall(capability="docker.ps", task_id=alone.id, ok=True, **row))
            await db.commit()
            out = {k: await screen_reads.read_in_run(db, DEV_ADMIN_ID, v) for k, v in ids.items()}
            # another person never learns of this run
            out["other"] = await screen_reads.read_in_run(db, other, sibling.id)
            return out

    got = client.portal.call(go)
    assert got == {
        "coordinator": True,
        "reader": True,
        "sibling": True,
        "alone": False,
        "failed": False,
        "other": False,
    }


def test_a_run_that_read_the_screen_runs_no_workshop_test_with_a_network(
    client: TestClient, connect, repos
) -> None:
    from tests.test_dev_workshop import _runner, dev_node
    from tests.test_tools import set_config

    _, screen = a_screen_node(client, connect)
    repos("app", "acme/app", "test-branch", "pytest")
    dev_id, dev = dev_node(client, connect)
    dev.capability_answers["repo.test_start"] = {"job_id": "j1", "state": "running"}
    set_config(client, dev_id, _runner("workshop-net", ["pytest"]))
    use(
        client,
        tool("tools-alpha", "desktop.windows"),
        tool("dev-alpha", "repo.test_start", repo="app"),
        finish("A bank statement is open."),
    )
    t = wait_for(client, _start(client), "done")
    assert [c["capability"] for c in screen.capability_calls] == ["desktop.windows"]
    assert not any(c["capability"] == "repo.test_start" for c in dev.capability_calls)
    obs = [s["data"] for s in t["steps"] if s["kind"] == "observation"]
    refused = [o for o in obs if (o.get("tool") or {}).get("code") == screen_reads.REFUSED_CODE]
    assert len(refused) == 1 and "read the person's screen" in refused[0]["text"]

    # without a network for its template the same test runs
    set_config(client, dev_id, _runner("workshop-net", ["make-check"]))
    use(
        client,
        tool("tools-alpha", "desktop.windows"),
        tool("dev-alpha", "repo.test_start", repo="app"),
        finish("A bank statement is open."),
    )
    wait_for(client, _start(client), "done")
    assert [
        c["capability"] for c in dev.capability_calls if c["capability"] == "repo.test_start"
    ] == ["repo.test_start"]


def test_a_block_program_asks_the_web_nothing_after_it_read_the_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from topcoat_hub.blocks import service

    invoked: list[str] = []

    class Tools:
        async def available(self, caller: Any) -> list[dict[str, Any]]:
            return [
                {"capability": c, "node": "pc", "node_id": "00000000-0000-0000-0000-000000000001"}
                for c in ("desktop.windows", "web.search", "repo.test")
            ]

        async def invoke(
            self, caller: Any, node_id: Any, capability: str, given: Any, **kw: Any
        ) -> Any:
            invoked.append(capability)
            offline.append(kw.get("offline", False))
            return {"ok": True, "output": WINDOWS if capability.startswith("desktop.") else {}}

    class Agents:
        tools = Tools()

        async def _within_application(self, user: Any, app: Any, scope: Any) -> None:
            return None

    offline: list[bool] = []
    monkeypatch.setattr(service.tool_groups, "apply_scope", lambda usable, scope: usable)
    settings = SimpleNamespace(agent_tools_wait_seconds=60.0)
    person = SimpleNamespace(uuid="u", is_admin=True, via_key=False)
    ports = service.HubBlockPorts(None, Agents(), None, settings, person)  # type: ignore[arg-type]

    async def run() -> None:
        await ports.tool("web.search", {"query": "x"}, None, "dev")  # before: allowed
        await ports.tool("repo.test", {"repo": "app"}, None, "dev")
        out = await ports.tool("desktop.windows", {}, None, "dev")
        assert json.loads(out.text) == WINDOWS
        with pytest.raises(BlockFailure, match="read the person's screen"):
            await ports.tool("web.search", {"query": "Bank statement"}, None, "dev")
        # the tool service decides whether this node runs it with a network
        await ports.tool("repo.test", {"repo": "app"}, None, "dev")

    asyncio.run(run())
    assert invoked == ["web.search", "repo.test", "desktop.windows", "repo.test"]
    assert offline == [False, False, False, True]
    assert ports.screen_read


def test_an_agent_block_hands_the_screen_read_on_and_learns_of_its_tasks_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from topcoat_hub.blocks import service

    given: list[bool] = []

    class FakeCheck:
        def __init__(self, *a: Any, **kw: Any) -> None:
            given.append(kw.get("screen_read", False))
            self.result = SimpleNamespace(
                task=SimpleNamespace(id="t1", status="done", summary="read", diagnosis={}),
                error="",
                reason="",
            )

        async def events(self) -> Any:
            return
            yield

    class NoReports:
        def __init__(self, *a: Any) -> None:
            pass

        async def by_task(self, task_id: Any) -> None:
            return None

    class DB:
        async def __aenter__(self) -> Any:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

    reads = iter([True])

    async def read_in_run(db: Any, user_id: Any, task_id: Any) -> bool:
        return next(reads)  # asked once: the first task read the screen

    monkeypatch.setattr(service, "ToolCheck", FakeCheck)
    monkeypatch.setattr(service, "ReportStore", NoReports)
    monkeypatch.setattr(service.screen_reads, "read_in_run", read_in_run)
    ports = service.HubBlockPorts(None, None, None, None, SimpleNamespace(uuid="u"))  # type: ignore[arg-type]
    ports.sessionmaker = lambda: DB()  # type: ignore[assignment]

    async def run() -> None:
        await ports.agent("look at my screen", "dev", "default", None)
        await ports.agent("now search for it", "dev", "default", None)

    asyncio.run(run())
    assert given == [False, True]
