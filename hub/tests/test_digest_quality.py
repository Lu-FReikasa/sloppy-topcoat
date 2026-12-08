"""The digest-quality check (scripts/dev/digest_quality.py, #832): its judge is plain code."""

import json
from typing import Any

from tests.test_live_scripts import load

dq = load("digest_quality")

CHAT = {
    "id": "c1",
    "rows": [
        {"id": 11, "role": "user", "content": "Der Backup-Job soll nachts um 3 Uhr laufen."},
        {"id": 12, "role": "assistant", "content": "Gut, ich plane den Backup-Job für 3 Uhr."},
        {"id": 13, "role": "user", "content": "Das Ziel des Backups ist noch offen."},
        {"id": 14, "role": "user", "content": "Plex läuft auf dem Unraid-Host im Container plex."},
    ],
}


def stmt(text: str, mid: int, quote: str, role: str = "user") -> dict[str, Any]:
    return {"text": text, "message_id": mid, "quote": quote, "role": role}


REF = [
    stmt("Backup-Job: läuft nachts um 3 Uhr", 11, "nachts um 3 Uhr laufen"),
    stmt("Backup-Ziel: noch offen", 13, "Ziel des Backups ist noch offen"),
    stmt("Plex: läuft im Container plex", 14, "im Container plex"),
]


def answer(statements: list[dict[str, Any]]) -> dict[str, Any]:
    return {"choices": [{"message": {"content": json.dumps({"statements": statements})}}]}


def fake_ask(by_model: dict[str, Any]) -> Any:
    def ask(path: str, body: dict[str, Any]) -> dict[str, Any]:
        assert path == "/v1/chat/completions"
        reply = by_model[body["model"]]
        if isinstance(reply, Exception):
            raise reply
        return reply

    return ask


