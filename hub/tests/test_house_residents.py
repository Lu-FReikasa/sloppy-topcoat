"""The house model stays a resident of its node (plan step 1.6, issue #25)."""

from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import pair
from topcoat_hub.house_residents import house_mutation
from topcoat_hub.node_policy import NodePolicy


def _residents(client: TestClient, node_id: str) -> list[dict[str, Any]]:
    r = client.get(f"/api/nodes/{node_id}", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["config"].get("residents", [])


def _sources(client: TestClient, node_id: str) -> list[str]:
    events = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["events"]
    return [e["data"].get("source") for e in reversed(events) if e["kind"] == "config_changed"]


def test_the_mutation_adds_repairs_and_moves_the_house_resident() -> None:
    config: dict[str, Any] = {}
    assert house_mutation("big")(config) is True
    assert config["residents"] == [{"model": "big", "priority": 50, "auto_reload": True}]
    assert house_mutation("big")(config) is False  # already right: no change, no push

    # a manual unload cleared auto_reload; priority and context length set by hand stay
    config["residents"] = [
        {"model": "big", "priority": 80, "auto_reload": False, "context_length": 8192}
    ]
    assert house_mutation("big")(config) is True
    assert config["residents"] == [
        {"model": "big", "priority": 80, "auto_reload": True, "context_length": 8192}
    ]

    # a new house model replaces the old one; other residents stay
    config["residents"].append({"model": "embed", "priority": 50, "auto_reload": True})
    assert house_mutation("small", previous="big")(config) is True
    assert [r["model"] for r in config["residents"]] == ["embed", "small"]

    # no house model any more: only the old entry goes
    assert house_mutation(None, previous="small")(config) is True
    assert [r["model"] for r in config["residents"]] == ["embed"]


def test_a_reconnect_brings_the_house_model_back(client: TestClient, connect) -> None:
    """The live case of 2026-11-24/25: the resident entry of the house model was gone, so the
    node unloaded it on idle and never loaded it again, not even after reconnecting."""
    node_id, key = pair(client, "node-a")
    client.app.state.gateway.set_policy(NodePolicy(house={"node-a": "big"}))
    # someone removed the entry on the node page (or it never existed)
    assert client.delete(f"/api/nodes/{node_id}/residents/big", headers=AUTH).status_code == 200
    assert _residents(client, node_id) == []

    node = connect(node_id, key)
    config = node.handshake()
    # the very first config the node gets already keeps the house model loaded
    assert config["body"]["config"]["residents"] == [
        {"model": "big", "priority": 50, "auto_reload": True}
    ]
    assert _residents(client, node_id) == config["body"]["config"]["residents"]
    assert (
        config["body"]["config_hash"]
        == client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["config_hash"]
    )
    assert _sources(client, node_id)[-1] == "house_reconnect"
    node.close()

    # a manual unload cleared auto_reload; the next reconnect sets it again, once
    client.put(f"/api/nodes/{node_id}/residents/big", headers=AUTH, json={"auto_reload": False})
    node = connect(node_id, key)
    assert node.handshake()["body"]["config"]["residents"][0]["auto_reload"] is True
    node.close()
    before = len(_sources(client, node_id))
    node = connect(node_id, key)
    node.handshake()
    assert len(_sources(client, node_id)) == before  # nothing to repair: no event, no new hash


def test_a_node_without_a_house_model_is_left_alone(client: TestClient, connect) -> None:
    node_id, key = pair(client, "node-a")
    node = connect(node_id, key)
    assert not node.handshake()["body"]["config"].get("residents")
    assert _sources(client, node_id) == []


def test_saving_the_house_moves_the_resident(client: TestClient, connect) -> None:
    a_id, a_key = pair(client, "node-a")
    b_id, _ = pair(client, "node-b")
    node = connect(a_id, a_key)
    node.handshake()

    r = client.put(
        "/api/scheduling/house", json={"house": {"node-a": "m1", "node-b": "m2"}}, headers=AUTH
    )
    assert r.status_code == 200, r.text
    assert [x["model"] for x in _residents(client, a_id)] == ["m1"]
    assert [x["model"] for x in _residents(client, b_id)] == ["m2"]
    # the connected node got the change pushed
    pushed = node.recv()
    assert pushed["type"] == "config"
    assert pushed["body"]["config"]["residents"][0]["model"] == "m1"

    r = client.put("/api/scheduling/house", json={"house": {"node-a": "m3"}}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert [x["model"] for x in _residents(client, a_id)] == ["m3"]
    assert _residents(client, b_id) == []
    assert _sources(client, b_id) == ["house", "house"]


def test_the_reset_lets_the_nodes_go_of_their_house_models(client: TestClient) -> None:
    node_id, _ = pair(client, "node-a")
    house = {"house": {"node-a": "m1"}}
    assert client.put("/api/scheduling/house", json=house, headers=AUTH).status_code == 200
    assert [x["model"] for x in _residents(client, node_id)] == ["m1"]
    table = client.get("/api/scheduling/applications", headers=AUTH).json()
    assert "chat" in table["house_rows"] and "check" in table["house_rows"]
    assert "api" not in table["house_rows"] and "embed" not in table["house_rows"]
    assert client.delete("/api/scheduling", headers=AUTH).status_code == 200
    assert _residents(client, node_id) == []
    assert client.get("/api/scheduling/applications", headers=AUTH).json()["house_rows"] == []


def test_the_table_names_only_the_rows_that_house_models_serve(client: TestClient) -> None:
    pair(client, "node-a")
    pair(client, "node-b")

    def rows() -> list[str]:
        return client.get("/api/scheduling/applications", headers=AUTH).json()["house_rows"]

    house = {"house": {"node-a": "m1"}}
    assert client.put("/api/scheduling/house", json=house, headers=AUTH).status_code == 200
    # the chat's row names only a node without a house model: its own models decide
    table = {"rows": {"chat": {"models": ["m2"], "nodes": ["node-b"]}}}
    r = client.put("/api/scheduling/applications", json=table, headers=AUTH)
    assert r.status_code == 200, r.text
    assert "chat" not in rows() and "research" in rows()
    # a house model on a worker alone serves the background work only
    worker = {**house, "workers": ["node-a"]}
    assert client.put("/api/scheduling/house", json=worker, headers=AUTH).status_code == 200
    assert rows() == ["background"]


def test_an_on_demand_node_holds_no_house_resident() -> None:
    config: dict[str, Any] = {
        "residents": [
            {"model": "big", "priority": 50, "auto_reload": True},
            {"model": "embed", "priority": 50, "auto_reload": True},
        ]
    }
    assert house_mutation("big", keep=False)(config) is True
    assert [r["model"] for r in config["residents"]] == ["embed"]
    assert house_mutation("big", keep=False)(config) is False  # nothing left to take away


def test_on_demand_survives_a_reconnect_and_can_be_switched_back(
    client: TestClient, connect
) -> None:
    """The live case of 2026-12-06: a house model kept loaded on a PC its owner also uses took
    11 of 16 GB of the card and made video playback stutter. On demand, a reconnect must not
    bring the resident back, and the node keeps its house role."""
    node_id, key = pair(client, "node-a")
    r = client.put("/api/scheduling/house", json={"house": {"node-a": "big"}}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert [x["model"] for x in _residents(client, node_id)] == ["big"]

    r = client.put(
        "/api/scheduling/house",
        json={"house": {"node-a": "big"}, "on_demand": ["node-a"]},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    assert _residents(client, node_id) == []
    view = next(n for n in r.json()["nodes"] if n["node"] == "node-a")
    assert view["house"] == "big" and view["on_demand"] is True

    node = connect(node_id, key)
    assert not node.handshake()["body"]["config"].get("residents")
    node.close()

    # saving the house without on_demand keeps it; naming none switches it back
    r = client.put("/api/scheduling/house", json={"house": {"node-a": "big"}}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert _residents(client, node_id) == []
    r = client.put(
        "/api/scheduling/house", json={"house": {"node-a": "big"}, "on_demand": []}, headers=AUTH
    )
    assert r.status_code == 200, r.text
    assert [x["auto_reload"] for x in _residents(client, node_id)] == [True]


def test_on_demand_needs_a_house_model(client: TestClient) -> None:
    pair(client, "node-a")
    pair(client, "node-b")
    r = client.put(
        "/api/scheduling/house",
        json={"house": {"node-a": "big"}, "on_demand": ["node-b"]},
        headers=AUTH,
    )
    assert r.status_code == 400
    assert "on_demand" in r.text
