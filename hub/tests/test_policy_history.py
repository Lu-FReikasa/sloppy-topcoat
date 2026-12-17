"""The node policy's history (policy_history): every change with who, what kind, why and a diff;
an earlier state can be put back, and that is a change of its own."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub.api import scheduling
from topcoat_hub.policy_history import diff_lines


@pytest.fixture
def nodes(monkeypatch: pytest.MonkeyPatch) -> None:
    async def known(_db):  # type: ignore[no-untyped-def]
        return {"node-a", "node-b"}

    monkeypatch.setattr(scheduling, "_known_nodes", known)


def _house(client: TestClient, body: dict, reason: str = ""):
    url = "/api/scheduling/house" + (f"?reason={reason}" if reason else "")
    return client.put(url, json=body, headers=AUTH)


def _history(client: TestClient, pauses: bool = False) -> list[dict]:
    r = client.get(f"/api/scheduling/policy-history?pauses={str(pauses).lower()}", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["changes"]


def test_the_diff_shows_only_what_changed() -> None:
    lines = diff_lines({"house": {"a": "m"}, "on_demand": ["a"]}, {"house": {"a": "m", "b": "n"}})
    assert sorted(x for x in lines if x[:1] in "+-") == ['+house.b = "n"', '-on_demand = ["a"]']
    assert diff_lines({"a": 1}, {"a": 1}) == []
    assert diff_lines(None, {"a": 1})[1:] == ["+a = 1"]


def test_each_change_is_kept_with_who_why_and_its_diff(client: TestClient, nodes) -> None:
    body = {"house": {"node-a": "m1"}, "workers": [], "on_demand": ["node-a"]}
    assert _house(client, body).status_code == 200
    # the same policy again changes nothing, so nothing is recorded
    assert _house(client, body).status_code == 200
    dropped = {"house": {"node-a": "m1"}, "workers": [], "on_demand": []}
    assert _house(client, dropped, reason="node-a keeps its model").status_code == 200
    newest, first = _history(client)
    assert first["kind"] == "house" and first["by"]
    assert "on demand: node-a" in first["reason"]
    assert newest["reason"] == "node-a=m1 — node-a keeps its model"
    assert '-on_demand = ["node-a"]' in newest["diff"]
    assert not any(line.startswith("+") for line in newest["diff"])


def test_a_pause_is_recorded_but_hidden_unless_asked(client: TestClient, nodes) -> None:
    assert _house(client, {"house": {"node-a": "m1"}, "workers": []}).status_code == 200
    assert (
        client.post("/api/scheduling/pause", json={"minutes": 5}, headers=AUTH).status_code == 200
    )
    assert [c["kind"] for c in _history(client)] == ["house"]
    assert [c["kind"] for c in _history(client, pauses=True)] == ["pause", "house"]


def test_an_earlier_state_comes_back_as_a_new_change(client: TestClient, nodes) -> None:
    with_demand = {"house": {"node-a": "m1"}, "workers": [], "on_demand": ["node-a"]}
    assert _house(client, with_demand).status_code == 200
    assert _house(client, {**with_demand, "on_demand": []}).status_code == 200
    assert (
        client.post("/api/scheduling/pause", json={"minutes": 5}, headers=AUTH).status_code == 200
    )
    target = _history(client)[-1]["id"]
    r = client.post(f"/api/scheduling/policy-history/{target}/restore", headers=AUTH)
    assert r.status_code == 200, r.text
    policy = client.app.state.gateway.policy
    assert policy.on_demand == ("node-a",)
    assert policy.paused()  # a restore leaves today's pause alone
    restored = r.json()["changes"][0]
    assert restored["kind"] == "restore" and str(target) in restored["reason"]
    assert '+on_demand = ["node-a"]' in restored["diff"]
    missing = client.post("/api/scheduling/policy-history/999999/restore", headers=AUTH)
    assert missing.status_code == 404
