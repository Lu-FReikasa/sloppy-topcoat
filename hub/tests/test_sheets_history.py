"""The history of a sheet (sheets/store.py): every path that writes one leaves a version, a version
can be seen as a diff and restored, an outdated save is refused, a deletion can be undone."""

import asyncio
import importlib.util
import pathlib
import uuid
from typing import Any
from unittest import mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_sheet_proposals import REPLACE, propose
from tests.test_sheets_research import world
from tests.users import make_user
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask, Conversation, Message
from topcoat_hub.proposals import content_hash
from topcoat_hub.sheets import research
from topcoat_hub.sheets.research import Job, Request
from topcoat_hub.sheets.store import SheetError, SheetStore

SONG = "{title: Probe}\n{artist: Example Band}\n\n[Am]Hallo [G]Welt\n"
MIGRATION = pathlib.Path(__file__).parent.parent / "migrations/versions/sh04_sheet_history.py"


def _create(client: TestClient, song: str = SONG, **body: Any) -> dict[str, Any]:
    r = client.post("/api/sheets", headers=AUTH, json={"text": song, **body})
    assert r.status_code == 201, r.text
    return dict(r.json())


def _patch(client: TestClient, sid: str, **body: Any) -> Any:
    return client.patch(f"/api/sheets/{sid}", headers=AUTH, json=body)


def _history(client: TestClient, sid: str) -> list[dict[str, Any]]:
    r = client.get(f"/api/sheets/{sid}/history", headers=AUTH)
    assert r.status_code == 200, r.text
    return list(r.json()["versions"])


def _version(client: TestClient, sid: str, number: int, **params: Any) -> dict[str, Any]:
    r = client.get(f"/api/sheets/{sid}/history/{number}", headers=AUTH, params=params)
    assert r.status_code == 200, r.text
    return dict(r.json())


# --- each path that writes a sheet ----------------------------------------------------------------


def test_a_new_sheet_is_its_first_version(client: TestClient) -> None:
    got = _create(client, version_note="studio")
    assert got["version"] == 1
    (v,) = _history(client, got["id"])
    assert (v["number"], v["author"], v["title"], v["version_note"]) == (
        1,
        "person",
        "Probe",
        "studio",
    )
    first = _version(client, got["id"], 1)
    assert "[Am]Hallo" in first["chordpro"] and first["against"] is None and first["diff"] == []


@pytest.mark.parametrize(
    "change",
    [
        {"text": SONG.replace("Welt", "Leute"), "base_version": 1},
        {"capo": 3},
        {"transpose": 2},
        {"title": "Other"},
        {"artist": "Other"},
        {"version_note": "live"},
    ],
)
def test_every_change_of_a_sheet_is_a_version(client: TestClient, change: dict[str, Any]) -> None:
    sid = _create(client)["id"]
    r = _patch(client, sid, reason="as we play it", **change)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2
    new, old = _history(client, sid)
    assert (new["number"], new["author"], new["reason"]) == (2, "person", "as we play it")
    assert old["number"] == 1


def test_how_a_sheet_is_shown_and_an_empty_change_leave_no_version(client: TestClient) -> None:
    sid = _create(client)["id"]
    for change in ({"capo_view": False}, {"instrument": "piano"}, {"view_transpose": 2}):
        assert _patch(client, sid, **change).json()["version"] == 1
    assert _patch(client, sid, title="Probe").json()["version"] == 1
    assert len(_history(client, sid)) == 1


def test_a_research_writes_a_version(client: TestClient) -> None:
    job = Job(uuid.uuid4(), DEV_ADMIN_ID, Request("Example Song", "Example Band", "guitar", "easy"))

    async def go() -> None:
        out = await research.research(world(), job.request)
        await client.app.state.sheet_research.file(job, out, "en")

    client.portal.call(go)
    (v,) = _history(client, str(job.sheet_id))
    assert (v["number"], v["author"], v["reason"]) == (1, "research", "easy")


