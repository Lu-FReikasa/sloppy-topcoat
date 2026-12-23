"""The wider cases of the scope for sheet changes (D150): a follow-up without a title, an order to
the employee Sheets, a spoken request. Each limit on its own: outside of it the card stays."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from tests.conftest import AUTH
from tests.test_sheet_scope import (
    ASK,
    CAPO,
    URL,
    _chat,
    _get,
    _sheet,
    _task,
    allow,
    cards,
    run,
    waits,
)
from tests.test_sheet_scope import finish as propose
from topcoat_hub import secretary, sheet_scope, voice_agent
from topcoat_hub import sheet_follow_up as follow
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.models import (
    DEV_ADMIN_ID,
    AgentProposal,
    AgentTask,
    Conversation,
    Message,
    Order,
    Project,
    ProjectNode,
)
from topcoat_hub.sheets.store import SheetStore
from topcoat_hub.tools import Caller

TITLE = "Hold the Line"
OTHER = "{title: Africa}\n[C]Text [G]Text\n"
NEXT = "und jetzt Kapo 3"
CAPO3 = [{"kind": "capo", "capo": 3}]


@pytest.fixture(autouse=True)
def _proposals_on(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)


def allow_wide(client: TestClient) -> None:
    r = client.post(URL, json={"covers": 2}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["scope"]["covers"] == 2


NOTES: list[str] = []  # why the last change waits, as the run's diagnosis says


def finish(client: TestClient, task: uuid.UUID, *changes: tuple[uuid.UUID, list]) -> None:
    NOTES[:] = propose(client, task, *changes)


async def _say(
    client: TestClient, chat: uuid.UUID, text: str, role: str = "user", **more: Any
) -> int:
    async with client.app.state.sessionmaker() as db:
        row = Message(conversation_id=chat, user_id=DEV_ADMIN_ID, role=role, content=text, **more)
        db.add(row)
        await db.commit()
        return row.id


def reads(sheet: uuid.UUID) -> list[tuple[str, dict]]:
    return [("sheets.list", {}), ("sheets.read", {"id": str(sheet)})]


def follow_up(
    client: TestClient,
    sheet: uuid.UUID,
    before: list[tuple[str, str]],
    text: str = NEXT,
    edits: list | None = None,
) -> uuid.UUID:
    """A chat with these messages before it, then ``text``; its run changes ``sheet``."""
    chat = run(client, _chat, client)
    for role, said in before:
        run(client, _say, client, chat, said, role)
    run(client, _say, client, chat, text)
    task = run(client, _task, client, chat, reads(sheet))
    finish(client, task, (sheet, edits or CAPO3))
    return task


def saved(client: TestClient, task: uuid.UUID) -> bool:
    return [p["status"] for p in cards(client, task)] == ["executed"]


# --- an old scope does not grow -------------------------------------------------------------------


@pytest.mark.parametrize("case", ["follow-up", "spoken", "order", "let Sheets"])
def test_a_scope_given_before_does_not_cover_the_new_cases(client: TestClient, case: str) -> None:
    sheet = run(client, _sheet, client)
    assert allow(client)["covers"] == 1  # the page of before names no cases

    def once() -> uuid.UUID:
        if case == "follow-up":
            return follow_up(client, sheet, [("user", f"Was steht in {TITLE}?")])
        if case == "order":
            return order(client, sheet)
        said = {"origin": "voice"} if case == "spoken" else {}
        text = ASK if case == "spoken" else f"Lass Sheets bei {TITLE} den Kapo auf 2 setzen"
        task = run(client, _task, client, run(client, _chat, client, text, **said))
        finish(client, task, (sheet, CAPO))
        return task

    assert waits(client, once(), sheet) and NOTES
    allow_wide(client)  # the person's new click does it
    assert saved(client, once())


def test_a_card_from_before_gives_only_what_it_showed(client: TestClient) -> None:
    raw = {"node": "sheets", "capability": "sheets.scope", "input": {}, "reason": "verlangt"}
    caller = Caller(DEV_ADMIN_ID, True, "agent", None)
    store = client.app.state.proposals.create_from_finish
    from topcoat_hub.proposals import content_hash

    async def older(task: uuid.UUID) -> None:
        async with client.app.state.sessionmaker() as db:
            p = await db.scalar(select(AgentProposal).where(AgentProposal.task_id == task))
            p.input = {"days": 30}
            p.content_hash = content_hash(p)
            await db.commit()

    for old, covers in ((True, 1), (False, 2)):
        # a narrow scope in force does not keep the wider one from being proposed
        task = run(client, _task, client, None)
        assert run(client, store, caller, task, [dict(raw)], {}) == []
        [card] = cards(client, task)
        assert "Sheets" in card["effect"] and card["status"] == "pending"
        if old:
            run(client, older, task)
        r = client.post(f"/api/agent/proposals/{card['id']}/execute", headers=AUTH)
        assert r.json()["status"] == "executed", r.text
        assert client.get(URL, headers=AUTH).json()["scope"]["covers"] == covers
    task = run(client, _task, client, None)
    [note] = run(client, store, caller, task, [dict(raw)], {})
    assert "in force" in note


def test_only_known_cases_can_be_given(client: TestClient) -> None:
    for body in ({"covers": 3}, {"covers": 2, "days": 900}):
        assert client.post(URL, json=body, headers=AUTH).status_code == 422
    assert client.get(URL, headers=AUTH).json() == {"scope": None, "days": 30, "covers": 2}


# --- follow-ups -----------------------------------------------------------------------------------


def test_a_follow_up_changes_the_one_sheet_the_chat_is_about(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    run(client, _sheet, client, OTHER)  # another sheet that nobody mentioned
    allow_wide(client)
    task = follow_up(client, sheet, [("user", ASK), ("assistant", "Gespeichert.")])
    assert saved(client, task) and run(client, _get, client, sheet).capo == 3


def test_follow_ups_go_on_while_each_was_about_the_sheet(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    chat = run(client, _chat, client, ASK)
    for text, edits in ((None, CAPO), (NEXT, CAPO3), ("jetzt Kapo 4", [{**CAPO[0], "capo": 4}])):
        if text:
            run(client, _say, client, chat, text)
        task = run(client, _task, client, chat, reads(sheet))
        finish(client, task, (sheet, edits))
        assert saved(client, task), text
    assert run(client, _get, client, sheet).capo == 4


@pytest.mark.parametrize(
    ("before", "why"),
    [
        ([], "names no sheet"),
        ([("assistant", f"Meinst du {TITLE}?")], "names no sheet"),  # only the model named it
        ([("user", f"Zeig mir {TITLE} und Africa")], "more than one"),
        ([("user", ASK), ("assistant", "Africa hat übrigens Kapo 1.")], "more than one"),
        ([("user", ASK), ("user", "Wie warm ist der Server?")], "about something else"),
        ([("user", f"Vergleich {TITLE} mit Rosanna")], "more than one"),  # "Rosanna (Live)"
        ([("user", ASK), ("user", f"Nein, nicht {TITLE}")], "does not settle"),
        ([("user", f"Was steht in {TITLE} und dem anderen?")], "does not settle"),
        ([("user", ASK), *[("assistant", "…")] * follow.RECENT], "names no sheet"),  # long ago
    ],
)
def test_a_follow_up_waits_when_the_sheet_is_not_clear(
    client: TestClient, before: list, why: str
) -> None:
    sheet = run(client, _sheet, client)
    run(client, _sheet, client, OTHER)
    run(client, _sheet, client, "{title: Rosanna (Live)}\n[C]Text\n")
    allow_wide(client)
    assert waits(client, follow_up(client, sheet, before), sheet) and why in NOTES[0]


def test_a_follow_up_never_changes_another_sheet_than_the_chats(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    other = run(client, _sheet, client, OTHER)
    allow_wide(client)
    task = follow_up(client, other, [("user", ASK)])
    assert waits(client, task, other) and run(client, _get, client, sheet).version == 1


def test_a_sheet_read_before_or_the_window_it_is_open_in_makes_two(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    other = run(client, _sheet, client, OTHER)
    allow_wide(client)
    chat = run(client, _chat, client, f"Was steht in {TITLE}?")
    run(client, _task, client, chat, reads(other))
    run(client, _say, client, chat, NEXT)
    task = run(client, _task, client, chat, reads(sheet))
    finish(client, task, (sheet, CAPO3))
    assert waits(client, task, sheet)

    async def in_window(shown: uuid.UUID) -> uuid.UUID:
        chat = await _chat(client, f"Was steht in {TITLE}?", NEXT)
        async with client.app.state.sessionmaker() as db:
            place = {"module": "page.sheets", "props": {"id": str(shown)}}
            await db.execute(
                update(Conversation).where(Conversation.id == chat).values(context=place)
            )
            await db.commit()
        return chat

    for shown, stays in ((other, True), (sheet, False)):
        task = run(client, _task, client, client.portal.call(in_window, shown), reads(sheet))
        finish(client, task, (sheet, CAPO3))
        assert saved(client, task) is not stays


@pytest.mark.parametrize("yes", ["ja", "Ja, mach das.", "yes, do it", "Mach es so, bitte"])
def test_a_bare_yes_never_saves(client: TestClient, yes: str) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    before = [("user", f"Was steht in {TITLE}?"), ("assistant", "Soll ich den Kapo auf 3 setzen?")]
    assert waits(client, follow_up(client, sheet, before, yes), sheet)


def test_a_follow_up_covers_only_the_kind_it_names(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    text = [{"kind": "replace", "old": "Zweite", "new": "Dritte"}]
    assert waits(client, follow_up(client, sheet, [("user", ASK)], NEXT, text), sheet)
    assert waits(client, follow_up(client, sheet, [("user", ASK)], NEXT, [*CAPO3, *text]), sheet)


@pytest.mark.parametrize(
    "text",
    [
        NEXT,
        "and now capo 3",
        "Danke! Und jetzt den Kapo auf vier, bitte.",
        "noch einen Halbton höher",
        "two semitones down",
        "transpose it up 2 semitones",
        "Setz im Sheet den Kapo auf 2",
        "streich die erste Zeile",
        "delete the last two lines",
        "Now change the last chord to F#m",
        "Ersetze „Welt“ durch „Erde“",
        "Kannst du den Kapo auf 3 setzen?",
    ],
)
def test_a_plain_follow_up_is_understood(text: str) -> None:
    assert follow.follow_up_kinds(text)


@pytest.mark.parametrize(
    "text",
    [
        # another song, by a title no sheet has
        "Setz bei Rosanna den Kapo auf 3",
        "Capo 3 for Rosanna",
        "in „Rosanna“ Kapo 3",
        # which of several: maybe the next one of the setlist
        "setz im zweiten Lied den Kapo auf 2",
        "Setz im nächsten Song den Kapo auf 2",
        "change the capo of the second one to 2",
        "setz beim letzten den Kapo auf 2",
        "setz den Kapo in dem letzten auf 2",
        # the sheet itself, several, a new one
        "lösch es",
        "lösch das Lied",
        "delete it now",
        "mach das höher und lösch dann das Sheet",
        "bei allen Kapo 3",
        "leg ein neues Sheet mit Kapo 3 an",
        "move it to the end",
        # no request, or one that is not settled
        "und jetzt Kapo 3?",
        "Kapo 3 oder 4",
        "vielleicht Kapo 3",
        "kein Kapo",
        "ja, Kapo 3",
        "mach das",
        # another "key", "tone" or "line"
        "mach die Musik einen Ton leiser",
        "delete the last line of the log file",
        "§ capo 3",
    ],
)
def test_every_other_follow_up_keeps_its_card(text: str) -> None:
    assert not follow.follow_up_kinds(text)


# --- orders to the employee Sheets ----------------------------------------------------------------


async def _order(
    client: TestClient,
    chat: uuid.UUID,
    asked: int | None,
    read: list,
    stats: dict | None = None,
    target: str = "sheets",
    **task: Any,
) -> uuid.UUID:
    """What ``secretary.hand_on`` leaves: the request with its run, and the order that names it."""
    async with client.app.state.sessionmaker() as db:
        store = AgentStore(db, DEV_ADMIN_ID)
        row = await store.create_task("[request]", None, "gui", "tasks", application="sheets")
        for capability, given in read:
            await store.add_evidence(
                row, "live", {"capability": capability, "input": given}, "x", 1
            )
        if task:
            await db.execute(update(AgentTask).where(AgentTask.id == row.id).values(**task))
        project = Project(user_id=DEV_ADMIN_ID, title=f"Secretary {uuid.uuid4()}")
        db.add(project)
        await db.flush()
        node = ProjectNode(
            user_id=DEV_ADMIN_ID, project_id=project.id, kind="report", title="t", number="1",
            message_type="assistant.request", source_app="assistant", target_app="sheets",
            msg_state="running", task_id=row.id, stats=stats,
        )  # fmt: skip
        db.add(node)
        await db.flush()
        db.add(
            Order(
                user_id=DEV_ADMIN_ID, conversation_id=chat, target=target, message_id=node.id,
                topic="Kapo", asked_message_id=asked,
            )
        )  # fmt: skip
        await db.commit()
        return row.id


def order(
    client: TestClient,
    sheet: uuid.UUID,
    text: str = ASK,
    *,
    traced: bool = True,
    then: str | None = None,
    chat_read: list | None = None,
    read: list | None = None,
    **more: Any,
) -> uuid.UUID:
    """The person writes ``text``, the chat reads the sheet and hands it to Sheets."""
    chat = run(client, _chat, client)
    asked = run(client, _say, client, chat, text)
    run(client, _task, client, chat, reads(sheet) if chat_read is None else chat_read)
    task = run(
        client, _order, client, chat, asked if traced else None, read or reads(sheet), **more
    )
    if then:
        run(client, _say, client, chat, then)
    finish(client, task, (sheet, CAPO))
    return task


@pytest.mark.parametrize("text", [ASK, f"Lass Sheets bei {TITLE} den Kapo auf 2 setzen"])
def test_a_change_handed_to_sheets_is_saved_for_the_persons_message(
    client: TestClient, text: str
) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    task = order(client, sheet, text)
    assert saved(client, task) and run(client, _get, client, sheet).capo == 2
    # the history names the person's chat and message, not only the order's run
    newest = client.get(f"/api/sheets/{sheet}/history", headers=AUTH).json()["versions"][0]
    assert newest["author"] == "agent" and newest["conversation_id"]


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        # an API key's message, an order from before, a part of a check
        ({"traced": False}, "does not name the person's message"),
        # the order's text says more than the person did
        ({"text": "Kümmere dich um meine Sheets"}, "does not plainly ask"),
        ({"text": f"Lass Sheets {TITLE} löschen"}, "does not plainly ask"),
        ({"then": "Halt, doch nicht"}, "wrote again"),
        ({"read": [("web.fetch", {"url": "https://example.org"})]}, "something else than this"),
        ({"read": [("sheets.read", {"id": str(uuid.uuid4())})]}, "something else than this"),
        # what the chat read went into the order's text
        ({"chat_read": [("web.fetch", {"url": "https://a.org"})]}, "something else than this"),
        ({"chat_read": [("sheets.read", {"id": str(uuid.uuid4())})]}, "something else than this"),
        ({"stats": {"retried": {"manual": []}}}, "tried again"),
        ({"target": "admin"}, "not started by the person's message"),
        ({"via": "api"}, "not started by the person"),
        ({"scope": {"screen_read": True}}, "read more than"),
        ({"application": "dev"}, "not started by the person's message"),
    ],
)
def test_an_order_waits_outside_the_limits(client: TestClient, kw: dict, why: str) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    assert waits(client, order(client, sheet, **kw), sheet)
    assert why in NOTES[0]


def test_a_web_check_before_the_order_ends_the_coverage(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    chat = run(client, _chat, client, "Was gibt es Neues?")
    run(client, _task, client, chat, [("web.fetch", {"url": "https://example.org"})])
    asked = run(client, _say, client, chat, ASK)
    run(client, _task, client, chat, reads(sheet))  # what the chat read for the order
    task = run(client, _order, client, chat, asked, reads(sheet))
    finish(client, task, (sheet, CAPO))
    assert waits(client, task, sheet) and "check before it" in NOTES[0]


@pytest.mark.parametrize(("employee", "stays"), [("research", True), ("sheets", False)])
def test_another_employees_result_before_the_order_ends_the_coverage(
    client: TestClient, employee: str, stays: bool
) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    chat = run(client, _chat, client, "Was gibt es Neues?")
    run(client, _order, client, chat, None, [], target=employee)

    async def done() -> None:
        async with client.app.state.sessionmaker() as db:
            await db.execute(update(Order).values(status="done"))
            await db.commit()

    client.portal.call(done)
    asked = run(client, _say, client, chat, ASK)
    task = run(client, _order, client, chat, asked, reads(sheet))
    finish(client, task, (sheet, CAPO))
    assert saved(client, task) is not stays
    assert not stays or "another employee" in NOTES[0]


def test_a_run_of_no_order_waits(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    task = run(client, _task, client, None, reads(sheet), origin="tasks", application="sheets")
    finish(client, task, (sheet, CAPO))
    assert waits(client, task, sheet)


def test_one_message_saves_once_through_the_chat_and_an_order(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    up = [{"kind": "transpose", "semitones": 2}]
    text = f"Transponiere {TITLE} um 2 Halbtöne nach oben"
    for first_is_order in (True, False):
        chat = run(client, _chat, client)
        asked = run(client, _say, client, chat, text)
        by_order = run(client, _order, client, chat, asked, reads(sheet))
        by_chat = run(client, _task, client, chat, reads(sheet))
        first, again = (by_order, by_chat) if first_is_order else (by_chat, by_order)
        finish(client, first, (sheet, up))
        assert saved(client, first)
        after = run(client, _get, client, sheet).chordpro
        finish(client, again, (sheet, up))
        assert [p["status"] for p in cards(client, again)] == ["pending"]
        assert run(client, _get, client, sheet).chordpro == after


@pytest.mark.parametrize("from_person", [True, False])
def test_only_the_signed_in_persons_message_is_kept_on_an_order(
    client: TestClient, from_person: bool
) -> None:
    from tests.test_secretary import _service

    class Agents:
        async def start(self, *_a: Any, **_k: Any) -> Any:
            async with client.app.state.sessionmaker() as db:
                return await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui", "tasks")

    chat = run(client, _chat, client)
    asked = run(client, _say, client, chat, ASK)
    answer = run(client, _say, client, chat, "", "assistant")
    run(client, _say, client, chat, "und noch etwas")  # written while it was handed on
    decision = secretary.Route("hand_on", to="sheets", topic="Kapo", changes=True)
    handed = client.portal.call(
        lambda: secretary.hand_on(
            _service(client, Agents()), DEV_ADMIN_ID, True, chat, decision,
            chat_message_id=answer, from_person=from_person,
        )
    )  # fmt: skip
    assert handed.order.asked_message_id == (asked if from_person else None)
    # the person's own words go along, not what was written while it was handed on
    assert handed.message.payload.get("said") == ([ASK] if from_person else None)


@pytest.mark.parametrize(("employee", "along"), [("admin", 3), ("research", 1)])
def test_an_order_carries_the_persons_own_words(
    client: TestClient, employee: str, along: int
) -> None:
    from tests.test_secretary import _service
    from topcoat_hub.message_service import SAID, request_prompt
    from topcoat_hub.project_shapes import message_view

    class Agents:
        async def start(self, *_a: Any, **_k: Any) -> Any:
            async with client.app.state.sessionmaker() as db:
                return await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui", "tasks")

    chat = run(client, _chat, client)
    words = ["ganz alt", "Der Platz auf node-b", "nur die Backups\nbitte", "ja"]
    for text in words:
        run(client, _say, client, chat, text)
        answer = run(client, _say, client, chat, "Soll ich?", "assistant")
    decision = secretary.Route("hand_on", to=employee, topic="Platten auf node-b")
    handed = client.portal.call(
        lambda: secretary.hand_on(
            _service(client, Agents()), DEV_ADMIN_ID, True, chat, decision,
            chat_message_id=answer, from_person=True,
        )
    )  # fmt: skip
    # Research goes to the internet with what it reads: it gets no more than the message itself
    assert handed.message.payload["said"] == words[-along:]
    prompt = request_prompt("P", handed.message)
    assert SAID in prompt and "> ja" in prompt and "Soll ich?" not in prompt
    if along == 3:
        assert "> nur die Backups\n> bitte" in prompt
    # the page and the search keep the order alone
    assert "ja" not in handed.message.body.split()
    shown = message_view(handed.message)["payload"]
    assert shown == {k: v for k, v in handed.message.payload.items() if k != "said"}


@pytest.mark.parametrize("how", ["filed", "noted", "open"])
def test_a_confidential_akte_keeps_the_earlier_words_back(client: TestClient, how: str) -> None:
    """One message goes along when a turn of the chat is in a confidential Akte, or when such an
    Akte refers to one of its messages; an ordinary Akte changes nothing."""
    from tests.test_secretary import _service
    from topcoat_hub.akten import TurnFilings
    from topcoat_hub.project_store import ProjectStore

    maker = client.app.state.sessionmaker
    chat = run(client, _chat, client)
    asked = run(client, _say, client, chat, "Der Befund vom Arzt")
    answer = run(client, _say, client, chat, "Gelesen.", "assistant")

    async def place() -> None:
        store = ProjectStore(maker)
        akte = await store.create_project(DEV_ADMIN_ID, title=f"Akte {how}")
        if how != "open":
            await store.set_confidential(DEV_ADMIN_ID, akte.id, revision=akte.revision, on=True)
        filings = TurnFilings(maker)
        if how == "filed":
            await filings.file(DEV_ADMIN_ID, chat, answer, akte.id)
        else:
            await filings.note(DEV_ADMIN_ID, chat, asked, akte.id, True)

    client.portal.call(place)
    run(client, _say, client, chat, "Wie voll ist node-b?")
    last = run(client, _say, client, chat, "Ich gebe es weiter.", "assistant")
    said = client.portal.call(
        secretary._said_before, _service(client, None), DEV_ADMIN_ID, chat, last, "admin"
    )
    before = ["Der Befund vom Arzt"] if how == "open" else []
    assert said == [*before, "Wie voll ist node-b?"]


@pytest.mark.parametrize(
    "text",
    [
        f"Sheets soll bei {TITLE} den Kapo auf 2 setzen?",
        f"Have Sheets set the capo of {TITLE} to 2?",
        f"Have Sheets got the key change in {TITLE}?",
    ],
)
def test_a_question_about_sheets_is_no_order(text: str) -> None:
    assert not sheet_scope.asked_kinds(follow.spoken_to_the_chat(text), TITLE)
    told = follow.spoken_to_the_chat(f"Sheets soll bei {TITLE} den Kapo auf 2 setzen.")
    assert sheet_scope.asked_kinds(told, TITLE) == {"capo"}


def test_the_scope_knows_every_yes_of_the_live_voice() -> None:
    assert voice_agent._YES - {"bitte", "please"} == follow.YES
    assert voice_agent._YES | voice_agent._YES_FILL == follow.YES | follow.YES_FILL
    assert voice_agent.MAX_YES_WORDS == follow.MAX_YES_WORDS


# --- spoken requests ------------------------------------------------------------------------------


def spoken(client: TestClient, sheet: uuid.UUID, text: str) -> uuid.UUID:
    chat = run(client, _chat, client, text, origin="voice")
    task = run(client, _task, client, chat, reads(sheet))
    finish(client, task, (sheet, CAPO))
    return task


def test_a_spoken_request_is_saved_and_its_card_shows_what_was_heard(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    task = spoken(client, sheet, ASK)
    [card] = cards(client, task)
    assert card["status"] == "executed" and card["result"]["scope"]["heard"] == ASK
    assert not follow.ends_in_yes(f"{ASK}, bitte. Danke!")  # a courtesy is no yes
    assert "misheard" in sheet_scope.saved_line([card])
    # what was typed is not "heard"
    chat = run(client, _chat, client, f"Setz bei {TITLE} den Kapo auf 3")
    task = run(client, _task, client, chat, reads(sheet))
    finish(client, task, (sheet, CAPO3))
    [card] = cards(client, task)
    assert card["status"] == "executed" and "heard" not in card["result"]["scope"]
    assert "misheard" not in sheet_scope.saved_line([card])


@pytest.mark.parametrize(
    "text",
    [
        "ja mach das",
        f"{ASK} ja mach das",  # the voice hands a request on together with the yes to it
        f"{ASK}. Okay.",
        f"{ASK}. Mach das bitte.",
        f"{ASK} klar gerne",
        "Setz bei Hold den Kapo auf 2",  # misheard: no sheet of that name
        f"{TITLE} ist ein schönes Lied",
        f"Lösch das Sheet {TITLE}",
    ],
)
def test_a_spoken_line_that_is_no_plain_request_waits(client: TestClient, text: str) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    assert waits(client, spoken(client, sheet, text), sheet)


@pytest.mark.parametrize("origin", ["voice", None])
def test_taking_it_back_ends_the_wider_cases_too(client: TestClient, origin: str | None) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    client.post(f"{URL}/revoke", headers=AUTH)
    assert waits(client, spoken(client, sheet, ASK), sheet)


def test_another_persons_chat_is_no_request(client: TestClient) -> None:
    """The run's own user is asked for everywhere: a message of somebody else never counts."""
    sheet = run(client, _sheet, client)
    allow_wide(client)

    async def foreign() -> uuid.UUID:
        from topcoat_hub.models import User

        async with client.app.state.sessionmaker() as db:
            user = User(name="other", role="user")
            db.add(user)
            await db.flush()
            conv = Conversation(user_id=user.id, title="t")
            db.add(conv)
            await db.flush()
            db.add(Message(conversation_id=conv.id, user_id=user.id, role="user", content=ASK))
            await db.commit()
            return conv.id

    task = run(client, _task, client, client.portal.call(foreign), reads(sheet))
    finish(client, task, (sheet, CAPO))
    assert waits(client, task, sheet)


