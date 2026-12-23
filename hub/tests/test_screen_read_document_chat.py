"""A conversation started at the window of a document of the Ablage carries the screen-read mark of
that document (D131): its text goes into the prompt."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_agent import finish, use, wait_for
from tests.test_screen_read_results import OTHER, _call, _report
from tests.test_screen_read_texts import _task
from tests.test_screen_reads import _start, a_screen_node
from topcoat_hub import screen_reads
from topcoat_hub.artifact_store import ArtifactStore
from topcoat_hub.models import DEV_ADMIN_ID, AgentTask, Conversation, Report
from topcoat_hub.report_store import ReportStore


def _document(client: TestClient, kind: str, *, marked: bool) -> uuid.UUID:
    task = _task(client, marked=marked)
    if kind == "report":
        return _report(client, task_id=task)

    async def work(db: Any) -> uuid.UUID:
        return (await ArtifactStore(db, DEV_ADMIN_ID).put_report(task, "Note", "Text")).id

    return _call(client, work)


def _window(kind: str, document: uuid.UUID) -> dict[str, Any]:
    return {"module": "page.document", "props": {"kind": kind, "id": str(document)}, "title": "T"}


def _open(client: TestClient, context: dict[str, Any]) -> uuid.UUID:
    r = client.post("/api/conversations", headers=AUTH, json={"title": "t", "context": context})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _marked(client: TestClient, conv: uuid.UUID, user_id: uuid.UUID = DEV_ADMIN_ID) -> bool:
    async def work(db: Any) -> bool:
        return await screen_reads.conversation_marked(db, user_id, conv)

    return _call(client, work)


@pytest.mark.parametrize("kind", ["report", "artifact"])
def test_a_chat_at_a_document_has_the_mark_of_the_document(
    client: TestClient, connect, kind: str
) -> None:
    a_screen_node(client, connect)
    for marked in (True, False):
        conv = _open(client, _window(kind, _document(client, kind, marked=marked)))
        assert _marked(client, conv) is marked
        assert not _marked(client, conv, OTHER)
        # and so does the task a turn of it starts
        use(client, finish("Done."))
        task = uuid.UUID(wait_for(client, _start(client, conversation_id=conv), "done")["id"])

        async def scope(db: Any, task: uuid.UUID = task) -> dict[str, Any]:
            return (await db.get(AgentTask, task)).scope or {}

        assert bool(_call(client, scope).get(screen_reads.SCOPE_KEY)) is marked


def test_the_chat_keeps_the_mark_when_the_document_is_deleted(client: TestClient) -> None:
    report = _document(client, "report", marked=True)
    conv = _open(client, _window("report", report))

    async def delete(db: Any) -> None:
        await ReportStore(db, DEV_ADMIN_ID).delete(report)

    _call(client, delete)
    assert _marked(client, conv)


def test_a_document_that_is_marked_later_marks_the_chats_opened_before(client: TestClient) -> None:
    report = _document(client, "report", marked=False)
    conv = _open(client, _window("report", report))
    assert not _marked(client, conv)

    async def revise(db: Any) -> None:
        await ReportStore(db, DEV_ADMIN_ID).add_version(
            report, body="# B\n", meta={screen_reads.SCOPE_KEY: True}
        )

    _call(client, revise)
    assert _marked(client, conv)


def test_a_turn_keeps_the_mark_the_document_got_after_the_start(client: TestClient) -> None:
    """The document's text goes into the prompt of every turn, not only of the first."""
    from topcoat_hub.chat_engine import answer

    def turn(conv: uuid.UUID, context: dict[str, Any]) -> str:
        request: Any = SimpleNamespace(app=client.app)
        user: Any = SimpleNamespace(uuid=DEV_ADMIN_ID, role="admin")
        asked: Any = SimpleNamespace(
            conversation_id=conv, continues=None, history=[], application="chat", context=context
        )
        return client.portal.call(answer._brief_block, request, user, asked)

    async def revise_marked(db: Any) -> None:
        await ReportStore(db, DEV_ADMIN_ID).add_version(
            report, body="# Later text\n", meta={screen_reads.SCOPE_KEY: True}
        )

    async def delete(db: Any) -> None:
        await ReportStore(db, DEV_ADMIN_ID).delete(report)

    report = _document(client, "report", marked=False)
    context = _window("report", report)
    before, after = _open(client, context), _open(client, context)
    turn(before, context)
    _call(client, revise_marked)
    assert "# Later text" in turn(after, context)
    _call(client, delete)
    assert _marked(client, after)
    assert not _marked(client, before)  # it never had the marked text


def test_the_conversation_a_document_was_asked_from_counts(client: TestClient) -> None:
    source = _open(client, _window("report", _document(client, "report", marked=True)))
    conv = _open(client, _window("report", _report(client, conversation_id=source)))
    assert _marked(client, conv)


def test_two_chats_that_point_at_each_others_reports_end(client: TestClient) -> None:
    first = _open(client, {"module": "page.home"})
    second = _open(client, _window("report", _report(client, conversation_id=first)))
    back = _report(client, conversation_id=second)

    async def close(db: Any) -> None:
        (await db.get(Conversation, first)).context = _window("report", back)

    _call(client, close)
    assert not _marked(client, first) and not _marked(client, second)

    async def report(db: Any) -> bool:
        return await screen_reads.report_marked(db, DEV_ADMIN_ID, await db.get(Report, back))

    assert not _call(client, report)


def test_another_view_or_a_broken_id_marks_nothing(client: TestClient) -> None:
    marked = _document(client, "report", marked=True)
    for context in (
        {**_window("report", marked), "module": "page.wiki"},
        {"module": "page.document", "props": {"kind": "report", "id": "no id"}},
        {"module": "page.document"},
    ):
        assert not _marked(client, _open(client, context))
