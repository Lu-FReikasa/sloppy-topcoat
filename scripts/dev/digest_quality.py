#!/usr/bin/env python3
"""Measure a candidate model's chat digests against a reference model on the same conversations (#832).

The chat digest's pass 1 (``hub/src/topcoat_hub/chat_digest.py``) is written by the model of the
``background`` row. Before a smaller model takes that row, this script asks the reference model and
each candidate for the digest of the same stored conversations, with the hub's own prompt, and judges
the statements by rules, without a model:

* **invented**: a candidate statement the hub would not verify (``verify_citations``: message not in
  the chat, quote not found in it, wrong role, too short a quote);
* **kept**: a verified candidate statement that matches a verified reference statement (one to one);
* **dropped**: a verified reference statement that no candidate statement matches;
* **added**: verified candidate statements beyond the reference (not wrong, only not in it).

Runs on the hub host, from ``hub/`` (it imports the hub package so that the prompt and the checks
cannot drift from what the hub does):

    cd hub
    uv run python ../scripts/dev/digest_quality.py export /tmp/chats.json --limit 20
    uv run python ../scripts/dev/digest_quality.py run /tmp/chats.json /tmp/run.json \\
        REF_MODEL@NODE CANDIDATE@NODE [CANDIDATE@NODE ...]
    uv run python ../scripts/dev/digest_quality.py report /tmp/run.json [--details]

``export`` reads the token user's conversations through the hub API (the newest first, those with at
least ``--min-messages`` messages, never one with a screen-read message: D131, such chats get no
digest) and writes them to a file. That file holds chat text: keep it on the hub host, never commit
it. ``run`` sends one request per conversation and model through ``/v1`` and writes no chat, note
or digest row. ``report`` judges a run file again (after a change of the rules, no model needed).

Token and address as in ``hubapi.py`` (TOPCOAT_ENV_FILE, TOPCOAT_HUB_URL); the token is never printed.
"""

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from topcoat_hub.chat_digest import (
    SUMMARY_SYSTEM,
    _norm,
    parse_statements,
    transcript_with_ids,
    verify_citations,
)
from topcoat_hub.memory import _answer_text

MIN_MESSAGES = 4  # the hub's chat_digest_min_messages
MATCH_MIN = 0.4  # a pair scores at least this to count as the same statement
KEY_MAX = 60  # a key term is the text before a colon within this many characters
_WORD = re.compile(r"[^\W_]{4,}")


# --- the judge (plain code: the same run gives the same score) ------------------------------------


def _key(text: str) -> str | None:
    head, sep, _ = text.partition(":")
    if not sep or len(head) > KEY_MAX:
        return None
    return " ".join(re.findall(r"[^\W_]+", head.casefold())) or None


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _quotes_overlap(a: str, b: str) -> bool:
    qa, qb = _norm(a), _norm(b)
    return bool(qa and qb) and (qa in qb or qb in qa or _jaccard(_words(qa), _words(qb)) >= 0.5)


def similarity(ref: dict[str, Any], cand: dict[str, Any]) -> float:
    """How surely two verified statements say the same: 0 to 1. The same message with overlapping
    quotes, or the same key term ("Backup-Job: ..."), is the same statement; otherwise the share of
    content words both texts have."""
    words = _jaccard(_words(ref["text"]), _words(cand["text"]))
    if ref.get("message_id") == cand.get("message_id") and _quotes_overlap(
        ref.get("quote", ""), cand.get("quote", "")
    ):
        return 0.8 + 0.2 * words
    key = _key(ref["text"])
    if key is not None and key == _key(cand["text"]):
        return 0.7 + 0.2 * words
    return words


def match(refs: list[dict[str, Any]], cands: list[dict[str, Any]]) -> list[tuple[int, int, float]]:
    """One-to-one pairs (reference index, candidate index, score), the surest first."""
    pairs = sorted(
        ((similarity(r, c), i, j) for i, r in enumerate(refs) for j, c in enumerate(cands)),
        key=lambda p: (-p[0], p[1], p[2]),
    )
    used_r: set[int] = set()
    used_c: set[int] = set()
    out: list[tuple[int, int, float]] = []
    for score, i, j in pairs:
        if score < MATCH_MIN or i in used_r or j in used_c:
            continue
        used_r.add(i)
        used_c.add(j)
        out.append((i, j, round(score, 2)))
    return sorted(out)


def judge_chat(ref: dict[str, Any], cand: dict[str, Any]) -> dict[str, Any]:
    """Counts for one conversation: the reference's and the candidate's checked statements."""
    refs = [s for s in ref.get("statements") or [] if s.get("verified")]
    cands = [s for s in cand.get("statements") or [] if s.get("verified")]
    pairs = match(refs, cands)
    return {
        "reference": len(refs),
        "kept": len(pairs),
        "dropped": len(refs) - len(pairs),
        "added": len(cands) - len(pairs),
        "invented": sum(1 for s in cand.get("statements") or [] if not s.get("verified")),
        # why the hub would not verify them: quote_not_found is made up, role_mismatch a right
        # quote given to the wrong speaker (both are lost to the digest all the same)
        "invented_by": dict(
            Counter(
                s.get("note") or "?" for s in cand.get("statements") or [] if not s.get("verified")
            )
        ),
        "statements": len(cand.get("statements") or []),
        "secret": cand.get("secret", 0),
        "empty": not cand.get("statements") and not cand.get("error"),
        "error": bool(cand.get("error")),
        "pairs": pairs,
    }