def test_every_wider_change_can_be_undone(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    text = run(client, _get, client, sheet).chordpro
    for change in (
        lambda: follow_up(client, sheet, [("user", f"Was steht in {TITLE}?")]),
        lambda: order(client, sheet),
        lambda: spoken(client, sheet, ASK),
    ):
        [card] = cards(client, change())
        out = card["result"]["output"]
        r = client.post(
            f"/api/sheets/{sheet}/history/{out['before']}/restore",
            json={"base_version": out["version"]},
            headers=AUTH,
        )
        assert r.status_code == 200 and run(client, _get, client, sheet).chordpro == text


def test_a_sheet_in_the_trash_is_not_changed(client: TestClient) -> None:
    sheet = run(client, _sheet, client)
    allow_wide(client)
    chat = run(client, _chat, client, ASK, origin="voice")
    task = run(client, _task, client, chat, reads(sheet))

    async def trash() -> None:
        async with client.app.state.sessionmaker() as db:
            await SheetStore(db, DEV_ADMIN_ID).delete(sheet)
            await db.commit()

    client.portal.call(trash)
    finish(client, task, (sheet, CAPO))
    assert not any(p["status"] == "executed" for p in cards(client, task))


@pytest.mark.parametrize("wide", [True, False])
def test_the_report_of_an_order_says_whether_its_change_is_saved(
    client: TestClient, wide: bool
) -> None:
    sheet = run(client, _sheet, client)
    if wide:
        allow_wide(client)
    task = order(client, sheet)

    async def report() -> str:
        sm = client.app.state.sessionmaker
        async with sm() as db:
            await db.execute(update(Order).values(report_when_done=True))
            await db.commit()
            node = await db.scalar(select(ProjectNode).where(ProjectNode.task_id == task))
        await secretary.answered(sm, DEV_ADMIN_ID, node, "accepted")
        async with sm() as db:
            text = await db.scalar(
                select(Message.content)
                .where(Message.role == "assistant")
                .order_by(Message.id.desc())
                .limit(1)
            )
        return str(text)

    said = client.portal.call(report)
    assert ("The change is saved" in said) is wide
    assert ("Nothing is changed yet" in said) is not wide
