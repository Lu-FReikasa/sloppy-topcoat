"""The GitHub reader as a tool plug-in (D105 step 4, issue #21): a node that offers ``github.read``
takes over the hub's virtual GitHub tool while it is connected and switched on; stopping it falls
back to the hub's tool, and it can be replaced while the hub runs. The plug-in is a fake node; the
hub's own tool is a stand-in that records what reached it."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.fakenode import FakeNode, eventually, pair, tools_inventory
from tests.users import make_user
from topcoat_hub import github_access as gh
from topcoat_hub.agent_service import ToolsAdapter
from topcoat_hub.tools import Caller, ToolError

PLUGIN_ANSWER = {"repo": "owner/name", "note": gh.DATA_NOTE, "prs": [{"number": 7}]}


class HubGitHub:
    """The hub's own GitHub tool as far as the routing sees it."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def offer(self, caller: Caller) -> list[dict[str, Any]]:
        return [gh.github_tool()] if caller.admin else []

    async def run_tool(
        self, caller: Caller, capability: str, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        if not caller.admin:
            raise ToolError(403, "forbidden", "GitHub access is for admins only")
        self.calls.append(tool_input)
        return {"ok": True, "output": {"from": "hub"}, "at": None, "bytes": 0}


def plugin_inventory() -> dict[str, Any]:
    inv = tools_inventory()
    inv["capabilities"] = [
        *inv["capabilities"],
        {
            "name": gh.CAPABILITY,
            "description": gh.DESCRIPTION,
            "read_only": True,
            "input_schema": gh.SCHEMA,
        },
    ]
    return inv


def start_plugin(client: TestClient, connect: Any, node_id: str, key: Any) -> FakeNode:
    node = connect(node_id, key)
    node.inventory = plugin_inventory()
    node.capability_answers[gh.CAPABILITY] = lambda inp: {**PLUGIN_ANSWER, "asked": inp}
    node.handshake()
    node.serve()

    def online() -> None:
        assert client.portal.call(client.app.state.tools.sessions.get, uuid.UUID(node_id))
        caps = client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()
        assert gh.CAPABILITY in {c["name"] for c in caps["offered"]}

    eventually(online)
    return node


def offered(client: TestClient, adapter: ToolsAdapter, caller: Caller) -> list[tuple[str, str]]:
    return [
        (t["node"], t["node_id"])
        for t in client.portal.call(adapter.available, caller)
        if t["capability"] == gh.CAPABILITY
    ]


def call(
    client: TestClient, adapter: ToolsAdapter, caller: Caller, node_id: uuid.UUID
) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        return await adapter.invoke(caller, node_id, gh.CAPABILITY, {"what": "prs"})

    return client.portal.call(run)


def setup(client: TestClient, connect: Any) -> tuple[ToolsAdapter, HubGitHub, str, Any, FakeNode]:
    node_id, key = pair(client, "github-plugin", role="tools")
    # a tool node gets github.read switched on by default (proto/capabilities.json)
    cfg = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["config"]
    assert gh.CAPABILITY in cfg["capabilities"]
    node = start_plugin(client, connect, node_id, key)
    hub = HubGitHub()
    return ToolsAdapter(client.app.state.tools, github=hub), hub, node_id, key, node  # type: ignore[arg-type]


def test_the_plugin_takes_over_and_the_hub_tool_comes_back_when_it_stops(
    client: TestClient, connect: Any
) -> None:
    admin = Caller(make_user(TEST_DB_URL, "gh-admin")[0], True, "agent")
    adapter, hub, node_id, key, node = setup(client, connect)

    # connected and switched on: the agent is offered the plug-in, not the hub's tool
    assert offered(client, adapter, admin) == [("github-plugin", node_id)]
    out = call(client, adapter, admin, uuid.UUID(node_id))
    assert out["output"]["prs"] == [{"number": 7}] and out["output"]["asked"] == {"what": "prs"}
    # a call addressed to the hub's tool (an older run, a stored plan) goes to the plug-in too
    out = call(client, adapter, admin, gh.GITHUB_NODE_ID)
    assert out["output"]["repo"] == "owner/name"
    assert len(node.capability_calls) == 2 and hub.calls == []

    # stopped: the hub's tool is offered again, and a call to the gone plug-in falls back to it
    node.close()

    def gone() -> None:
        sessions = client.app.state.tools.sessions
        assert client.portal.call(sessions.get, uuid.UUID(node_id)) is None

    eventually(gone)
    assert offered(client, adapter, admin) == [(gh.GITHUB_NODE, str(gh.GITHUB_NODE_ID))]
    assert call(client, adapter, admin, uuid.UUID(node_id))["output"] == {"from": "hub"}
    assert call(client, adapter, admin, gh.GITHUB_NODE_ID)["output"] == {"from": "hub"}
    assert len(hub.calls) == 2

    # replaced while the hub runs: the new process connects as the same node and takes over again
    new = start_plugin(client, connect, node_id, key)
    assert offered(client, adapter, admin) == [("github-plugin", node_id)]
    assert call(client, adapter, admin, gh.GITHUB_NODE_ID)["output"]["prs"] == [{"number": 7}]
    assert len(new.capability_calls) == 1 and len(hub.calls) == 2
    new.close()


def test_switched_off_on_the_node_the_hub_tool_answers(client: TestClient, connect: Any) -> None:
    admin = Caller(make_user(TEST_DB_URL, "gh-admin2")[0], True, "agent")
    adapter, hub, node_id, _, node = setup(client, connect)
    cfg = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["config"]
    cfg["capabilities"] = [c for c in cfg["capabilities"] if c != gh.CAPABILITY]
    r = client.put(f"/api/nodes/{node_id}/config", headers=AUTH, json=cfg)
    assert r.status_code == 200, r.text
    assert offered(client, adapter, admin) == [(gh.GITHUB_NODE, str(gh.GITHUB_NODE_ID))]
    assert call(client, adapter, admin, gh.GITHUB_NODE_ID)["output"] == {"from": "hub"}
    assert node.capability_calls == [] and len(hub.calls) == 1
    node.close()


def test_another_user_needs_a_grant_that_names_it(client: TestClient, connect: Any) -> None:
    """The plug-in reads with the operator's token: "*" never hands it out (like the hub's tool,
    which is for admins only); a grant that names github.read on that node does."""
    user_id, _ = make_user(TEST_DB_URL, "gh-user")
    user = Caller(user_id, False, "agent")
    adapter, hub, node_id, _, node = setup(client, connect)

    def grant(caps: list[str]) -> None:
        r = client.put(
            f"/api/nodes/{node_id}/grants/{user_id}", headers=AUTH, json={"capabilities": caps}
        )
        assert r.status_code == 200, r.text

    grant(["*"])
    assert offered(client, adapter, user) == []
    try:
        call(client, adapter, user, uuid.UUID(node_id))
        raise AssertionError("a user with * reached the plug-in")
    except ToolError as exc:
        assert exc.status == 403
    try:  # nor through the hub's tool
        call(client, adapter, user, gh.GITHUB_NODE_ID)
        raise AssertionError("a user with * reached GitHub")
    except ToolError as exc:
        assert exc.status == 403
    assert node.capability_calls == [] and hub.calls == []

    grant([gh.CAPABILITY])
    assert offered(client, adapter, user) == [("github-plugin", node_id)]
    assert call(client, adapter, user, uuid.UUID(node_id))["output"]["prs"] == [{"number": 7}]
    node.close()


def test_a_search_text_with_private_data_reaches_neither_way(
    client: TestClient, connect: Any
) -> None:
    """The plug-in's calls go through the tool service, the hub's own tool has the same check."""
    admin = Caller(make_user(TEST_DB_URL, "gh-admin3")[0], True, "agent")
    adapter, _, node_id, _, node = setup(client, connect)

    async def search(query: str) -> dict[str, Any]:
        asked = {"what": "search_code", "query": query}
        return await adapter.invoke(admin, uuid.UUID(node_id), gh.CAPABILITY, asked)

    with pytest.raises(ToolError) as e:  # the plug-in node's own name
        client.portal.call(search, "github-plugin timeout")
    assert e.value.code == "private_data" and node.capability_calls == []
    client.portal.call(search, "def run_tool")
    assert len(node.capability_calls) == 1
    assert client.app.state.github.input_guard is client.app.state.tools.input_guard  # type: ignore[attr-defined]
