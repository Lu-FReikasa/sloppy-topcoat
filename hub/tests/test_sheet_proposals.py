"""sheets.edit (issue 2.56): the assistant proposes a change to a sheet; only the click saves it."""

import asyncio
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import sheet_proposals as sp
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.auth import CurrentUser
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.prompt_filter import HIDDEN
from topcoat_hub.sheets.store import SheetError, SheetStore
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


def test_a_change_with_the_placeholder_of_a_hidden_value_makes_no_card(
    client: TestClient,
) -> None:
    sheet = client.portal.call(_sheet, client)
    p, why = propose(client, sheet, [{"kind": "replace", "old": "[Am]Hallo", "new": HIDDEN}])
    assert p is None and HIDDEN in why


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


async def _task(client: TestClient) -> uuid.UUID:
    async with client.app.state.sessionmaker() as db:
        return (await AgentStore(db, DEV_ADMIN_ID).create_task("change it", None, "gui")).id


def finish(sheet_id: uuid.UUID, edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "node": "sheets",
            "capability": sp.CAPABILITY,
            "input": {"id": str(sheet_id), "edits": edits},
            "reason": "asked for",
        }
    ]


def test_a_newer_card_for_the_same_sheet_replaces_the_older_one(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    proposals = client.app.state.proposals
    sheet, other = (client.portal.call(_sheet, client) for _ in range(2))
    old, elsewhere, new = (client.portal.call(_task, client) for _ in range(3))
    store = proposals.create_from_finish
    assert call(client, store, caller("chat"), old, finish(sheet, REPLACE), {}) == []
    assert call(client, store, caller("chat"), elsewhere, finish(other, REPLACE), {}) == []
    told: list[tuple[str, str]] = []
    monkeypatch.setattr(proposals, "publish", lambda _, d: told.append((d["task_id"], d["status"])))
    assert (
        call(client, store, caller("sheets"), new, finish(sheet, [{"kind": "capo", "capo": 2}]), {})
        == []
    )
    states = [
        [p["status"] for p in call(client, proposals.for_task, DEV_ADMIN_ID, t)]
        for t in (old, elsewhere, new)
    ]
    assert states == [["expired"], ["pending"], ["pending"]]
    # the older card stands open in the chat: its page is told, not only the new card's
    assert told == [(str(old), "expired"), (str(new), "pending")]


def test_two_runs_that_finish_together_leave_one_card_for_the_sheet(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    proposals = client.app.state.proposals
    sheet = client.portal.call(_sheet, client)
    tasks = [client.portal.call(_task, client) for _ in range(2)]
    replace = proposals._replace_older

    async def slow(*args: Any) -> Any:
        found = await replace(*args)
        await asyncio.sleep(0.3)  # not committed yet: the other run cannot see this card
        return found

    monkeypatch.setattr(proposals, "_replace_older", slow)

    async def both() -> None:
        await asyncio.gather(
            *(
                proposals.create_from_finish(caller("chat"), t, finish(sheet, REPLACE), {})
                for t in tasks
            )
        )

    client.portal.call(both)
    states = [p["status"] for t in tasks for p in call(client, proposals.for_task, DEV_ADMIN_ID, t)]
    assert sorted(states) == ["expired", "pending"]


def test_a_card_that_stays_open_cannot_become_an_action_on_a_machine(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a card of a sheet or page has no deadline; its kind is part of what the hash covers."""
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, REPLACE)
    p.kind = "capability"  # the row changed after it was made
    client.portal.call(_add, client, p)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 409 and "content_changed" in r.text
    assert "[Am]Hallo" in client.portal.call(_text, client, sheet)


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


def test_an_order_to_sheets_says_from_the_start_how_the_change_is_handed_in() -> None:
    """The prompt told the run to answer with a message, which the hub then refused."""
    from types import SimpleNamespace
    from typing import Any

    from topcoat_hub.message_service import request_prompt

    node: Any = SimpleNamespace(
        id="r", message_type="assistant.request", source_app="assistant", target_app="sheets",
        chain_id="c", body="Remove the extra text", payload={},
    )  # fmt: skip
    prompt = request_prompt("Secretary", node)
    assert prompt.startswith("[request from ")  # what the loop knows an order by
    assert "sheets.edit" in prompt and "answer with sheets.message.send" not in prompt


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
            click = asyncio.create_task(
                sp.apply(
                    sm,
                    DEV_ADMIN_ID,
                    dict(p.input),
                    reason=p.reason,
                    proposal_id=p.id,
                    task_id=p.task_id,
                )
            )
            await asyncio.sleep(0.3)
            await db.commit()
        return await click

    out = client.portal.call(both)
    assert out["ok"] is False and out["error"]["code"] == "stale"
    assert "Leute" in client.portal.call(_text, client, sheet)


# --- the change as a person reads it (sheets/changes.py) -----------------------------------------


def _look(client: TestClient, p: Any) -> dict[str, Any]:
    r = client.get(f"/api/sheets/proposed/{p.id}", headers=AUTH)
    assert r.status_code == 200, r.text
    return dict(r.json())


def _by_hand(client: TestClient, sheet: uuid.UUID, text: str) -> None:
    async def save() -> None:
        async with client.app.state.sessionmaker() as db:
            await SheetStore(db, DEV_ADMIN_ID).update(sheet, text=text)
            await db.commit()

    client.portal.call(save)


def test_a_card_says_what_the_click_will_save_and_then_where_it_is(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, REPLACE)
    client.portal.call(_add, client, p)
    seen = _look(client, p)
    assert (seen["state"], seen["title"], seen["sheet_id"]) == ("open", "Probe", str(sheet))
    assert seen["proposal"]["id"] == str(p.id)
    note = seen["change"]["notes"][0]
    assert (note["old_chords"], note["new_chords"], note["line"]) == ("Am", "Em", 1)
    client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    _by_hand(client, sheet, SONG.replace("Welt", "Leute"))  # what came later is not its doing
    saved = _look(client, p)
    assert (saved["state"], saved["version"]) == ("saved", 2)
    assert saved["change"]["notes"] == seen["change"]["notes"]


def test_a_card_of_a_sheet_that_moved_on_says_so_and_still_shows_its_change(
    client: TestClient,
) -> None:
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, REPLACE)
    client.portal.call(_add, client, p)
    _by_hand(client, sheet, SONG.replace("Welt", "Leute"))
    seen = _look(client, p)
    assert seen["state"] == "changed"
    assert [n["what"] for n in seen["change"]["notes"]] == ["chords"]
    assert client.delete(f"/api/sheets/{sheet}", headers=AUTH).status_code == 204
    assert _look(client, p)["state"] == "gone"


def test_a_refused_card_is_closed_and_another_persons_is_not_there(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    p, _ = propose(client, sheet, REPLACE)
    client.portal.call(_add, client, p)

    async def of_another() -> int:
        async with client.app.state.sessionmaker() as db:
            try:
                await sp.look(db, uuid.uuid4(), p.id)
            except SheetError as exc:
                return exc.status
            return 0

    assert client.portal.call(of_another) == 404
    client.post(f"/api/agent/proposals/{p.id}/refuse", headers=AUTH)
    assert _look(client, p)["state"] == "closed"
    assert client.get(f"/api/sheets/proposed/{uuid.uuid4()}", headers=AUTH).status_code == 404


def test_an_entry_of_the_history_says_its_change_too(client: TestClient) -> None:
    sheet = client.portal.call(_sheet, client)
    _by_hand(client, sheet, SONG.replace("Welt", "Leute"))
    second = client.get(f"/api/sheets/{sheet}/history/2", headers=AUTH).json()
    assert [n["what"] for n in second["change"]["notes"]] == ["text"]
    assert client.get(f"/api/sheets/{sheet}/history/1", headers=AUTH).json()["change"] is None
