"""sheets.edit (issue 2.56): the assistant proposes a change to a sheet; only the click saves it."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import sheet_proposals as sp
from topcoat_hub.auth import CurrentUser
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.sheets.store import SheetStore
from topcoat_hub.tools import Caller

SONG = "{title: Probe}\n[Am]Hallo [G]Welt\n"


def caller(application: str | None) -> Caller:
    return Caller(DEV_ADMIN_ID, True, "agent", application)


def call(client: TestClient, fn: Any, *args: Any, **kw: Any) -> Any:
    return client.portal.call(lambda: fn(*args, **kw))


async def _sheet(client: TestClient, text: str = SONG) -> uuid.UUID:
    async with client.app.state.sessionmaker() as db:
        row = await SheetStore(db, DEV_ADMIN_ID).create(text)
        await db.commit()
        return row.id


async def _text(client: TestClient, sheet_id: uuid.UUID) -> str:
    async with client.app.state.sessionmaker() as db:
        return (await SheetStore(db, DEV_ADMIN_ID).get(sheet_id)).chordpro


async def _add(client: TestClient, row: Any) -> None:
    async with client.app.state.sessionmaker() as db:
        db.add(row)
        await db.commit()


def propose(
    client: TestClient, sheet_id: Any, edits: list, reason: str = "Lu: Em statt Am"
) -> tuple:
    proposals = client.app.state.proposals
    chat = caller("chat")
    proposable = call(client, client.app.state.tools.proposable_tools, chat)
    item = {
        "node": "sheets",
        "capability": sp.CAPABILITY,
        "input": {"id": str(sheet_id), "edits": edits},
        "reason": reason,
    }
    call(client, proposals._sheet_prepare, chat, [item], proposable)
    return proposals._check(chat, None, item, proposable, {}, {}, "de")


REPLACE = [{"kind": "replace", "old": "[Am]Hallo", "new": "[Em]Hallo"}]


def test_sheets_edit_is_offered_in_the_chat_and_in_sheets_only(client: TestClient) -> None:
    tools = client.app.state.tools
    for app, want in (("chat", True), ("sheets", True), ("admin", False), ("dev", False)):
        offered = {t["capability"] for t in call(client, tools.proposable_tools, caller(app))}
        assert (sp.CAPABILITY in offered) is want, app


def test_a_proposal_saves_nothing_and_shows_the_diff(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    before = client.portal.call(_text, client, sheet)
    p, why = propose(client, sheet, REPLACE)
    assert why == "" and p is not None and p.node_id is None
    assert p.kind == sp.SHEET_EDIT and p.input["base"] == sp.digest(before)
    assert "-[Am]Hallo [G]Welt" in p.preview and "+[Em]Hallo [G]Welt" in p.preview
    assert "Probe" in p.effect  # the card's texts are the hub's, in the person's language
    assert client.portal.call(_text, client, sheet) == before


def test_an_edit_that_does_not_fit_or_a_missing_reason_makes_no_card(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    p, why = propose(client, sheet, [{"kind": "replace", "old": "Moll", "new": "Dur"}])
    assert p is None and "kommt im Sheet nicht vor" in why
    p, why = propose(client, uuid.uuid4(), REPLACE)
    assert p is None and why.startswith(sp.CAPABILITY)
    p, why = propose(client, sheet, REPLACE, reason="")
    assert p is None and "missing reason" in why


def test_a_key_the_model_wrote_is_never_taken_for_the_hubs_check(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    chat = caller("chat")
    proposable = call(client, client.app.state.tools.proposable_tools, chat)
    item = {
        "node": "sheets",
        "capability": sp.CAPABILITY,
        "input": {"id": str(sheet), "edits": REPLACE},
        "reason": "r",
        "_sheet": {"sheet_id": str(sheet), "base": "x", "preview": "", "why": ""},
    }
    p, why = client.app.state.proposals._check(chat, None, item, proposable, {}, {}, "en")
    assert p is None and "not checked" in why


def test_the_click_saves_the_change(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, [*REPLACE, {"kind": "capo", "capo": 2}])
    client.portal.call(_add, client, p)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed", r.json()
    after = client.portal.call(_text, client, sheet)
    assert "[Em]Hallo" in after and "{x_capo: 2}" in after


def test_a_sheet_changed_since_the_proposal_is_not_overwritten(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, REPLACE)
    client.portal.call(_add, client, p)

    async def by_hand() -> None:
        async with client.app.state.sessionmaker() as db:
            await SheetStore(db, DEV_ADMIN_ID).update(sheet, text=SONG.replace("Welt", "Leute"))
            await db.commit()

    client.portal.call(by_hand)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    after = client.portal.call(_text, client, sheet)
    assert "Leute" in after and "[Am]Hallo" in after


def test_a_check_of_the_main_chat_may_propose_a_sheet_edit() -> None:
    """Live 2026-12-20: the main chat's checks name no application; without the proposal kind the
    model answered it had no rights to change a sheet."""
    from topcoat_hub import sheet_proposals

    assert sheet_proposals.offered(None) and sheet_proposals.offered("chat")
    assert sheet_proposals.offered("admin") == []


def test_a_sheet_card_waits_until_the_person_decides(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live until 2026-12-22 every sheet card expired after 30 minutes, unseen."""
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    monkeypatch.setattr(client.app.state.settings, "proposal_ttl_seconds", 0)
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, REPLACE)
    client.portal.call(_add, client, p)
    shown = call(client, client.app.state.proposals.get, DEV_ADMIN_ID, p.id)
    assert shown["status"] == "pending" and shown["expires_at"] is None
    assert client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH).json()["status"] == (
        "executed"
    )


