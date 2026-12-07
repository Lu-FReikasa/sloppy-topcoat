"""Judge for case DF4 (an input key that only repeats the tool's name fails the call)."""

import pytest
from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, vm, wait_for  # noqa: F401
from topcoat_hub.inventory import LIST_SCHEMA


def test_a_key_that_names_the_tool_is_left_out_and_said(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    model = use(
        client, tool("vm-docker", "docker.logs", container="web", lines=5, docker="logs"), finish()
    )
    wait_for(client, start(client).json()["id"], "done")
    assert node.capability_calls, "the call never reached the node"
    assert node.capability_calls[0]["input"] == {"container": "web", "lines": 5}
    assert "docker" in str(model.calls[1][-1]["content"])  # the model is told what was left out


def test_an_unknown_key_is_refused_naming_what_the_tool_takes(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    model = use(client, tool("vm-docker", "docker.logs", container="web", colour="red"), finish())
    wait_for(client, start(client).json()["id"], "done")
    said = str(model.calls[1][-1]["content"])
    assert not node.capability_calls
    assert "invalid_input" in said and "colour" in said
    assert "container" in said and "lines" in said  # the inputs it does take


def test_inventory_list_names_what_it_takes_for_an_unknown_key(client: TestClient) -> None:
    from topcoat_hub.models import DEV_ADMIN_ID
    from topcoat_hub.tools import Caller, ToolError

    svc = client.app.state.inventory
    with pytest.raises(ToolError) as err:
        client.portal.call(svc.run_tool, Caller(DEV_ADMIN_ID, True, "agent"), {"colour": "red"})
    assert err.value.code == "invalid_input"
    assert all(k in err.value.message for k in LIST_SCHEMA["properties"])
