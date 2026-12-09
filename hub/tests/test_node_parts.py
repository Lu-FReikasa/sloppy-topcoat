"""A node's stack parts (D132 amendment, #845): the node reports them in its inventory and the
node view carries them for the GUI's Parts box."""

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import online_node
from topcoat_hub import stack_parts

PARTS = [
    {"name": "docker-read-proxy", "kind": "docker-read-proxy", "state": "ok", "version": "0.2.40"},
    {
        "name": "model-runner",
        "kind": "model-runner",
        "state": "denied",
        "detail": "permission denied on the socket",
    },
]


def test_the_node_view_carries_the_parts_as_reported(client: TestClient, connect) -> None:
    node = online_node(client, connect, "unraid-host", extra_inventory={"parts": PARTS})
    r = client.get(f"/api/nodes/{node.node_id}", headers=AUTH).json()
    assert r["parts"] == PARTS


def test_a_node_without_parts_shows_an_empty_list(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-amd")
    r = client.get(f"/api/nodes/{node.node_id}", headers=AUTH).json()
    assert r["parts"] == []


def test_a_node_with_parts_names_each_container_it_may_restart() -> None:
    assert stack_parts.config_refused({"tools": {"restart_containers": ["plex*"]}}) is None
    named = {"parts": True, "tools": {"restart_containers": ["plex", "sonarr"]}}
    assert stack_parts.config_refused(named) is None
    for bad in ("plex*", "*", "son?rr", "[ab]x"):
        cfg = {"parts": True, "tools": {"restart_containers": [bad]}}
        assert "name each container" in (stack_parts.config_refused(cfg) or "")
    for bad in (" web", "sonärr"):
        cfg = {"parts": True, "tools": {"restart_containers": [bad]}}
        assert "not a container name" in (stack_parts.config_refused(cfg) or "")
    own = {"parts": True, "tools": {"restart_containers": ["Topcoat-node"]}}
    assert "never restarted" in (stack_parts.config_refused(own) or "")


def test_the_config_route_refuses_a_restart_pattern_on_a_node_with_parts(
    client: TestClient, connect
) -> None:
    node = online_node(client, connect, "unraid-host", extra_inventory={"parts": PARTS})
    cfg = client.get(f"/api/nodes/{node.node_id}", headers=AUTH).json()["config"]
    cfg["parts"] = True
    cfg.setdefault("tools", {})["restart_containers"] = ["plex*"]
    r = client.put(f"/api/nodes/{node.node_id}/config", headers=AUTH, json=cfg)
    assert r.status_code == 400, r.text
    assert "name each container" in r.text
    cfg["tools"]["restart_containers"] = ["plex"]
    r = client.put(f"/api/nodes/{node.node_id}/config", headers=AUTH, json=cfg)
    assert r.status_code == 200, r.text
