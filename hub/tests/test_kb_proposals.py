"""Administration proposes a change of the knowledge base; only the person's click writes it
(D145 step 3, B3; D15, D83): the card shows the diff, every check runs again at the click, and a
page changed in between is not overwritten."""

import asyncio
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_kb_tools import page, seed
from topcoat_hub import kb_proposals as kp
from topcoat_hub.kb_store import Edit, KbStore
from topcoat_hub.models import DEV_ADMIN_ID, AgentProposal, User
from topcoat_hub.tools import Caller


def caller(application: str | None) -> Caller:
    return Caller(DEV_ADMIN_ID, True, "agent", application)


def call(client: TestClient, fn: Any, *args: Any, **kw: Any) -> Any:
    return client.portal.call(lambda: fn(*args, **kw))


async def _add(client: TestClient, row: Any) -> None:
    async with client.app.state.sessionmaker() as db:
        db.add(row)
        await db.commit()


async def _speaks(client: TestClient, language: str | None) -> None:
    async with client.app.state.sessionmaker() as db:
        user = await db.get(User, DEV_ADMIN_ID)
        assert user is not None
        user.language = language
        await db.commit()


def propose(client: TestClient, text: str, reason: str = "seen live: port 8082") -> tuple:
    """What the hub makes of Administration's proposal: (proposal or None, why)."""
    proposals = client.app.state.proposals
    admin = caller("admin")
    proposable = call(client, client.app.state.tools.proposable_tools, admin)
    item = {
        "node": "kb",
        "capability": kp.CAPABILITY,
        "input": {"name": "node-cloud", "text": text},
    }
    item["reason"] = reason
    call(client, proposals._kb_prepare, admin, [item], proposable)
    return proposals._check(admin, None, item, proposable, {}, {}, "de")