def score(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per model: the sums over all conversations and the rates. The reference is scored against
    itself only for its own invented and empty counts (kept is then all its statements)."""
    reference = run["reference"]
    totals: dict[str, dict[str, Any]] = {}
    for model in run["models"]:
        t = dict.fromkeys(
            (
                "chats",
                "reference",
                "kept",
                "dropped",
                "added",
                "invented",
                "statements",
                "secret",
                "empty",
                "error",
            ),
            0,
        )
        seconds: list[float] = []
        invented_by: dict[str, int] = {}
        for chat in run["chats"]:
            answers = chat["answers"]
            if model not in answers or reference not in answers:
                continue
            if answers[reference].get("error"):
                continue  # no reference to compare with: the chat does not count for anybody
            j = judge_chat(answers[reference], answers[model])
            t["chats"] += 1
            for k in t:
                if k != "chats":
                    t[k] += int(j[k])
            for why, n in j["invented_by"].items():
                invented_by[why] = invented_by.get(why, 0) + n
            if answers[model].get("seconds") is not None:
                seconds.append(answers[model]["seconds"])
        t["kept_rate"] = round(t["kept"] / t["reference"], 2) if t["reference"] else None
        t["invented_rate"] = round(t["invented"] / t["statements"], 2) if t["statements"] else None
        t["invented_by"] = dict(sorted(invented_by.items()))
        t["median_seconds"] = sorted(seconds)[len(seconds) // 2] if seconds else None
        totals[model] = t
    return totals


def report_lines(run: dict[str, Any], details: bool = False) -> list[str]:
    totals = score(run)
    head = [
        "model",
        "chats",
        "ref",
        "kept",
        "kept%",
        "dropped",
        "added",
        "invented",
        "inv%",
        "empty",
        "error",
        "s(med)",
    ]
    rows = [head]
    for model, t in totals.items():
        name = model + (" (reference)" if model == run["reference"] else "")
        rows.append(
            [
                name,
                t["chats"],
                t["reference"],
                t["kept"],
                "-" if t["kept_rate"] is None else f"{t['kept_rate']:.0%}",
                t["dropped"],
                t["added"],
                t["invented"],
                "-" if t["invented_rate"] is None else f"{t['invented_rate']:.0%}",
                t["empty"],
                t["error"],
                "-" if t["median_seconds"] is None else t["median_seconds"],
            ]
        )
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(head))]
    lines = ["  ".join(str(c).ljust(w) for c, w in zip(r, widths, strict=True)) for r in rows]
    lost = sum(1 for c in run["chats"] if (c["answers"].get(run["reference"]) or {}).get("error"))
    if lost:
        lines.append(f"left out: {lost} chat(s) the reference did not answer (see their 'error')")
    lines += [
        f"invented by {model}: " + ", ".join(f"{why} {n}" for why, n in t["invented_by"].items())
        for model, t in totals.items()
        if t["invented_by"]
    ]
    if not details:
        return lines
    reference = run["reference"]
    for chat in run["chats"]:
        answers = chat["answers"]
        ref = answers.get(reference) or {}
        lines.append(f"\n== chat {chat['id']} ({chat['messages']} messages)")
        refs = [s for s in ref.get("statements") or [] if s.get("verified")]
        for model in run["models"]:
            if model == reference or model not in answers:
                continue
            cand = answers[model]
            cands = [s for s in cand.get("statements") or [] if s.get("verified")]
            j = judge_chat(ref, cand)
            lines.append(f"-- {model}: kept {j['kept']}/{j['reference']}, invented {j['invented']}")
            matched_r = {i for i, _, _ in j["pairs"]}
            matched_c = {k for _, k, _ in j["pairs"]}
            for i, k, sc in j["pairs"]:
                lines.append(f"   kept    {sc:.2f}  {refs[i]['text']}  <>  {cands[k]['text']}")
            lines += [
                f"   dropped       {r['text']}" for i, r in enumerate(refs) if i not in matched_r
            ]
            lines += [
                f"   added         {c['text']}" for k, c in enumerate(cands) if k not in matched_c
            ]
            lines += [
                f"   invented      {s['text']}  ({s.get('note')})"
                for s in cand.get("statements") or []
                if not s.get("verified")
            ]
    return lines


# --- asking the models ----------------------------------------------------------------------------


def digest_payload(model: str, chat: dict[str, Any]) -> dict[str, Any]:
    """The request pass 1 of the hub sends for a whole chat (``ChatDigester._summarise``)."""
    rows = [SimpleNamespace(**m) for m in chat["rows"]]
    return {
        "model": model,
        "stream": False,
        "temperature": 0,
        "max_tokens": 700,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": SUMMARY_SYSTEM},
            {"role": "user", "content": transcript_with_ids(rows)},
        ],
    }


def digest(chat: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """The hub's reading of one pass-1 answer: parsed and checked statements."""
    answer = _answer_text(data)[0]
    rows = [SimpleNamespace(**m) for m in chat["rows"]]
    checked, counts = verify_citations(parse_statements(answer), rows)
    return {"statements": checked, "secret": counts["dropped"], "answer": answer[:4000]}


Ask = Callable[[str, dict[str, Any]], dict[str, Any]]


def run_models(
    chats: list[dict[str, Any]],
    reference: str,
    candidates: list[str],
    ask: Ask,
    log: Callable[[str], None] = print,
    save: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Ask every model for every chat; ``save`` gets the run so far after each chat, so a run of
    hours that breaks off keeps what it has."""
    models = list(dict.fromkeys([reference, *candidates]))
    out: dict[str, Any] = {"reference": reference, "models": models, "chats": []}
    for chat in chats:
        entry: dict[str, Any] = {"id": chat["id"], "messages": len(chat["rows"]), "answers": {}}
        for model in models:
            t0 = time.monotonic()
            try:
                result = digest(chat, ask("/v1/chat/completions", digest_payload(model, chat)))
            except Exception as exc:  # a node that is away: the chat records why
                result = {"statements": [], "error": str(exc)[:200]}
            result["seconds"] = round(time.monotonic() - t0, 1)
            entry["answers"][model] = result
            log(
                f"{chat['id']} {model}: {len(result['statements'])} statements, {result['seconds']} s"
            )
        out["chats"].append(entry)
        if save is not None:
            save(out)
    return out


def export_chats(
    get: Callable[[str], Any], limit: int, min_messages: int = MIN_MESSAGES
) -> list[dict[str, Any]]:
    """The newest conversations of the token's user that a digest would cover: enough messages and
    no screen-read message (D131)."""
    out: list[dict[str, Any]] = []
    for conv in get("/api/conversations"):
        if len(out) >= limit:
            break
        if (conv.get("message_count") or 0) < min_messages:
            continue
        detail = get(f"/api/conversations/{conv['id']}")
        messages = detail.get("messages") or []
        if len(messages) < min_messages or any(m.get("screen_read") for m in messages):
            continue
        rows = [
            {"id": m["id"], "role": m["role"], "content": m.get("content") or ""}
            for m in sorted(messages, key=lambda m: m["id"])
        ]
        out.append({"id": conv["id"], "rows": rows})
    return out


def _client() -> Callable[[str, str, Any], Any]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from hubapi import _token  # the token reader of the hub host

    base = os.environ.get("TOPCOAT_HUB_URL", "https://127.0.0.1:8443")
    token = _token()
    ctx = ssl.create_default_context()
    if urllib.parse.urlsplit(base).hostname in ("127.0.0.1", "localhost", "::1"):
        # the hub's own certificate on the loopback address of the hub host, as hubapi.py;
        # any other address is verified
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

    def call(method: str, path: str, body: Any = None) -> Any:
        req = urllib.request.Request(
            base + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=900) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            # the hub's reason (model_unavailable, a node that is busy ...) is in the body
            detail = exc.read(300).decode("utf-8", "replace")
            raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

    return call


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="write the token user's conversations to a file")
    ex.add_argument("out")
    ex.add_argument("--limit", type=int, default=20)
    ex.add_argument("--min-messages", type=int, default=MIN_MESSAGES)
    rn = sub.add_parser("run", help="ask the reference and the candidates for each digest")
    rn.add_argument("chats")
    rn.add_argument("out")
    rn.add_argument("reference")
    rn.add_argument("candidates", nargs="+")
    rp = sub.add_parser("report", help="judge a run file")
    rp.add_argument("run")
    rp.add_argument("--details", action="store_true", help="every statement and its match")
    args = ap.parse_args(argv)

    if args.cmd == "report":
        run = json.loads(Path(args.run).read_text(encoding="utf-8"))
        print("\n".join(report_lines(run, args.details)))
        return 0
    call = _client()
    if args.cmd == "export":
        chats = export_chats(lambda p: call("GET", p), args.limit, args.min_messages)
        Path(args.out).write_text(json.dumps(chats, ensure_ascii=False), encoding="utf-8")
        print(f"{len(chats)} conversations written to {args.out} (chat text: do not commit)")
        return 0
    chats = json.loads(Path(args.chats).read_text(encoding="utf-8"))

    def save(run: dict[str, Any]) -> None:
        Path(args.out).write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")

    run = run_models(
        chats, args.reference, args.candidates, lambda p, b: call("POST", p, b), save=save
    )
    print("\n".join(report_lines(run)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
