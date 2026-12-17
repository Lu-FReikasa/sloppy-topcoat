"""Administration reads the infrastructure knowledge base (D145 step 3): kb.lookup, kb.search and
kb.history for Administration only, and the core in its standing context."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub.chat_engine.answer import KB_CORE_HEAD, kb_core_text
from topcoat_hub.kb_tools import KB_NODE_ID
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.tools import Caller, ToolError

KB = {"kb.lookup", "kb.search", "kb.history"}


def page(name: str, body: str, aliases: str = "", depends: str = "") -> str:
    head = f"name: {name} · kind: profile"
    head += f" · aliases: {aliases}" if aliases else ""
    head += f" · depends on: {depends}" if depends else ""
    return f"# {name} — host\n{head} · verified: 2026-12-17 live\n\n{body}\n"


def seed(client: TestClient) -> None:
    pages = [
        {"text": page("node-store", "The array and the shares.", aliases="nas, array")},
        {"text": page("node-cloud", "Runs the file cloud on port 8080.", depends="node-store")},
    ]
    r = client.post(
        "/api/kb/changes", json={"reason": "seed", "kind": "import", "pages": pages}, headers=AUTH
    )
    assert r.status_code == 200, r.text
    edited = page("node-cloud", "Runs the file cloud on port 8081.", depends="node-store")
    r = client.post(
        "/api/kb/changes", json={"reason": "port moved", "pages": [{"text": edited}]}, headers=AUTH
    )
    assert r.status_code == 200, r.text


def caller(application: str | None) -> Caller:
    return Caller(DEV_ADMIN_ID, True, "agent", application)


def capabilities(client: TestClient, application: str | None) -> set[str]:
    tools = client.portal.call(client.app.state.agents.tools.available, caller(application))
    return {t["capability"] for t in tools}


def invoke(client: TestClient, application: str | None, capability: str, args: dict) -> dict:
    answer = client.portal.call(
        client.app.state.agents.tools.invoke, caller(application), KB_NODE_ID, capability, args
    )
    assert answer["ok"] is True
    return answer["output"]


def test_only_administration_has_the_tools(client: TestClient) -> None:
    assert capabilities(client, "admin") >= KB
    for app in ("chat", "dev", "project", "research", None):
        assert not capabilities(client, app) & KB, app
        with pytest.raises(ToolError) as err:
            invoke(client, app, "kb.lookup", {"name": "x"})
        assert err.value.status == 403


def test_a_page_by_name_or_alias_with_what_it_depends_on(client: TestClient) -> None:
    seed(client)
    out = invoke(client, "admin", "kb.lookup", {"name": "NAS"})
    assert out["name"] == "node-store" and out["needed_by"] == ["node-cloud"]
    assert out["verified"] == "2026-12-17 live" and out["unchecked"] is False
    cloud = invoke(client, "admin", "kb.lookup", {"name": "node-cloud"})
    assert cloud["depends_on"] == ["node-store"] and cloud["version"] == 2
    assert "8081" in cloud["text"]


def test_an_unknown_name_names_the_nearest_pages(client: TestClient) -> None:
    seed(client)
    with pytest.raises(ToolError) as err:
        invoke(client, "admin", "kb.lookup", {"name": "node-clud"})
    assert err.value.status == 404 and "node-cloud" in str(err.value)


def test_search_and_history(client: TestClient) -> None:
    seed(client)
    found = invoke(client, "admin", "kb.search", {"query": "file cloud port"})
    assert found["pages"][0]["name"] == "node-cloud"
    assert invoke(client, "admin", "kb.search", {"query": "nothing-like-this"})["pages"] == []
    hist = invoke(client, "admin", "kb.history", {"name": "node-cloud"})
    assert [c["reason"] for c in hist["changes"]] == ["port moved", "seed"]
    assert "+Runs the file cloud on port 8081." in hist["changes"][0]["diff"]
    with pytest.raises(ToolError):
        invoke(client, "admin", "kb.search", {"query": "x", "more": 1})


def test_the_core_is_in_administrations_context_only(client: TestClient) -> None:
    sm = client.app.state.sessionmaker
    assert client.portal.call(kb_core_text, sm, DEV_ADMIN_ID, "admin") == ""  # no pages yet
    seed(client)
    text = client.portal.call(kb_core_text, sm, DEV_ADMIN_ID, "admin")
    assert text.startswith(KB_CORE_HEAD)
    assert "- node-cloud: host; depends on node-store; verified 2026-12-17 live" in text
    for app in ("chat", "dev", None):
        assert client.portal.call(kb_core_text, sm, DEV_ADMIN_ID, app) == ""