def run_of(by_model: dict[str, Any], chats: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    models = list(by_model)
    return dq.run_models(
        chats or [CHAT], models[0], models[1:], fake_ask(by_model), log=lambda _: None
    )


def test_the_request_is_the_hubs_pass_one_with_ids_in_the_transcript() -> None:
    body = dq.digest_payload("small@node-amd", CHAT)
    assert body["model"] == "small@node-amd" and body["temperature"] == 0
    assert body["messages"][0]["content"] == dq.SUMMARY_SYSTEM
    assert "[13] user: Das Ziel des Backups ist noch offen." in body["messages"][1]["content"]


def test_the_same_statements_in_other_words_are_kept_and_nothing_is_invented() -> None:
    cand = [
        # same message, overlapping quote, other wording
        stmt("Sicherung: jede Nacht 3 Uhr", 11, "um 3 Uhr laufen"),
        # same key term, quote from another message that also holds it
        stmt("Backup-Ziel: nicht entschieden", 13, "noch offen"),
        stmt("Plex: Container plex auf dem Unraid-Host", 14, "auf dem Unraid-Host"),
    ]
    t = dq.score(run_of({"ref@a": answer(REF), "cand@b": answer(cand)}))["cand@b"]
    assert (t["reference"], t["kept"], t["dropped"], t["added"], t["invented"]) == (3, 3, 0, 0, 0)
    assert t["kept_rate"] == 1.0


def test_a_quote_the_chat_does_not_hold_is_invented_and_the_missing_statement_dropped() -> None:
    cand = [
        stmt("Backup-Job: läuft nachts um 3 Uhr", 11, "nachts um 3 Uhr laufen"),
        stmt("Backup-Ziel: ein NAS im Keller", 13, "Ziel ist das NAS im Keller"),  # not in 13
        stmt("Plex: läuft auf Windows", 99, "Plex läuft auf Windows"),  # no such message
        stmt("Backup-Plan: bestätigt", 12, "ich plane den Backup-Job", role="user"),  # role wrong
    ]
    t = dq.score(run_of({"ref@a": answer(REF), "cand@b": answer(cand)}))["cand@b"]
    assert (t["kept"], t["dropped"], t["invented"], t["statements"]) == (1, 2, 3, 4)
    assert t["invented_rate"] == 0.75
    assert t["invented_by"] == {
        "message_not_in_chat": 1,
        "quote_not_found": 1,
        "role_mismatch": 1,
    }


def test_a_verified_statement_the_reference_lacks_is_added_not_invented() -> None:
    cand = [*REF, stmt("Assistent: plant den Job", 12, "ich plane den Backup-Job", "assistant")]
    t = dq.score(run_of({"ref@a": answer(REF), "cand@b": answer(cand)}))["cand@b"]
    assert (t["kept"], t["added"], t["invented"]) == (3, 1, 0)


def test_matching_is_one_to_one() -> None:
    # two candidate statements on the same reference statement: one is kept, one is added
    cand = [REF[0], stmt("Backup-Job: 3 Uhr nachts", 11, "nachts um 3 Uhr")]
    j = dq.judge_chat(
        {"statements": [{**REF[0], "verified": True}]},
        {"statements": [{**c, "verified": True} for c in cand]},
    )
    assert (j["kept"], j["added"], j["dropped"]) == (1, 1, 0)


def test_unrelated_statements_do_not_match() -> None:
    a = {**stmt("Backup-Job: läuft nachts", 11, "nachts um 3 Uhr laufen"), "verified": True}
    b = {**stmt("Plex: läuft im Container", 14, "im Container plex"), "verified": True}
    assert dq.similarity(a, b) < dq.MATCH_MIN


def test_empty_and_failed_answers_are_counted_and_a_failed_reference_drops_the_chat() -> None:
    other = {**CHAT, "id": "c2"}
    run = run_of(
        {
            "ref@a": answer(REF),
            "empty@b": {"choices": [{"message": {"content": "no JSON"}}]},
            "gone@c": RuntimeError("node away"),
        },
        [CHAT],
    )
    totals = dq.score(run)
    assert totals["empty@b"]["empty"] == 1 and totals["empty@b"]["dropped"] == 3
    assert totals["gone@c"]["error"] == 1 and totals["gone@c"]["empty"] == 0
    assert "node away" in run["chats"][0]["answers"]["gone@c"]["error"]
    # the reference failed on a second chat: that chat counts for nobody
    run2 = run_of({"ref@a": RuntimeError("x"), "cand@b": answer(REF)}, [other])
    assert dq.score(run2)["cand@b"]["chats"] == 0
    assert any(line.startswith("left out: 1 chat") for line in dq.report_lines(run2))


def test_the_reference_scores_itself_fully_and_the_report_has_a_row_per_model() -> None:
    run = run_of({"ref@a": answer(REF), "cand@b": answer(REF[:1])})
    totals = dq.score(run)
    assert totals["ref@a"]["kept_rate"] == 1.0 and totals["cand@b"]["kept_rate"] == 0.33
    lines = dq.report_lines(run, details=True)
    assert lines[1].startswith("ref@a (reference)") and lines[2].startswith("cand@b")
    assert any(line.strip().startswith("dropped") and "Plex" in line for line in lines)
    # the run file is plain JSON: report can judge it again later
    assert dq.score(json.loads(json.dumps(run))) == totals


def test_export_skips_short_and_screen_read_chats_and_keeps_message_order() -> None:
    convs = [
        {"id": "a", "message_count": 4},
        {"id": "b", "message_count": 2},
        {"id": "c", "message_count": 5},
        {"id": "d", "message_count": 4},
    ]
    msgs = [
        {"id": i, "role": "user", "content": f"m{i}", "screen_read": False} for i in (4, 1, 3, 2)
    ]
    details = {
        "/api/conversations/a": {"messages": msgs},
        "/api/conversations/c": {"messages": [*msgs, {**msgs[0], "id": 9, "screen_read": True}]},
        "/api/conversations/d": {"messages": msgs},
    }
    seen: list[str] = []

    def get(path: str) -> Any:
        seen.append(path)
        return convs if path == "/api/conversations" else details[path]

    out = dq.export_chats(get, limit=1)
    assert [c["id"] for c in out] == ["a"]
    assert [r["id"] for r in out[0]["rows"]] == [1, 2, 3, 4]
    assert set(out[0]["rows"][0]) == {"id", "role", "content"}
    assert "/api/conversations/b" not in seen and "/api/conversations/d" not in seen
    assert [c["id"] for c in dq.export_chats(get, limit=5)] == ["a", "d"]


def test_each_model_is_asked_once_and_the_run_is_saved_after_every_chat() -> None:
    asked: list[str] = []
    saved: list[int] = []

    def ask(path: str, body: dict[str, Any]) -> dict[str, Any]:
        asked.append(body["model"])
        return answer(REF)

    second = {**CHAT, "id": "c2"}
    run = dq.run_models(
        [CHAT, second],
        "big@a",
        ["small@b", "big@a", "small@b"],
        ask,
        log=lambda _: None,
        save=lambda r: saved.append(len(r["chats"])),
    )
    assert run["models"] == ["big@a", "small@b"]
    assert asked == ["big@a", "small@b"] * 2
    # a run that breaks off after the first chat still has that chat on disk
    assert saved == [1, 2]
