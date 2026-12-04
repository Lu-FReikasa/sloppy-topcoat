"""An input key that only repeats the tool's name (#409, live round 5: inventory.list with
``{"inventory": "inventory"}`` failed as invalid_input and cost two steps) is left out before the
call, and the observation says so. Keys the tool knows are never touched; an unknown key that is
no name of the tool still fails, with an error that names what the tool takes."""

import pytest
from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, vm, wait_for  # noqa: F401
from topcoat_hub.agent_loop import drop_stray_keys
from topcoat_hub.inventory import LIST_SCHEMA

DOCKER_LOGS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"container": {"type": "string"}, "lines": {"type": "integer"}},
}


def test_a_key_naming_the_tool_is_dropped() -> None:
    given = {"inventory": "inventory", "query": "plex"}
    kept, dropped = drop_stray_keys("inventory", "inventory.list", given, LIST_SCHEMA)
    assert kept == {"query": "plex"} and dropped == ["inventory"]
    kept, dropped = drop_stray_keys(
        "node-amd",
        "docker.logs",
        {"container": "web", "docker": "logs", "node": "node-amd", "Node-AMD": 1},
        DOCKER_LOGS,
    )
    assert kept == {"container": "web"} and sorted(dropped) == ["Node-AMD", "docker", "node"]


def test_known_keys_and_other_strays_are_left_alone() -> None:
    # inventory.list knows "node": it is an input there, even when it names the tool
    given = {"node": "inventory", "query": "plex"}
    assert drop_stray_keys("inventory", "inventory.list", given, LIST_SCHEMA) == (given, [])
    other = {"container": "web", "node": "node-nvidia", "verbose": True}
    assert drop_stray_keys("node-amd", "docker.logs", other, DOCKER_LOGS) == (other, [])
    assert drop_stray_keys("node-amd", "docker.logs", {"docker": 1}, None) == ({"docker": 1}, [])


def test_a_run_leaves_the_stray_key_out_and_says_so(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=5, docker="logs"),
        finish(),
    )
    wait_for(client, start(client).json()["id"], "done")
    assert node.capability_calls[0]["input"] == {"container": "web", "lines": 5}
    assert "left out the input 'docker'" in str(model.calls[1][-1]["content"])


def test_an_unknown_key_is_refused_naming_what_the_tool_takes(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    model = use(client, tool("vm-docker", "docker.logs", container="web", colour="red"), finish())
    wait_for(client, start(client).json()["id"], "done")
    said = str(model.calls[1][-1]["content"])
    assert not node.capability_calls
    assert "invalid_input" in said and "It takes only: " in said and "container" in said


def test_inventory_list_names_what_it_takes_for_an_unknown_key(client: TestClient) -> None:
    from topcoat_hub.models import DEV_ADMIN_ID
    from topcoat_hub.tools import Caller, ToolError

    svc = client.app.state.inventory
    with pytest.raises(ToolError) as err:
        client.portal.call(svc.run_tool, Caller(DEV_ADMIN_ID, True, "agent"), {"colour": "red"})
    assert err.value.code == "invalid_input"
    assert "unknown input: colour; remove it." in err.value.message
    assert all(k in err.value.message for k in LIST_SCHEMA["properties"])
