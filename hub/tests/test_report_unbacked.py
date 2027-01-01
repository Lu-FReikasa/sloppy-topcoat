"""A report loses the sentences whose literal parts are not in the cited source, and the chat says
so (chat review, 2026-12-29: the check only named them in the limits box)."""

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import TEST_DB_URL
from tests.test_report_doc import data
from tests.test_secretary import FINDINGS_SUMMARY, _answer, _hand_on, _messages
from tests.users import make_user
from topcoat_hub import report_service, secretary
from topcoat_hub.citation_check import sentences, unbacked
from topcoat_hub.models import DEV_ADMIN_ID, AgentEvidence, User
from topcoat_hub.report_doc import build_document, without_unbacked
from topcoat_hub.report_store import ReportStore


def _built(*chapters: str, **over):
    named = [(f"Kapitel {n}", text) for n, text in enumerate(chapters, 1)]
    return build_document(
        data(
            sections=[("Vorwort", "Der Bericht."), *named],
            claims=[],
            failed=[],
            stop_reason=None,
            **over,
        )
    )


def _chapter(body: str, number: int = 1) -> str:
    part = body[body.index(f"## {number}. Kapitel {number}") :]
    return part[part.index("\n") : part.find("\n## ", 3)].strip()


def test_only_the_flagged_sentence_goes_and_the_text_keeps_its_shape() -> None:
    body, meta = _built(
        "Der erste Absatz bleibt [E2]. Es begann 2014 [E2]. Er kam 2010 [E2].\n\n"
        "### Unterkapitel\n\n"
        "- Start 2014 [E2].\n"
        "- Start 2010 [E2].\n\n"
        "Schluss."
    )
    assert _chapter(body) == (
        "Der erste Absatz bleibt [1]. Er kam 2010 [1].\n\n"
        "### Unterkapitel\n\n"
        "- Start 2010 [1].\n\n"
        "Schluss."
    )
    assert meta["citations_not_in_source"] == 2
    box = body[body.index("### Grenzen dieser Recherche") : body.index("## 1. Kapitel 1")]
    assert "Nicht in der zitierten Quelle: Es begann 2014 [1]." in box
    assert "Nicht in der zitierten Quelle: Start 2014 [1]." in box


def test_a_long_sentence_goes_whole() -> None:
    long = "Es begann 2014 " + "und lief immer weiter " * 30 + "bis zum Ende [E2]."
    body, _ = _built(f"Davor. {long} Danach.")
    assert _chapter(body) == "Davor. Danach."


def test_an_emptied_chapter_says_why_and_the_source_takes_no_number() -> None:
    body, meta = _built("Es begann 2014 [E2].", "systemd ist eine Suite [E1].")
    assert _chapter(body) == "Kein Satz dieses Abschnitts stand in seiner zitierten Quelle."
    assert _chapter(body, 2) == "systemd ist eine Suite [1]."
    assert "Nicht in der zitierten Quelle: Es begann 2014." in body
    assert "wikipedia.org" not in body  # E2 is cited by nothing that stayed
    assert meta["citations_not_in_source"] == 1


@pytest.mark.parametrize(
    "line",
    [
        "Version 2.5 und config.yaml stehen dort [E1].",
        "Das gilt z. B. für Linux, e.g. hier, am 5. Mai [E1].",
        "Ein Satz. [E1] Noch einer! Und? Ja.",
    ],
)
def test_sentences_put_together_are_the_line(line: str) -> None:
    assert "".join(sentences(line)) == line


def test_a_dot_inside_a_sentence_does_not_cut_it() -> None:
    assert len(sentences("Die Datei config.yaml hat z. B. 42 Zeilen am 5. Mai [E1].")) == 1
    assert sentences("Erstens 2014. [E2] Zweitens.") == ["Erstens 2014. [E2]", " Zweitens."]
    assert sentences("Es sind 42. Dann mehr.") == ["Es sind 42.", " Dann mehr."]
    # the path is backed, so the sentence is: it was flagged while the dot cut the path off
    assert unbacked("Die Datei config.yaml hat 42 Zeilen [E1].", {"E1": "config.yaml"}) == []