def kb_page(client: TestClient, name: str) -> dict:
    r = client.get(f"/api/kb/pages/{name}", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


CLOUD = page("node-cloud", "Runs the file cloud on port 8082.", depends="node-store")


def test_only_administration_may_propose_a_change(client: TestClient) -> None:
    tools = client.app.state.tools
    offered = {t["capability"] for t in call(client, tools.proposable_tools, caller("admin"))}
    assert kp.CAPABILITY in offered
    for app in ("chat", "dev", "project", "research", None):
        offered = {t["capability"] for t in call(client, tools.proposable_tools, caller(app))}
        assert kp.CAPABILITY not in offered, app


def test_a_proposal_writes_nothing_and_shows_the_diff(client: TestClient) -> None:
    seed(client)
    before = kb_page(client, "node-cloud")
    p, why = propose(client, CLOUD)
    assert why == "" and p is not None
    assert p.kind == kp.KB_CHANGE and p.node_id is None
    assert p.input["base_version"] == before["version"] and p.input["name"] == "node-cloud"
    assert "-Runs the file cloud on port 8081." in p.preview
    assert "+Runs the file cloud on port 8082." in p.preview
    assert "neu geschrieben" in p.effect  # the card's texts are the hub's, in the person's language
    assert kb_page(client, "node-cloud")["version"] == before["version"]


def test_a_secret_or_a_broken_header_is_refused_before_any_card(client: TestClient) -> None:
    seed(client)
    p, why = propose(client, CLOUD.replace("port 8082.", "port 8082. Passwort: hunter2-Xy9!q"))
    assert p is None and why.startswith(kp.CAPABILITY)
    p, why = propose(client, "just a sentence, no header")
    assert p is None and why.startswith(kp.CAPABILITY)
    p, why = propose(client, CLOUD, reason="")
    assert p is None and "missing reason" in why


def test_a_key_the_model_wrote_is_never_taken_for_the_hubs_check(client: TestClient) -> None:
    seed(client)
    proposals = client.app.state.proposals
    admin = caller("admin")
    proposable = call(client, client.app.state.tools.proposable_tools, admin)
    forged = {"name": "node-cloud", "version": 99, "preview": "", "why": ""}
    item = {
        "node": "kb",
        "capability": kp.CAPABILITY,
        "input": {"name": "node-cloud", "text": CLOUD},
        "reason": "r",
        "_kb": forged,
    }
    p, why = proposals._check(admin, None, item, proposable, {}, {}, "en")
    assert p is None and "not checked" in why


@pytest.mark.parametrize(
    ("language", "confirmed"),
    [(None, "confirmed by"), ("en", "confirmed by"), ("de", "bestätigt von")],
)
def test_the_click_writes_the_change_with_administration_as_author(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, language: str | None, confirmed: str
) -> None:
    client.portal.call(_speaks, client, language)
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    seed(client)
    p, _ = propose(client, CLOUD)
    client.portal.call(_add, client, p)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed", r.json()
    after = kb_page(client, "node-cloud")
    assert "port 8082" in after["text"] and after["version"] == p.input["base_version"] + 1
    newest = client.get("/api/kb/history", headers=AUTH).json()["changes"][0]
    assert newest["author"].startswith(f"agent:admin, {confirmed} ")
    assert newest["reason"] == "seen live: port 8082"


def test_a_page_changed_since_the_proposal_is_not_overwritten(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    seed(client)
    p, _ = propose(client, CLOUD)
    client.portal.call(_add, client, p)
    moved = page("node-cloud", "Runs the file cloud on port 9000.", depends="node-store")
    r = client.post(
        "/api/kb/changes",
        json={"reason": "moved by hand", "pages": [{"text": moved}]},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert "port 9000" in kb_page(client, "node-cloud")["text"]


def test_a_new_page_is_proposed_from_version_0(client: TestClient) -> None:
    seed(client)
    proposals = client.app.state.proposals
    admin = caller("admin")
    proposable = call(client, client.app.state.tools.proposable_tools, admin)
    text = page("node-print", "The printer queue.")
    item = {
        "node": "kb",
        "capability": kp.CAPABILITY,
        "input": {"name": "node-print", "text": text},
        "reason": "found a print server",
    }
    call(client, proposals._kb_prepare, admin, [item], proposable)
    p, why = proposals._check(admin, None, item, proposable, {}, {}, "en")
    assert why == "" and p is not None and p.input["base_version"] == 0
    assert "is created" in p.effect
    assert isinstance(p, AgentProposal) and p.id != uuid.UUID(int=0)


def test_the_card_shows_every_line_of_a_long_page(client: TestClient) -> None:
    seed(client)
    text = CLOUD + "\n" + "\n".join(f"- port {8000 + i}" for i in range(200)) + "\n"
    p, why = propose(client, text)
    assert why == "" and p is not None and "+- port 8199" in p.preview


@pytest.mark.parametrize("exists", [True, False])
def test_a_save_by_hand_at_the_moment_of_the_click_is_not_overwritten(
    client: TestClient, exists: bool
) -> None:
    """Also for a new page, which has no row to lock yet: the click is stale, not "unknown"."""
    if exists:
        seed(client)
    text = CLOUD if exists else page("node-cloud", "Runs the file cloud on port 8082.")
    p, why = propose(client, text)
    assert why == "" and p is not None
    by_hand = text.replace("8082", "9000")
    sm = client.app.state.sessionmaker

    async def both() -> dict:
        async with sm() as db:  # the save by hand is written, not committed yet
            await KbStore(db, DEV_ADMIN_ID).apply(
                [Edit(name="node-cloud", text=by_hand)], reason="by hand", author="p"
            )
            click = asyncio.create_task(
                kp.apply(sm, DEV_ADMIN_ID, dict(p.input), reason="r", author="a")
            )
            await asyncio.sleep(0.3)
            await db.commit()
        return await click

    out = client.portal.call(both)
    assert out["ok"] is False and out["error"]["code"] == "stale"
    assert "9000" in str(kb_page(client, "node-cloud"))