def test_a_newer_card_for_the_same_sheet_replaces_the_older_one(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    proposals = client.app.state.proposals
    sheet, other = (client.portal.call(_sheet, client) for _ in range(2))
    old, _ = propose(client, sheet, REPLACE)
    elsewhere, _ = propose(client, other, REPLACE)
    new, _ = propose(client, sheet, [{"kind": "capo", "capo": 2}])
    for p in (old, elsewhere):
        client.portal.call(_add, client, p)

    async def store() -> None:
        async with client.app.state.sessionmaker() as db:
            new.task_id = uuid.uuid4()  # another run
            await proposals._replace_older(db, new)
            await db.commit()

    client.portal.call(store)
    states = [call(client, proposals.get, DEV_ADMIN_ID, p.id)["status"] for p in (old, elsewhere)]
    assert states == ["expired", "pending"]


def test_a_look_before_an_order_proposes_nothing() -> None:
    """Live 2026-12-20: the reading run before an order had prepared the right change, and its card
    was lost; the order's own run proposed it a second time."""
    from topcoat_hub import tool_groups

    scope = {"groups": ["sheets"], "read_only": True}
    assert (tool_groups.clean_scope(scope) or {})["read_only"] is True
    assert "read_only" not in (tool_groups.clean_scope({"groups": ["sheets"]}) or {})


def test_an_order_to_sheets_without_its_change_is_sent_back_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live 2026-12-22: the run read the sheet, finished with "removed" and prepared nothing."""
    import json

    from tests.test_agent import tool, use, wait_for

    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sheet = client.portal.call(_sheet, client)
    said = {"action": "finish", "summary": "The text is removed.", "findings": []}
    change = {
        "node": "sheets",
        "capability": sp.CAPABILITY,
        "input": {"id": str(sheet), "edits": REPLACE},
        "reason": "the person asked for Em",
    }
    model = use(
        client,
        tool("sheets", "sheets.read", id=str(sheet)),
        json.dumps(said),
        json.dumps({**said, "proposals": [change]}),
    )
    prompt = "[request from assistant in the project Secretary] Replace Am by Em"
    admin = CurrentUser(id=str(DEV_ADMIN_ID), name="admin", role="admin")

    async def go() -> str:
        agents = client.app.state.agents
        return str((await agents.start(admin, prompt, None, application="sheets")).id)

    task = wait_for(client, client.portal.call(go), "done")
    assert "Nothing is prepared yet" in str(model.calls[2][-1]["content"])
    assert [p["kind"] for p in task["proposals"]] == [sp.SHEET_EDIT]