def test_a_confirmed_proposal_writes_a_version_with_its_chat(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    sid = _create(client)["id"]
    p, why = propose(client, sid, REPLACE)
    assert p is not None, why
    chat, task = uuid.uuid4(), uuid.uuid4()

    async def add() -> int:
        async with client.app.state.sessionmaker() as db:
            db.add(Conversation(id=chat, user_id=DEV_ADMIN_ID, title="c"))
            await db.flush()
            db.add(AgentTask(id=task, user_id=DEV_ADMIN_ID, prompt="q", title="q", status="done"))
            await db.flush()
            m = Message(
                conversation_id=chat, user_id=DEV_ADMIN_ID, role="assistant", agent_task_id=task
            )
            p.task_id = task
            p.content_hash = content_hash(p)
            db.add_all([m, p])
            await db.commit()
            return m.id

    message = client.portal.call(add)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.json()["status"] == "executed", r.text
    v = _history(client, sid)[0]
    assert (v["number"], v["author"], v["reason"]) == (2, "agent", "Lu: Em statt Am")
    assert (v["conversation_id"], v["message_id"], v["proposal_id"]) == (
        str(chat),
        message,
        str(p.id),
    )
    # the history outlives the chat it came from
    assert client.delete(f"/api/conversations/{chat}", headers=AUTH).status_code in (200, 204)
    v = _history(client, sid)[0]
    assert v["conversation_id"] is None and v["message_id"] is None and v["author"] == "agent"


def test_the_migration_writes_version_1_of_each_sheet(client: TestClient) -> None:
    sid = _create(client, version_note="old")["id"]
    spec = importlib.util.spec_from_file_location("sh04_sheet_history", MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        with mock.patch.object(module.op, "execute", lambda sql: conn.execute(text(sql))):
            conn.execute(text("DELETE FROM sheet_versions"))
            module.op.execute(module.FIRST_VERSIONS)
        row = conn.execute(
            text(
                "SELECT v.number, v.author, v.version_note, v.chordpro = s.chordpro,"
                " v.at = s.updated_at, v.user_id = s.user_id"
                " FROM sheet_versions v JOIN sheets s ON s.id = v.sheet_id WHERE s.id = :id"
            ),
            {"id": sid},
        ).one()
        conn.rollback()
    engine.dispose()
    assert tuple(row) == (1, "hub", "old", True, True, True)


# --- diff and restore -----------------------------------------------------------------------------


def test_a_change_is_seen_as_a_diff_and_restored(client: TestClient) -> None:
    sid = _create(client, version_note="studio")["id"]
    assert _patch(
        client, sid, text=SONG.replace("[Am]", "[Em]"), base_version=1, version_note="live"
    ).is_success
    assert _patch(client, sid, title="Renamed").is_success
    second = _version(client, sid, 2)
    assert second["against"] == 1
    assert "-[Am]Hallo [G]Welt" in second["diff"] and "+[Em]Hallo [G]Welt" in second["diff"]
    assert not any(line.startswith(("---", "+++")) for line in second["diff"])
    # from now (3) back to the first
    back = _version(client, sid, 1, against=3)
    assert "+[Am]Hallo [G]Welt" in back["diff"]

    r = client.post(f"/api/sheets/{sid}/history/1/restore", headers=AUTH, json={"base_version": 3})
    assert r.status_code == 200, r.text
    assert (r.json()["version"], r.json()["title"], r.json()["version_note"]) == (
        4,
        "Probe",
        "studio",
    )
    versions = _history(client, sid)
    assert [v["number"] for v in versions] == [4, 3, 2, 1]
    assert (versions[0]["author"], versions[0]["restored_from"]) == ("restore", 1)
    assert _version(client, sid, 4)["chordpro"] == _version(client, sid, 1)["chordpro"]
    for number, against in ((9, 1), (1, 9)):  # no such version
        url = f"/api/sheets/{sid}/history/{number}?against={against}"
        assert client.get(url, headers=AUTH).status_code == 404
    for url in (f"history/{2**31}", f"history/1?against={2**31}"):  # more than the column holds
        assert client.get(f"/api/sheets/{sid}/{url}", headers=AUTH).status_code == 422
    # what it already says is not written again
    r = client.post(f"/api/sheets/{sid}/history/1/restore", headers=AUTH, json={"base_version": 4})
    assert r.json()["version"] == 4 and len(_history(client, sid)) == 4


# --- an outdated base -----------------------------------------------------------------------------


def test_a_save_on_an_outdated_base_is_refused(client: TestClient) -> None:
    sid = _create(client)["id"]
    assert _patch(client, sid, title="First window", base_version=1).status_code == 200
    for change in ({"text": SONG}, {"title": "Second window"}, {"capo": 1}, {"transpose": 1}):
        r = _patch(client, sid, base_version=1, **change)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "sheet_changed", change
    r = client.post(f"/api/sheets/{sid}/history/1/restore", headers=AUTH, json={"base_version": 1})
    assert r.status_code == 409
    # a whole new text that does not say what it was made on could overwrite anything
    r = _patch(client, sid, text=SONG)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "base_required"
    got = client.get(f"/api/sheets/{sid}", headers=AUTH).json()
    assert got["title"] == "First window" and got["version"] == 2


async def test_of_two_saves_at_once_only_one_wins(client: TestClient) -> None:
    sid = uuid.UUID(_create(client)["id"])
    engine = create_async_engine(TEST_DB_URL)
    try:
        async with AsyncSession(engine) as first, AsyncSession(engine) as second:
            await SheetStore(second, DEV_ADMIN_ID).get(sid)  # already read: the lock reads again
            await SheetStore(first, DEV_ADMIN_ID).update(sid, title="First", base_version=1)
            later = asyncio.create_task(
                SheetStore(second, DEV_ADMIN_ID).update(sid, title="Second", base_version=1)
            )
            await asyncio.sleep(0.3)  # the second save now waits on the first
            assert not later.done()
            await first.commit()
            with pytest.raises(SheetError) as refused:
                await later
            assert refused.value.code == "sheet_changed"
    finally:
        await engine.dispose()
    assert [v["title"] for v in _history(client, str(sid))] == ["First", "Probe"]


# --- the trash ------------------------------------------------------------------------------------


def _trash(client: TestClient) -> list[str]:
    return [s["id"] for s in client.get("/api/sheets/trash", headers=AUTH).json()["sheets"]]


def _items(client: TestClient, setlist: str) -> list[str]:
    got = client.get(f"/api/sheets/setlists/{setlist}", headers=AUTH).json()["items"]
    return [i["sheet_id"] for i in got]


def test_a_deleted_sheet_is_in_the_trash_and_comes_back(client: TestClient) -> None:
    song = SONG.replace("Probe", f"Trash {uuid.uuid4().hex[:6]}")
    sid = _create(client, song)["id"]
    _patch(client, sid, capo=2)
    setlist = client.post(
        "/api/sheets/setlists", headers=AUTH, json={"name": "Gig", "items": [{"sheet_id": sid}]}
    ).json()["id"]
    assert client.delete(f"/api/sheets/{sid}", headers=AUTH).status_code == 204
    assert sid in _trash(client)
    listed = client.get("/api/sheets", headers=AUTH).json()["sheets"]
    assert sid not in [s["id"] for s in listed]
    # nothing reads or changes it there
    for path in ("", "/history", "/history/1"):
        assert client.get(f"/api/sheets/{sid}{path}", headers=AUTH).status_code == 404
    assert _patch(client, sid, capo=0).status_code == 404
    assert client.delete(f"/api/sheets/{sid}", headers=AUTH).status_code == 404
    # its place in a setlist is kept through a reorder, but it is not added to another one
    items = {"items": [{"sheet_id": sid}]}
    url = f"/api/sheets/setlists/{setlist}"
    assert client.patch(url, headers=AUTH, json=items).status_code == 200
    r = client.post("/api/sheets/setlists", headers=AUTH, json={"name": "New", **items})
    assert r.status_code == 404

    r = client.post(f"/api/sheets/trash/{sid}/restore", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["capo"] == 2 and len(_history(client, sid)) == 2
    assert sid not in _trash(client) and _items(client, setlist) == [sid]
    assert client.post(f"/api/sheets/trash/{sid}/restore", headers=AUTH).status_code == 404


def test_a_setlist_plays_whichever_version_of_the_song_comes_back(client: TestClient) -> None:
    song = SONG.replace("Probe", f"Twice {uuid.uuid4().hex[:6]}")
    a, b = _create(client, song)["id"], _create(client, song)["id"]
    setlist = client.post(
        "/api/sheets/setlists", headers=AUTH, json={"name": "Gig", "items": [{"sheet_id": a}]}
    ).json()["id"]
    for sid in (a, b):
        assert client.delete(f"/api/sheets/{sid}", headers=AUTH).status_code == 204
    assert _items(client, setlist) == [b]
    assert client.post(f"/api/sheets/trash/{a}/restore", headers=AUTH).status_code == 200
    assert _items(client, setlist) == [a]


def test_a_song_keeps_its_place_in_a_setlist_while_any_sheet_of_it_is_left(
    client: TestClient,
) -> None:
    song = SONG.replace("Probe", f"Left {uuid.uuid4().hex[:6]}")
    a, b = _create(client, song)["id"], _create(client, song)["id"]
    setlist = client.post(
        "/api/sheets/setlists", headers=AUTH, json={"name": "Gig", "items": [{"sheet_id": a}]}
    ).json()["id"]
    for sid in (a, b):
        client.delete(f"/api/sheets/{sid}", headers=AUTH)
    assert _items(client, setlist) == [b]
    # one of the two goes for good: the other can still come back, so the place waits on it
    assert client.delete(f"/api/sheets/trash/{b}", headers=AUTH).status_code == 204
    assert _items(client, setlist) == [a]
    # the song pasted again is played, not "in the trash"; another song's place stays
    assert _items(client, setlist) == [a] and _create(client)["id"] not in _items(client, setlist)
    new = _create(client, song)["id"]
    assert _items(client, setlist) == [new]


def test_a_sheet_is_deleted_for_good_only_from_the_trash(client: TestClient) -> None:
    sid = _create(client)["id"]
    assert client.delete(f"/api/sheets/trash/{sid}", headers=AUTH).status_code == 404
    client.delete(f"/api/sheets/{sid}", headers=AUTH)
    assert client.delete(f"/api/sheets/trash/{sid}", headers=AUTH).status_code == 204
    assert sid not in _trash(client)
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        left = conn.execute(
            text("SELECT count(*) FROM sheet_versions WHERE sheet_id = :id"), {"id": sid}
        ).scalar_one()
    engine.dispose()
    assert left == 0


def test_the_history_and_the_trash_are_personal(client: TestClient) -> None:
    sid = _create(client)["id"]
    _, other = make_user(TEST_DB_URL, f"sheets-{uuid.uuid4().hex[:6]}")
    base = {"base_version": 1}
    assert client.get(f"/api/sheets/{sid}/history", headers=other).status_code == 404
    assert client.get(f"/api/sheets/{sid}/history/1", headers=other).status_code == 404
    r = client.post(f"/api/sheets/{sid}/history/1/restore", headers=other, json=base)
    assert r.status_code == 404
    client.delete(f"/api/sheets/{sid}", headers=AUTH)
    assert client.get("/api/sheets/trash", headers=other).json() == {"sheets": []}
    assert client.post(f"/api/sheets/trash/{sid}/restore", headers=other).status_code == 404
    assert client.delete(f"/api/sheets/trash/{sid}", headers=other).status_code == 404
    assert sid in _trash(client)
