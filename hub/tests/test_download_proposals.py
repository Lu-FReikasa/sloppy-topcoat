"""D134 S2: the Verwaltung agent sees the nodes' model downloads (``models.downloads``) and stops
one on the admin's click: a proposal of kind ``node_action`` naming ``models.cancel_download``.

A real hub and a protocol-level fake node; the model is a script."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.fakenode import FakeNode
from tests.test_agent import start, task, tool, use, wait_for
from tests.test_tools import set_config, tools_node
from topcoat_hub import node_actions
from topcoat_hub.model_downloads import DownloadsService, latest, row
from topcoat_hub.models import DEV_ADMIN_ID, AgentProposal, NodeEvent
from topcoat_hub.proposals import ProposalError, content_hash
from topcoat_hub.tools import Caller, ToolError

GB = 1024**3


def cancel(**kw: Any) -> dict[str, Any]:
    return {
        "node": "vm-docker",
        "capability": "models.cancel_download",
        "input": {"model": "qwen3-14b-q4", "kind": "model"},
        "reason": "it has been at 90 KB/s for twenty minutes (E1)",
        "effect": "model text that must not reach the card",
        "who_notices": "model text",
        "way_back": "model text",
        "evidence": ["E1"],
        **kw,
    }


def finish_with(*proposals: dict[str, Any]) -> str:
    return json.dumps(
        {
            "action": "finish",
            "summary": "The download of qwen3-14b-q4 is slow.",
            "findings": [{"claim": "it runs at 90 KB/s", "tag": "live", "evidence": ["E1"]}],
            "next": "stop it",
            "proposals": list(proposals),
        }
    )


def progress(client: TestClient, node_id: str, **data: Any) -> None:
    body = {
        "model": "qwen3-14b-q4",
        "status": "running",
        "downloaded_bytes": 2 * GB,
        "total_bytes": 8 * GB,
        "bytes_per_second": 92_000,
        **data,
    }
    client.portal.call(
        client.app.state.nodes.record_event, uuid.UUID(node_id), "download_progress", body
    )


@pytest.fixture
def gpu(client: TestClient, connect) -> tuple[str, FakeNode]:
    """A connected node whose whitelist allows models.cancel_download, with a running download."""
    node_id, node = tools_node(client, connect, "vm-docker")
    set_config(client, node_id, lambda c: c["allowed_actions"].append("models.cancel_download"))
    client.app.state.settings.proposals_enabled = True
    progress(client, node_id)
    return node_id, node


def diagnose(client: TestClient, *proposals: dict[str, Any], prompt: str = "why is it slow?"):
    model = use(client, tool("models", "models.downloads"), finish_with(*proposals))
    t = wait_for(client, start(client, prompt).json()["id"], "done")
    return model, t


def click(client: TestClient, pid: str, what: str = "execute"):
    return client.post(f"/api/agent/proposals/{pid}/{what}", headers=AUTH)


def rows(sql: str, **params: Any) -> list[dict[str, Any]]:
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        out = [dict(r) for r in conn.execute(text(sql), params).mappings()]
    engine.dispose()
    return out


# --- the read tool --------------------------------------------------------------------------


def test_the_agent_reads_the_running_downloads(client: TestClient, gpu) -> None:
    model, _ = diagnose(client)
    system = model.calls[0][0]["content"]
    assert "models.downloads" in system
    shown = model.calls[1][-1]["content"].splitlines()
    out = json.loads(next(line for line in shown if line.startswith('{"downloads"')))
    assert out["count"] == 1
    d = out["downloads"][0]
    assert (d["node"], d["model"], d["kind"], d["status"]) == (
        "vm-docker",
        "qwen3-14b-q4",
        "model",
        "running",
    )
    assert d["percent"] == 25.0 and d["stalled"] is False and d["seconds_left"] > 60_000


def _event(data: dict[str, Any], age: int = 1, ident: int = 1) -> NodeEvent:
    at = datetime.now(UTC) - timedelta(seconds=age)
    return NodeEvent(id=ident, kind="download_progress", data=data, ts=at, received_at=at)


def test_the_newest_report_of_each_download_counts_and_a_silent_one_is_stalled() -> None:
    events = [  # newest first, as the query reads them
        _event({"model": "a", "status": "running", "downloaded_bytes": 5, "total_bytes": 10}, 200),
        _event({"model": "a", "status": "running", "downloaded_bytes": 1, "total_bytes": 10}, 300),
        _event({"model": "a", "kind": "stt", "status": "done"}, 10),
        _event({"model": "b", "status": "weird"}),
        _event({"status": "running"}),
    ]
    found = latest(events)
    assert set(found) == {("a", "model"), ("a", "stt")}
    now = datetime.now(UTC)
    running = row("n1", found[("a", "model")], now)
    assert running["percent"] == 50.0 and running["stalled"] is True
    assert "stalled" not in row("n1", found[("a", "stt")], now)


def test_ended_downloads_are_listed_only_when_asked(client: TestClient, gpu) -> None:
    node_id, _ = gpu
    progress(client, node_id, model="old", status="cancelled")
    svc: DownloadsService = client.app.state.downloads
    admin = Caller(DEV_ADMIN_ID, True, "agent")
    running = client.portal.call(svc.run_tool, admin, {})["output"]
    assert [d["model"] for d in running["downloads"]] == ["qwen3-14b-q4"]
    every = client.portal.call(svc.run_tool, admin, {"include_ended": True})["output"]
    assert {d["model"] for d in every["downloads"]} == {"qwen3-14b-q4", "old"}
    none = client.portal.call(svc.run_tool, admin, {"node": "elsewhere"})["output"]
    assert none["count"] == 0 and "on elsewhere" in none["note"]


def test_only_an_admin_sees_the_downloads(client: TestClient, gpu) -> None:
    svc: DownloadsService = client.app.state.downloads
    user = Caller(uuid.uuid4(), False, "agent")
    assert client.portal.call(svc.offer, user) == []
    with pytest.raises(ToolError) as err:
        client.portal.call(svc.run_tool, user, {})
    assert err.value.code == "admin_only"


# --- the proposal ---------------------------------------------------------------------------


def test_the_agent_proposes_a_cancel_and_the_card_speaks_the_hubs_words(
    client: TestClient, gpu
) -> None:
    _, node = gpu
    model, t = diagnose(client, cancel())
    assert len(t["proposals"]) == 1, t
    p = t["proposals"][0]
    assert p["kind"] == "node_action" and p["capability"] == "models.cancel_download"
    assert p["node"] == "vm-docker" and p["status"] == "pending"
    assert p["input"] == {"model": "qwen3-14b-q4", "kind": "model"}
    assert p["reason"].startswith("it has been at 90 KB/s")
    assert "model text" not in p["effect"] + p["who_notices"] + p["way_back"]
    assert "stays on the node" in p["effect"]
    assert "vm-docker: models.cancel_download(" in model.calls[0][0]["content"]
    assert node.cancelled == []


def test_a_cancel_needs_the_download_shown_by_the_read_tool(client: TestClient, gpu) -> None:
    # not shown at all: the run never read the downloads
    use(client, tool("vm-docker", "docker.ps"), finish_with(cancel()))
    t = wait_for(client, start(client, "why is it slow?").json()["id"], "done")
    assert t["proposals"] == []
    assert any("no cited models.downloads result" in n for n in t["diagnosis"]["notes"])
    # shown, but another model / another kind is named
    for args in ({"model": "qwen3-14b-q8"}, {"model": "qwen3-14b-q4", "kind": "stt"}):
        _, t = diagnose(client, cancel(input=args))
        assert t["proposals"] == [], args


def test_an_ended_download_cannot_be_proposed(client: TestClient, gpu) -> None:
    node_id, _ = gpu
    progress(client, node_id, status="done", downloaded_bytes=8 * GB)
    _, t = diagnose(client, cancel())
    assert t["proposals"] == []


def test_a_node_whose_whitelist_lacks_the_action_is_not_offered(client: TestClient, gpu) -> None:
    node_id, _ = gpu
    set_config(client, node_id, lambda c: c["allowed_actions"].remove("models.cancel_download"))
    model, t = diagnose(client, cancel())
    assert t["proposals"] == []
    assert "models.cancel_download(" not in model.calls[0][0]["content"]


def test_only_an_admin_is_offered_node_actions() -> None:
    nodes = [("id", "n1", {"allowed_actions": ["models.cancel_download"]})]
    assert node_actions.offered(False, nodes) == []
    assert [t["capability"] for t in node_actions.offered(True, nodes)] == [
        "models.cancel_download"
    ]


def test_the_hash_covers_the_kind() -> None:
    p = AgentProposal(
        user_id=uuid.uuid4(),
        task_id=None,
        node_id=uuid.uuid4(),
        kind="node_action",
        capability="models.cancel_download",
        input={"model": "m"},
        reason="r",
        effect="e",
        who_notices="w",
        way_back="b",
        evidence=[],
    )
    before = content_hash(p)
    p.kind = "capability"
    assert content_hash(p) != before


# --- the click ------------------------------------------------------------------------------


def test_one_click_cancels_the_download_once(client: TestClient, gpu) -> None:
    node_id, node = gpu
    _, t = diagnose(client, cancel())
    pid = t["proposals"][0]["id"]
    r = click(client, pid)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed"
    assert r.json()["result"]["output"]["cancelled"] is True
    assert node.cancelled == [{"model": "qwen3-14b-q4", "kind": "model"}]
    second = click(client, pid)
    assert second.status_code == 409
    assert len(node.cancelled) == 1
    # written to the node's log like the admin's own click on the node page
    logged = rows("SELECT data FROM node_events WHERE node_id = :n AND kind = 'action'", n=node_id)
    assert [e["data"]["name"] for e in logged] == ["models.cancel_download"]
    assert logged[0]["data"]["via"] == "proposal"
    # nothing went through capability.execute
    assert node.execute_calls == []


def test_a_download_that_ended_before_the_click_is_not_sent(client: TestClient, gpu) -> None:
    node_id, node = gpu
    _, t = diagnose(client, cancel())
    progress(client, node_id, status="done", downloaded_bytes=8 * GB)
    r = click(client, t["proposals"][0]["id"])
    assert r.json()["status"] == "failed"
    assert r.json()["result"]["error"]["code"] == "not_running"
    assert node.cancelled == []


def test_the_click_is_refused_when_the_node_no_longer_allows_it(client: TestClient, gpu) -> None:
    node_id, node = gpu
    _, t = diagnose(client, cancel())
    set_config(client, node_id, lambda c: c["allowed_actions"].remove("models.cancel_download"))
    r = click(client, t["proposals"][0]["id"])
    assert r.json()["status"] == "failed"
    assert r.json()["result"]["error"]["code"] == "not_allowed"
    assert node.cancelled == []


def test_a_signed_in_person_who_is_not_admin_cannot_confirm(client: TestClient, gpu) -> None:
    _, node = gpu
    _, t = diagnose(client, cancel())
    pid = uuid.UUID(t["proposals"][0]["id"])
    svc = client.app.state.proposals
    with pytest.raises(ProposalError) as err:
        client.portal.call(svc.execute, Caller(DEV_ADMIN_ID, False, "gui"), pid)
    assert err.value.code == "admin_only"
    assert node.cancelled == []
    assert task(client, t["id"])["proposals"][0]["status"] == "pending"


def test_a_check_of_a_chat_may_propose_the_cancel(client: TestClient, gpu) -> None:
    """The report card under a chat answer carries it (the chat proposes no restart, #223)."""
    loop = client.app.state.agents.loop
    actions = client.portal.call(loop.chat_actions, Caller(DEV_ADMIN_ID, True, "agent"))
    # and the one-field change of a chord sheet (e8179ad0, D142 addendum)
    assert [(a["node"], a["capability"]) for a in actions] == [
        ("vm-docker", "models.cancel_download"),
        ("sheets", "sheets.edit"),
        ("sheets", "sheets.scope"),  # the scope for such changes (D150)
    ]
