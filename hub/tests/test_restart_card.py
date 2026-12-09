"""A restart card shows its target as it is now (D132 section 6): image, state, start time and
the compose project with its other containers, read from the node when the card is made. The facts
are for the decision only: the action and its checks stay as they were; the hash covers them."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.fakenode import FakeNode, eventually, pair, tools_inventory
from tests.test_stacks import ask, click
from tests.test_tools import set_config
from topcoat_hub import inventory

INSPECT = {
    "id": "aaaaaaaaaaaa",
    "name": "web",
    "image": "nginx:1.27",
    "state": {"status": "running", "running": True, "started_at": "2026-12-01T08:00:00Z"},
    "restart_count": 2,
    "networks": ["site_default"],
    "compose_project": "site",
    "compose_service": "web",
}
PS = {
    "containers": [
        {"name": "web", "state": "running", "compose_project": "site"},
        {"name": "site-db-1", "state": "running", "compose_project": "site"},
        {"name": "worker", "state": "exited", "compose_project": "site"},
        {"name": "plex", "state": "running"},
    ]
}


@pytest.fixture(autouse=True)
def no_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory, "REFRESH_COOLDOWN_SECONDS", 0.0)


@pytest.fixture
def vm(client: TestClient, connect: Any) -> tuple[str, FakeNode]:
    node_id, key = pair(client, "vm-docker", role="tools")
    node = connect(node_id, key)
    inv = tools_inventory(stacks=True)
    text = {"type": "string"}
    for c in inv["capabilities"]:
        if c["name"] == "docker.ps":
            c["input_schema"]["properties"]["detail"] = {"type": "boolean"}
    inv["capabilities"].append(
        {
            "name": "docker.inspect",
            "description": "docker.inspect (test)",
            "read_only": True,
            "input_schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["container"],
                "properties": {"container": text},
            },
        }
    )
    node.inventory = inv
    node.capability_answers["docker.inspect"] = INSPECT
    node.capability_answers["docker.ps"] = PS
    node.capability_answers["docker.restart"] = {"container": "web", "restarted": True}
    node.capability_answers["compose.restart"] = {"project": "site", "restarted": True}
    node.handshake()
    node.serve()

    def stored() -> None:
        offered = client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["offered"]
        assert any(c["name"] == "docker.inspect" for c in offered)

    eventually(stored)
    set_config(
        client,
        node_id,
        lambda c: (
            c["allowed_actions"].append("capability.execute"),
            c["capabilities"].extend(["docker.restart", "compose.restart"]),
        ),
    )
    client.app.state.settings.proposals_enabled = True
    return node_id, node


def test_a_container_restart_card_shows_the_container_as_it_is_now(
    client: TestClient, vm: tuple[str, FakeNode]
) -> None:
    node_id, node = vm
    p = ask(client, node_id, "docker.restart", {"container": "web"}).json()
    t = p["target"]
    assert t["container"] == "web" and t["image"] == "nginx:1.27" and t["state"] == "running"
    assert t["started_at"] == "2026-12-01T08:00:00Z" and t["restart_count"] == 2
    assert t["compose_project"] == "site" and t["networks"] == ["site_default"]
    # the stack's other containers, not the target itself and nothing of another stack
    assert t["peers"] == [
        {"name": "site-db-1", "state": "running"},
        {"name": "worker", "state": "exited"},
    ]
    assert t["at"] and "unavailable" not in t
    # the card's reads are reads: nothing ran, and the action is the one asked for
    assert node.execute_calls == [] and p["input"] == {"container": "web"}
    listed = client.get(f"/api/agent/proposals/{p['id']}", headers=AUTH).json()
    assert listed["target"] == t
    done = click(client, p["id"])
    assert done.status_code == 200, done.text
    assert node.execute_calls[0]["input"] == {"container": "web"}


def test_a_stack_restart_card_lists_the_stack(client: TestClient, vm: tuple[str, FakeNode]) -> None:
    node_id, _ = vm
    t = ask(client, node_id, "compose.restart", {"project": "site"}).json()["target"]
    assert t["compose_project"] == "site"
    assert [x["name"] for x in t["peers"]] == ["site-db-1", "web", "worker"]
    assert "image" not in t


def test_a_card_whose_target_cannot_be_read_says_so_and_stays(
    client: TestClient, vm: tuple[str, FakeNode]
) -> None:
    node_id, node = vm
    node.capability_answers["docker.inspect"] = {
        "error": {"code": "invalid_args", "message": "no such container"}
    }
    r = ask(client, node_id, "docker.restart", {"container": "web"})
    assert r.status_code == 200, r.text
    t = r.json()["target"]
    assert "no such container" in t["unavailable"] and "image" not in t


def test_a_target_changed_in_the_database_does_not_run(
    client: TestClient, vm: tuple[str, FakeNode]
) -> None:
    node_id, node = vm
    p = ask(client, node_id, "docker.restart", {"container": "web"}).json()
    engine = create_engine(TEST_DB_URL)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE agent_proposals SET target = jsonb_set(target, '{image}', '\"x:1\"')")
        )
    engine.dispose()
    r = click(client, p["id"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "content_changed"
    assert node.execute_calls == []


def test_a_long_node_error_is_cut(client: TestClient, vm: tuple[str, FakeNode]) -> None:
    node_id, node = vm
    node.capability_answers["docker.inspect"] = {
        "error": {"code": "invalid_args", "message": "x" * 5000}
    }
    t = ask(client, node_id, "docker.restart", {"container": "web"}).json()["target"]
    assert len(t["unavailable"]) <= 300
