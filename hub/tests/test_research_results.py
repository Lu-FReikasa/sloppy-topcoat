"""The result of a research a person started is found, told and answered from (live 2026-12-23): the
Ablage hid it as a program's own work, nobody said it was done, and the question where it is became
a second research."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL, alembic_config
from tests.test_chat_tools import ask_with, world  # noqa: F401
from tests.users import make_user
from topcoat_hub import research_notice, research_recall, secretary
from topcoat_hub.blocks.service import LiveBlockRun
from topcoat_hub.inbox import InboxStore
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask
from topcoat_hub.report_store import ReportStore

SAID = (
    "Ich habe gerade eben eine Recherche gestartet zu Gulasch Rezepten, aber ich kann das Ergebnis "
    "nicht sehen, kannst du es sehen?"
)
TITLE = "Zutatenliste und Einkaufsplan für Gulasch für 20 Personen"
QUESTION = "Ich suche nach Rezepten für Gulasch und schätze die Mengen für 20 Personen."
NOW = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)


def _c(rid: str, title: str, question: str = "", hours: float = 1) -> research_recall.Candidate:
    return research_recall.Candidate(rid, title, question, NOW - timedelta(hours=hours))


async def _file(client: TestClient, user_id: uuid.UUID = DEV_ADMIN_ID, **fields: Any) -> uuid.UUID:
    async with client.app.state.sessionmaker() as db:
        report = await ReportStore(db, user_id).create(
            title=fields.pop("title", TITLE),
            question=QUESTION,
            language="de",
            depth="thorough",
            body="# Bericht\n\nRechne mit 5 kg Rindfleisch.",
            meta={},
            **fields,
        )
        await db.commit()
        return report.id


# --- which report is meant -----------------------------------------------------------------------


def test_the_sentence_that_started_a_second_research_finds_the_report() -> None:
    assert research_recall.refers_back(SAID)
    found = research_recall.asked_for(SAID, [_c("a", "Zigbee"), _c("b", TITLE, QUESTION)], NOW)
    assert found is not None and found.id == "b"


@pytest.mark.parametrize(
    "text_",
    [
        "Zeig mir das Ergebnis der Recherche",
        "Ist meine Recherche fertig?",
        "Ist die Recherche fertig?",
        "Was hat die Recherche ergeben?",
        "What are the results of the research?",
        # each of these named a "topic" ("weit", "yet") and started a second research
        "Was ist bei meiner Recherche rausgekommen?",
        "Was kam bei der Recherche raus?",
        "Wie weit ist die Recherche?",
        "Wann ist die Recherche fertig?",
        "Ist die Recherche schon durch?",
        "Is my research finished yet?",
        "How far is the research?",
        "Where is the report of my research?",
        "What came out of my research?",
        "Läuft die Recherche noch?",
        "Ist die Recherche abgeschlossen?",
        "Warum ist meine Recherche fehlgeschlagen?",
        "Was ist mit meiner Recherche passiert?",
        "Is the research still running?",
        "Is my research ready?",
        "Why did my research fail?",
        "Did the research work?",
        "Any news on my research?",
    ],
)
def test_a_question_without_a_topic_means_the_newest_fresh_one(text_: str) -> None:
    assert research_recall.refers_back(text_)
    reports = [_c("old", "Zigbee", hours=5), _c("new", TITLE, hours=1)]
    found = research_recall.asked_for(text_, reports, NOW)
    assert found is not None and found.id == "new"
    # nothing of the last day: it is not guessed
    assert research_recall.asked_for(text_, [_c("x", TITLE, hours=30)], NOW) is None


@pytest.mark.parametrize(
    "text_",
    [
        # a report to be made, or about something else: no research of the library
        "Give me a status report",
        "Can I get a status report on the backups?",
        "What is the status of the backup report?",
        "Gib mir den Status der Server als Bericht",
        "Zeig mir den Stand der Backups als Bericht",
        "Wann startet eine Recherche automatisch?",
        "Was ist der Stand der Forschung?",
    ],
)
def test_an_ask_for_the_status_of_something_else_is_no_question_for_a_research(text_: str) -> None:
    assert not research_recall.refers_back(text_)


def test_a_word_about_the_state_stays_a_topic_where_it_is_one() -> None:
    reports = [_c("run", "Running shoes for beginners"), _c("new", TITLE, hours=0.1)]
    found = research_recall.asked_for("What did my research on running say?", reports, NOW)
    assert found is not None and found.id == "run"


def test_the_block_is_cut_to_its_room_and_a_voice_hears_no_link() -> None:
    said = research_recall.report_block("T", "1-2", "heute", "x" * 5000, 2000, spoken=True)
    assert "#/library" not in said and len(said) < 2100 and "[cut here]" in said
    shown = research_recall.report_block("T [1]", "1-2", "heute", "kurz", 2000)
    assert "[T (1)](#/library/report%3A1-2)" in shown and "kurz" in shown
    assert "xxx" not in research_recall.report_block("T", "1", "heute", "x" * 5000, 100)


# --- the Ablage ----------------------------------------------------------------------------------


def test_what_a_person_asked_for_is_not_hidden_as_a_programs_own_work(client: TestClient) -> None:
    async def block_task() -> uuid.UUID:
        async with client.app.state.sessionmaker() as db:
            task = AgentTask(
                user_id=DEV_ADMIN_ID, prompt="x", title="x", origin="block", application="research"
            )
            db.add(task)
            await db.commit()
            return task.id

    tasks = [client.portal.call(block_task), client.portal.call(block_task)]
    asked = client.portal.call(lambda: _file(client, asked=True, task_id=tasks[0]))
    own = client.portal.call(lambda: _file(client, task_id=tasks[1]))
    pooled = client.portal.call(lambda: _file(client, asked=True))
    listed = {
        r["id"]: r["auto"] for r in client.get("/api/reports", headers=AUTH).json()["reports"]
    }
    assert listed == {str(asked): False, str(own): True, str(pooled): False}


def test_the_migration_shows_the_researches_that_are_there(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    ids = {k: (uuid.uuid4(), uuid.uuid4()) for k in ("block", "tasks")}
    command.downgrade(cfg, "ui10_seven_areas")
    try:
        with engine.begin() as conn:
            for origin, (task, report) in ids.items():
                conn.execute(
                    text(
                        "INSERT INTO agent_tasks (id, user_id, prompt, title, via, origin, status,"
                        " step_count, tool_calls, runs) VALUES"
                        " (:t, :u, 'p', 't', 'gui', :o, 'done', 0, 0, 0)"
                    ),
                    {"t": task, "u": DEV_ADMIN_ID, "o": origin},
                )
                conn.execute(
                    text(
                        "INSERT INTO reports (id, user_id, application, title, current_version,"
                        " task_id) VALUES (:r, :u, 'research', 't', 1, :t)"
                    ),
                    {"r": report, "u": DEV_ADMIN_ID, "t": task},
                )
        command.upgrade(cfg, "rp10_reports_asked")
        with engine.connect() as conn:
            asked = {
                o: conn.scalar(text("SELECT asked FROM reports WHERE id = :r"), {"r": r})
                for o, (_, r) in ids.items()
            }
        assert asked == {"block": True, "tasks": False}
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            for task, report in ids.values():
                conn.execute(text("DELETE FROM reports WHERE id = :r"), {"r": report})
                conn.execute(text("DELETE FROM agent_tasks WHERE id = :t"), {"t": task})
        engine.dispose()


# --- the notice ----------------------------------------------------------------------------------


def _run(status: str, filed: list[str] | None = None, error: str | None = None) -> LiveBlockRun:
    result = SimpleNamespace(status=status, filed=filed or [], error=error, reason=None)
    engine: Any = SimpleNamespace(result=result, ports=SimpleNamespace(report_id=None))
    return LiveBlockRun(uuid.uuid4(), DEV_ADMIN_ID, {}, engine, inputs={"question": QUESTION})


def _tell(client: TestClient, run: LiveBlockRun, user_id: uuid.UUID = DEV_ADMIN_ID) -> list[Any]:
    async def go() -> list[Any]:
        run.task = asyncio.ensure_future(asyncio.sleep(0))
        state = client.app.state
        await research_notice.tell(state.sessionmaker, state.bus, user_id, run)
        async with state.sessionmaker() as db:
            return [(i.kind, i.title, i.ref) for i in await InboxStore(db, user_id).open_items()]

    return client.portal.call(go)  # type: ignore[no-any-return]


def test_a_finished_research_is_told_and_opening_the_report_settles_it(client: TestClient) -> None:
    rid = client.portal.call(lambda: _file(client, asked=True))
    ((kind, title, ref),) = _tell(client, _run("ok", [str(rid)]))
    assert (kind, title) == ("research_done", TITLE)
    assert ref["module"] == "page.document" and ref["props"]["id"] == str(rid)
    done = client.get("/api/overview", headers={**AUTH, "Accept-Language": "de"}).json()["done"]
    assert len(done) == 1 and TITLE in done[0]["title"]
    assert client.post(f"/api/reports/{rid}/read", headers=AUTH).status_code == 204
    assert client.get("/api/overview", headers=AUTH).json()["done"] == []


def test_a_failed_research_says_why_and_a_stopped_one_says_nothing(client: TestClient) -> None:
    stopped = _run("stopped")
    stopped.stopped = True
    assert _tell(client, stopped) == []
    ((kind, title, ref),) = _tell(client, _run("failed", error="no model"))
    assert (kind, title) == ("research_failed", QUESTION) and ref["module"] == "page.research"


def test_a_report_of_another_person_is_told_to_nobody(client: TestClient, clean_db: str) -> None:
    other, _ = make_user(clean_db, "user-b")
    rid = client.portal.call(lambda: _file(client, other, asked=True))
    assert _tell(client, _run("ok", [str(rid)])) == []


def test_a_research_from_the_page_is_asked_for_and_watched(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    watched: list[Any] = []
    blocks = client.app.state.blocks
    real = blocks.start_function

    async def start(*args: Any, **kw: Any) -> Any:
        seen.update(kw)
        return await real(*args, **kw)

    monkeypatch.setattr(blocks, "start_function", start)
    monkeypatch.setattr(research_notice, "watch", lambda *a: watched.append(a[-1]))
    question = "Fasse https://example.org/gulasch zusammen"
    r = client.post("/api/research/runs", headers=AUTH, json={"question": question})
    assert r.status_code == 202, r.text
    assert seen == {"person_text": question, "asked": True}
    assert [str(w.run_id) for w in watched] == [r.json()["id"]]
    assert watched[0].engine.ports.asked is True


# --- the chat ------------------------------------------------------------------------------------


def _no_route(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    asked: list[Any] = []

    async def route(*args: Any, **_: Any) -> Any:
        asked.append(args)
        return secretary.Route("hand_on", "research", "Gulasch-Rezepte ansehen")

    monkeypatch.setattr(secretary, "route", route)
    return asked


def test_in_chat_the_question_for_the_result_is_answered_from_the_report(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.app.state.settings.secretary_routing = True
    routed = _no_route(monkeypatch)
    rid = client.portal.call(lambda: _file(client, asked=True))
    _, _, node = world
    prompts: list[str] = []

    def answer(req: Any) -> str:
        prompts.append(str(req))
        return "Ja, rechne mit 5 kg Rindfleisch."

    node.stream_text_fn = answer
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()["id"]
    ask_with(client, conv, SAID, "auto")
    assert routed == []  # no order, so no second research
    assert any("5 kg Rindfleisch" in p and f"report%3A{rid}" in p for p in prompts)
    # a question about something else goes the usual way
    ask_with(client, conv, "Recherchiere bitte, welcher NAS am leisesten ist.", "auto")
    assert len(routed) == 1


def _held(status: str, question: str = QUESTION, **result: Any) -> Any:
    """A run as the block service holds it."""
    return SimpleNamespace(
        run_id=uuid.uuid4(),
        finished=status != "running",
        inputs={"question": question},
        program={"stack": [{}, {}]},
        engine=SimpleNamespace(ports=SimpleNamespace(screen_read=False)),
        result=SimpleNamespace(
            **{"status": status, "steps": [], "filed": [], "error": None, "reason": None}
            | {"finished": None}
            | result
        ),
    )


def _block(client: TestClient, said: str, conv: uuid.UUID | None = None, msg: int | None = None):  # type: ignore[no-untyped-def]
    from topcoat_hub.chat_engine.answer import _report_block

    turn: Any = SimpleNamespace(
        application="chat",
        continues=None,
        from_hub=False,
        last_user_text=said,
        language="de",
        spoken=False,
        conversation_id=conv,
        message_id=msg,
    )
    request: Any = SimpleNamespace(app=client.app)
    user: Any = SimpleNamespace(uuid=DEV_ADMIN_ID, role="admin")
    return client.portal.call(lambda: _report_block(request, user, turn, 4000))


def test_a_running_research_is_told_as_running(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.blocks, "runs_of", lambda *_: [_held("running")])
    block = _block(client, SAID)
    assert "still running" in block and "0 von 2" in block
    assert _block(client, "Füge meine Recherche zu Gulasch Rezepten in meine Akte ein") == ""


def test_a_failed_research_is_told_as_failed_and_not_as_another_report(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.portal.call(lambda: _file(client, asked=True))
    failed = _held("failed", "Welcher Router kann Wi-Fi 7?", error="no model")
    monkeypatch.setattr(client.app.state.blocks, "runs_of", lambda *_: [failed])
    block = _block(client, "Ist meine Recherche fertig?")
    assert "failed" in block and "no model" in block and "Rindfleisch" not in block
    assert "no model" in _block(client, "Why did my research fail?")
    # its topic named: the report that fits; a failed try of the same topic does not hide it
    failed.inputs["question"] = QUESTION
    assert "Rindfleisch" in _block(client, SAID)


@pytest.mark.parametrize("source", ["report", "running"])
def test_an_answer_from_screen_text_carries_the_mark_on(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    from topcoat_hub import screen_reads
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.chat_store import ChatStore

    sm = client.app.state.sessionmaker

    async def prepare() -> tuple[uuid.UUID, int, uuid.UUID]:
        async with sm() as db:
            task = await AgentStore(db, DEV_ADMIN_ID).create_task(
                "p", None, "gui", origin="block", scope={screen_reads.SCOPE_KEY: True}
            )
            chats = ChatStore(db, DEV_ADMIN_ID)
            conv = await chats.create_conversation("c")
            answer = await chats.add_message(conv.id, "assistant", "", status="running")
            await db.commit()
            return conv.id, answer.id, task.id

    async def marked(conv: uuid.UUID) -> bool:
        async with sm() as db:
            return await screen_reads.conversation_marked(db, DEV_ADMIN_ID, conv)

    conv, msg, task = client.portal.call(prepare)
    if source == "report":
        client.portal.call(lambda: _file(client, asked=True, task_id=task))
    else:
        run = _held("running")
        run.engine.ports.screen_read = True
        monkeypatch.setattr(client.app.state.blocks, "runs_of", lambda *_: [run])
    assert not client.portal.call(marked, conv)
    assert _block(client, SAID, conv, msg)
    assert client.portal.call(marked, conv)


def test_a_check_the_person_switched_on_is_not_replaced_by_the_report(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.app.state.settings.secretary_routing = True
    routed = _no_route(monkeypatch)
    client.portal.call(lambda: _file(client, asked=True))
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()["id"]
    ask_with(client, conv, SAID, "on")
    assert len(routed) == 1


def test_a_deleted_report_leaves_no_notice_behind(client: TestClient) -> None:
    rid = client.portal.call(lambda: _file(client, asked=True))
    assert len(_tell(client, _run("ok", [str(rid)]))) == 1
    assert client.delete(f"/api/reports/{rid}", headers=AUTH).status_code == 204
    assert client.get("/api/overview", headers=AUTH).json()["done"] == []
