"""sheets.edit (issue 2.56): the assistant proposes a change to a sheet; only the click saves it."""

import asyncio
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import sheet_proposals as sp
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
    assert p is None and "is not in the sheet" in why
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


@pytest.mark.parametrize("edits", [["transpose up"], {"kind": "capo"}, 3, None])
def test_edits_of_the_wrong_shape_are_refused_with_the_reason(
    client: TestClient, edits: Any
) -> None:
    """The model's input reaches the preparation before the schema check of the card: it once broke
    there, and with it every other proposal of the same answer."""
    sheet = client.portal.call(_sheet, client)
    p, why = propose(client, sheet, edits)
    assert p is None and why.startswith(sp.CAPABILITY)


def test_the_diff_is_the_text_the_click_saves(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The store rewrites a sheet by its rules ({capo} names shapes: the chords move to their
    sound), so the card's diff shows the text as it will be stored."""
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sheet = client.portal.call(_sheet, client)
    p, why = propose(
        client, sheet, [{"kind": "replace", "old": "[Am]Hallo", "new": "{capo: 2}\n[Am]Hallo"}]
    )
    assert why == "" and p is not None
    added = [ln[1:] for ln in p.preview.splitlines()[2:] if ln.startswith("+")]
    client.portal.call(_add, client, p)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.json()["status"] == "executed", r.json()
    after = client.portal.call(_text, client, sheet).splitlines()
    assert added and all(line in after for line in added)
    assert "[Bm]Hallo [A]Welt" in added


def test_an_edit_the_store_would_refuse_makes_no_card(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    p, why = propose(
        client, sheet, [{"kind": "replace", "old": "[Am]Hallo [G]Welt", "new": "Hallo Welt"}]
    )
    assert p is None and "no chords" in why


def test_the_card_shows_every_line_of_a_long_change(client: TestClient) -> None:
    long = "{title: Lang}\n" + "".join(f"[Am]Zeile {i} [G]Ende\n" for i in range(150))
    sheet = client.portal.call(_sheet, client, long)
    p, why = propose(client, sheet, [{"kind": "transpose", "semitones": 2}])
    assert why == "" and p is not None
    assert "+[Bm]Zeile 149 [A]Ende" in p.preview


def test_an_underscore_in_the_name_is_the_same_action(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    chat = caller("chat")
    proposable = call(client, client.app.state.tools.proposable_tools, chat)
    item = {
        "node": "sheets",
        "capability": "sheets_edit",
        "input": {"id": str(sheet), "edits": REPLACE},
        "reason": "r",
    }
    call(client, client.app.state.proposals._sheet_prepare, chat, [item], proposable)
    p, why = client.app.state.proposals._check(chat, None, item, proposable, {}, {}, "en")
    assert why == "" and p is not None and p.capability == sp.CAPABILITY


def test_a_save_by_hand_at_the_moment_of_the_click_is_not_overwritten(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, REPLACE)
    sm = client.app.state.sessionmaker

    async def both() -> dict:
        async with sm() as db:  # the save by hand holds the row, not committed yet
            await SheetStore(db, DEV_ADMIN_ID).update(sheet, text=SONG.replace("Welt", "Leute"))
            click = asyncio.create_task(sp.apply(sm, DEV_ADMIN_ID, dict(p.input)))
            await asyncio.sleep(0.3)
            await db.commit()
        return await click

    out = client.portal.call(both)
    assert out["ok"] is False and out["error"]["code"] == "stale"
    assert "Leute" in client.portal.call(_text, client, sheet)
