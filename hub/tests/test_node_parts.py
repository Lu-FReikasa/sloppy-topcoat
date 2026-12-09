"""A node's stack parts (D132 amendment, #845): the node reports them in its inventory and the
node view carries them for the GUI's Parts box."""

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import online_node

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