async def _report(client: TestClient, task_id: uuid.UUID, count: int, user=DEV_ADMIN_ID) -> None:
    async with client.app.state.sessionmaker() as db:
        await ReportStore(db, user).create(
            title="T",
            question="Q",
            language="de",
            depth="thorough",
            body="B",
            meta={"citations_not_in_source": count},
            task_id=task_id,
        )
        await db.commit()


async def _said(client: TestClient, conv: uuid.UUID) -> list[str]:
    return [m.content for m in await _messages(client, conv)]


async def test_the_answer_in_the_chat_says_that_a_sentence_was_removed(client: TestClient) -> None:
    handed, fake, conv = await _hand_on(client)
    await _report(client, handed.message.task_id, 1)
    await _answer(client, handed, fake)
    (said,) = await _said(client, conv)
    assert "1 sentence removed because it was not found in its cited source" in said
    assert "has not been checked" in said


async def test_a_result_sent_before_the_report_is_followed_by_the_note(
    client: TestClient,
) -> None:
    async with client.app.state.sessionmaker() as db:
        (await db.get(User, DEV_ADMIN_ID)).language = "de"
        await db.commit()
    handed, fake, conv = await _hand_on(client)
    await _answer(client, handed, fake)
    assert "entfernt" not in (await _said(client, conv))[0]
    await _report(client, handed.message.task_id, 2)
    await secretary.report_filed(
        client.app.state.sessionmaker, DEV_ADMIN_ID, handed.message.task_id
    )
    said = await _said(client, conv)
    assert len(said) == 2
    assert "2 Sätze entfernt, weil sie nicht in ihren zitierten Quellen standen" in said[1]


@pytest.mark.parametrize(
    "count, mine, asked", [(0, True, True), (3, False, True), (3, True, False)]
)
async def test_no_note_without_a_loss_of_the_own_report_or_an_order_to_tell(
    client: TestClient, count: int, mine: bool, asked: bool
) -> None:
    handed, fake, conv = await _hand_on(client, report=asked)
    await _answer(client, handed, fake)
    told = len(await _said(client, conv))
    owner = DEV_ADMIN_ID if mine else make_user(TEST_DB_URL, "other")[0]
    await _report(client, handed.message.task_id, count, owner)
    await secretary.report_filed(
        client.app.state.sessionmaker, DEV_ADMIN_ID, handed.message.task_id
    )
    assert len(await _said(client, conv)) == told


def _model(claim: str, quote: str) -> Any:
    """Answers the one question after a result: which statements a source contradicts."""
    said = {"conflicts": [{"claim": claim, "source": "S1", "quote": quote}]}

    async def ask(*_: Any) -> str:
        return json.dumps(said)

    return ask


async def test_a_result_the_chat_was_told_is_held_against_what_the_run_read(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    handed, fake, conv = await _hand_on(client)
    await _answer(client, handed, fake)
    claim = FINDINGS_SUMMARY.split(".")[0]
    quote = f"Das Gegenteil von {claim} steht auf dieser Seite."
    task_id = handed.message.task_id
    await _report(client, task_id, 0)
    async with client.app.state.sessionmaker() as db:
        db.add(
            AgentEvidence(
                task_id=task_id,
                user_id=DEV_ADMIN_ID,
                ref="E1",
                tag="live",
                source={"capability": "web.fetch", "input": {"url": "https://example.org/a"}},
                excerpt=quote,
            )
        )
        await db.commit()

    async def models(*_: Any) -> list[dict[str, Any]]:
        return [{"model": "m"}]

    monkeypatch.setattr(report_service, "_models", models)
    await secretary.report_filed(
        client.app.state.sessionmaker, DEV_ADMIN_ID, task_id, _model(claim, quote)
    )
    said = await _said(client, conv)
    assert len(said) == 2 and quote in said[1] and "https://example.org/a" in said[1]


def test_the_chat_loses_the_sentences_the_report_loses() -> None:
    rows = [SimpleNamespace(ref="E1", excerpt="Es begann 2010.")]
    said = "Es begann 2014 [E1]. Er kam 2010 [E1]."
    assert without_unbacked(said, rows) == "Er kam 2010 [E1]."
