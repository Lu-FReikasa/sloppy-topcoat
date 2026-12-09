#!/usr/bin/env python3
"""Akten routing hit rate (issue #838): would the secretary's routing call (D112,
``secretary.route``) file each turn of one running conversation into the right **Akte** (a
sub-project under an **Ablage**, a top-level project), recognise that a new Akte should be
proposed (``neu``), or that the turn needs none (``keine``)?

Nothing in the hub uses an ``akte`` field yet: this script measures it first. It sends only the
routing call, built as ``secretary.route`` builds it (same system prompt, same last turns, same
payload), with the routing form of ``secretary.routing_schema()`` extended by three fields:

* ``akte``: one of the open Akten's ids, ``"neu"`` or ``"keine"``;
* ``ablage``: for ``neu``, the Ablage the new Akte would go into (else ``"keine"``);
* ``akte_title``: for ``neu``, a short title for the proposal card.

The cases are scripted conversations (``akten-cases/*.json``) with topic switches, returns to an
earlier topic, small talk and near-identical topics; each turn carries its gold label. A gold
``neu`` turn may name the Akte that opens there (``opens``): from the next turn on it is one of the
open Akten, as if the person had accepted the proposal card, whatever the model answered. The
history the model sees is the scripted one, so one miss does not carry into the next turn.

Runs against a hub's own ``/v1`` with its admin token; nothing is written, no store is touched,
nothing leaves the hub. Model-agnostic: name any model the hub serves, ``MODEL[@NODE]``. Inside
the hub container (like second_look_probe.py)::

    docker cp scripts/dev/akten_routing.py topcoat-hub-1:/tmp/akten_routing.py
    docker cp scripts/dev/akten-cases topcoat-hub-1:/tmp/akten-cases
    docker exec topcoat-hub-1 /app/hub/.venv/bin/python /tmp/akten_routing.py \\
        --cases /tmp/akten-cases --out /tmp/akten-ROUND.json MODEL_A@node-amd MODEL_B

or on a host with the repo: ``cd hub && uv run python ../scripts/dev/akten_routing.py MODEL``
(token from TOPCOAT_DEV_ADMIN_TOKEN, else from the env file as hubapi.py reads it).

Options: ``--lines`` also gives each open Akte its one-line state (to measure whether it helps;
off by default, since the secretary knows only that an Akte exists and where, D112/D65),
``--only CASE`` (repeatable), ``--out FILE`` (JSON with the summary and every turn),
``--dry-run`` (print prompt and form of the first turn, no call), ``--url``.

Report per model: hit rate overall and per gold class, the confusions (a wrong existing Akte is
the worst: it mixes contexts silently), switch and return turns, small talk filed into an Akte,
the Ablage of proposed Akten, seconds and tokens per call, and what the bar says (>= 75 %: file the
turn, the chip allows a one-click re-file; below: the chip only suggests).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import ssl
import statistics
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

import jsonschema
from topcoat_hub import secretary
from topcoat_hub.chat_engine.answer import SECRETARY_TURN_CHARS, SECRETARY_TURNS
from topcoat_hub.memory import parse_json_object

NEW = "neu"
NONE = "keine"
CASES = Path(__file__).resolve().parent / "akten-cases"
MAX_OPEN = 12  # open Akten one routing call may name (most recently active, plan step 1)
TITLE_CHARS = 80
LINE_CHARS = 120
# a scripted turn without a reply: the chat always answers, so the history keeps one assistant
# line per turn and the routing call sees as few turns as it would in the chat
STAND_IN_REPLY = "Ok."
BAR = 0.75  # at or above: filed, one-click re-file; below: the chip only suggests

AKTE_PROMPT = """\
Every message also belongs to at most one Akte. An Akte is one running case of the person (a \
problem, a task, a plan) and lies in an Ablage (a subject area). "akte": the id of the open Akte \
the message continues: a follow-up, an answer to your question, "this one"/"that", a status \
question about it, or a return to it after other topics. "neu" when the message starts a new case \
that is worth an Akte: a task for an employee, or something the person wants to follow up over \
time, and none of the open Akten covers it. "keine" for small talk, thanks, a greeting, a quick \
question you answer at once, or a general "how far is everything?". Two Akten can sound alike: \
pick by what the message is about, not by single words; when no open Akte fits, it is "neu" or \
"keine", never the nearest one. "ablage": with "neu" the Ablage the new Akte belongs in, else \
"keine". "akte_title": with "neu" a short title for the new Akte, in the person's language, else \
"".\
"""


class CaseError(ValueError):
    pass


@dataclass(frozen=True)
class Akte:
    id: str
    title: str
    ablage: str
    line: str = ""


@dataclass(frozen=True)
class Turn:
    user: str
    gold: str  # an Akte id | NEW | NONE
    reply: str = ""
    ablage: str = ""  # gold Ablage of a NEW turn (from ``opens`` or given), "" = not scored
    opens: Akte | None = None


@dataclass(frozen=True)
class Case:
    id: str
    lang: str
    akten: tuple[Akte, ...]  # open at the start
    turns: tuple[Turn, ...]
    source: str = ""
    # the open Akten each turn's routing call names: the start list, plus each Akte a turn
    # opened; past MAX_OPEN the least recently active one leaves the list (as the hub's list of
    # the most recently active would drop it)
    open_at: tuple[tuple[Akte, ...], ...] = ()


# --- cases ---------------------------------------------------------------------------------------


def _akte(raw: Any, where: str) -> Akte:
    if not isinstance(raw, dict) or not all(isinstance(raw.get(k), str) for k in ("id", "title")):
        raise CaseError(f"{where}: an Akte needs string 'id' and 'title'")
    akte = Akte(
        id=raw["id"].strip(),
        title=raw["title"].strip(),
        ablage=str(raw.get("ablage", "")).strip(),
        line=str(raw.get("line", "")).strip(),
    )
    if not akte.id or akte.id in (NEW, NONE) or not akte.title or not akte.ablage:
        raise CaseError(f"{where}: Akte {akte.id!r} needs an id (not neu/keine), title, ablage")
    return akte


def load_cases(paths: list[Path]) -> tuple[list[str], list[Case]]:
    """The Ablagen and the cases of the JSON files (a directory means its ``*.json``, sorted).
    A file may hold ``ablagen`` (names), ``akten`` (the shared desk: id, title, ablage, line) and
    ``cases``; ids are unique across all files. Raises :class:`CaseError` with every problem."""
    files: list[Path] = []
    for p in paths:
        files += sorted(p.glob("*.json")) if p.is_dir() else [p]
    ablagen: list[str] = []
    desk: dict[str, Akte] = {}
    raw_cases: list[tuple[str, dict[str, Any]]] = []
    problems: list[str] = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"{f.name}: {exc}")
            continue
        if not isinstance(data, dict):
            problems.append(f"{f.name}: not a JSON object")
            continue
        for name in data.get("ablagen", []):
            if isinstance(name, str) and name.strip() and name.strip() not in ablagen:
                ablagen.append(name.strip())
        for raw in data.get("akten", []):
            try:
                akte = _akte(raw, f.name)
            except CaseError as exc:
                problems.append(str(exc))
                continue
            if akte.id in desk:
                problems.append(f"{f.name}: Akte id {akte.id!r} twice")
            desk[akte.id] = akte
        raw_cases += [(f.name, c) for c in data.get("cases", [])]
    cases: list[Case] = []
    seen: set[str] = set()
    for fname, raw in raw_cases:
        try:
            case = _case(fname, raw, desk, set(ablagen))
        except CaseError as exc:
            problems.append(str(exc))
            continue
        if case.id in seen:
            problems.append(f"{fname}: case id {case.id!r} twice")
        seen.add(case.id)
        cases.append(case)
    for akte in desk.values():
        if akte.ablage not in ablagen:
            problems.append(f"Akte {akte.id!r}: unknown Ablage {akte.ablage!r}")
    if problems:
        raise CaseError("; ".join(problems))
    return ablagen, cases


def _case(fname: str, raw: Any, desk: dict[str, Akte], ablagen: set[str]) -> Case:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
        raise CaseError(f"{fname}: a case needs an 'id'")
    cid = raw["id"]
    where = f"{fname} {cid}"
    ids = raw.get("akten")
    if ids is None:
        ids = list(desk)
    unknown = [i for i in ids if i not in desk]
    if unknown:
        raise CaseError(f"{where}: unknown Akten {unknown}")
    if len(set(ids)) > MAX_OPEN:
        raise CaseError(f"{where}: more than {MAX_OPEN} open Akten at the start")
    akten = [desk[i] for i in dict.fromkeys(ids)]
    current = list(akten)
    last: dict[str, int] = {}
    known = set(desk)
    turns: list[Turn] = []
    open_at: list[tuple[Akte, ...]] = []
    for n, t in enumerate(raw.get("turns", []), 1):
        tw = f"{where} turn {n}"
        if not isinstance(t, dict) or not isinstance(t.get("user"), str) or not t["user"].strip():
            raise CaseError(f"{tw}: needs 'user' text")
        gold = str(t.get("gold", "")).strip()
        opens = _akte(t["opens"], tw) if t.get("opens") is not None else None
        if gold not in (NEW, NONE) and gold not in {a.id for a in current}:
            raise CaseError(f"{tw}: gold {gold!r} is not neu/keine nor an open Akte")
        if opens is not None:
            if gold != NEW:
                raise CaseError(f"{tw}: 'opens' only on a neu turn")
            if opens.id in known:
                raise CaseError(f"{tw}: opened Akte id {opens.id!r} already exists")
            if opens.ablage not in ablagen:
                raise CaseError(f"{tw}: unknown Ablage {opens.ablage!r}")
        ablage = opens.ablage if opens is not None else str(t.get("ablage", "")).strip()
        if ablage and (gold != NEW or ablage not in ablagen):
            raise CaseError(f"{tw}: 'ablage' only on a neu turn, and a known one")
        turns.append(Turn(t["user"].strip(), gold, str(t.get("reply", "")).strip(), ablage, opens))
        open_at.append(tuple(current))
        if gold not in (NEW, NONE):
            last[gold] = n
        if opens is not None:
            known.add(opens.id)
            current.append(opens)
            last[opens.id] = n
            if len(current) > MAX_OPEN:
                # the least recently active (never active: the first of the start list) leaves
                current.remove(min(current, key=lambda a: last.get(a.id, -1)))
    if not turns:
        raise CaseError(f"{where}: no turns")
    lang = str(raw.get("lang", "de"))
    return Case(cid, lang, tuple(akten), tuple(turns), fname, tuple(open_at))


# --- the routing call ----------------------------------------------------------------------------


def schema(akten: list[Akte], ablagen: list[str]) -> dict[str, Any]:
    """The routing form of the hub with the three Akte fields; the Akte enum holds only the
    open Akten, so a grammar cannot name another one."""
    form = copy.deepcopy(secretary.routing_schema())
    form["properties"]["akte"] = {"enum": [a.id for a in akten] + [NEW, NONE]}
    form["properties"]["ablage"] = {"enum": [*ablagen, NONE]}
    form["properties"]["akte_title"] = {"type": "string", "maxLength": TITLE_CHARS}
    form["required"] = [*form["required"], "akte", "ablage", "akte_title"]
    return form


def prompt(akten: list[Akte], ablagen: list[str], lines: bool = False) -> str:
    """The secretary's routing prompt, the Akte rules and the open Akten, one line each."""
    out = [secretary.routing_prompt(), "", AKTE_PROMPT, "", "Ablagen: " + ", ".join(ablagen)]
    out.append("Open Akten:" if akten else "Open Akten: none")
    for a in akten:
        extra = f" - {' '.join(a.line.split())[:LINE_CHARS]}" if lines and a.line else ""
        out.append(f"- {a.id} (Ablage {a.ablage}): {a.title}{extra}")
    return "\n".join(out)


def history(turns: tuple[Turn, ...], upto: int) -> str:
    """The earlier turns as the chat gives them to the routing call (answer._secretary_route):
    the last SECRETARY_TURNS role lines, each cut to SECRETARY_TURN_CHARS. A turn without a
    scripted reply gets STAND_IN_REPLY, so the window holds as many turns as in the chat."""
    rows: list[tuple[str, str]] = []
    for t in turns[:upto]:
        rows.append(("user", t.user))
        rows.append(("assistant", t.reply or STAND_IN_REPLY))
    return "\n".join(
        f"{role}: {' '.join(text.split())[:SECRETARY_TURN_CHARS]}"
        for role, text in rows[-SECRETARY_TURNS:]
    )


def payload(model: str, system: str, text: str, earlier: str, form: dict[str, Any] | None):
    """The request ``secretary.route`` sends, with this form (``None``: without
    ``response_format``, for a server that refused it)."""
    user = (f"Conversation so far:\n{earlier}\n\n" if earlier else "") + f"Message:\n{text}"
    body: dict[str, Any] = {
        "model": model,
        "stream": False,
        "temperature": 0,
        "max_tokens": secretary.ROUTE_TOKENS,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if form is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "route", "schema": form},
        }
    return body


class HubError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class Gateway(Protocol):
    def chat(self, body: dict[str, Any]) -> dict[str, Any]: ...


class Hub:
    """The hub's ``/v1/chat/completions`` with the admin token (the hub's own CA: loopback only,
    not verified, as second_look_probe.py)."""

    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/") + "/v1/chat/completions"
        self._token = token
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname, self._ctx.verify_mode = False, ssl.CERT_NONE

    def chat(self, body: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, context=self._ctx, timeout=600) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            raise HubError(exc.code, exc.read().decode("utf-8", "replace")[:300]) from exc


@dataclass
class Outcome:
    case: str
    turn: int  # from 1
    gold: str
    got: str | None  # None: no usable answer
    gold_ablage: str = ""
    got_ablage: str = ""
    title: str = ""
    switch: bool = False  # the topic differs from the turn before (see topic())
    back: bool = False  # an Akte that was the topic earlier, but not just before
    seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    schema: bool = True
    error: str = ""
    user: str = ""

    @property
    def hit(self) -> bool:
        return self.got == self.gold


def kind(label: str | None) -> str:
    if label is None:
        return "none"
    return label if label in (NEW, NONE) else "akte"


def ask(
    gw: Gateway,
    model: str,
    system: str,
    text: str,
    earlier: str,
    form: dict[str, Any],
    no_schema: set[str],
) -> tuple[dict[str, Any] | None, float, dict[str, Any], bool, str]:
    """One routing call: the parsed answer (``None`` when unusable), seconds, usage, whether the
    form went as ``response_format``, and an error text. A server that refuses the form (400/422)
    is asked again without it, as ``secretary.route`` does, and remembered."""
    use = model not in no_schema
    started = time.monotonic()
    try:
        try:
            data = gw.chat(payload(model, system, text, earlier, form if use else None))
        except HubError as exc:
            if not use or exc.status not in (400, 422):
                raise
            no_schema.add(model)
            use = False
            data = gw.chat(payload(model, system, text, earlier, None))
    except HubError as exc:
        if exc.status in (401, 403):
            raise  # a wrong token fails every call: end the run instead of scoring misses
        return None, time.monotonic() - started, {}, use, str(exc)[:300]
    except Exception as exc:  # one failed call is a miss, not the end of the run
        return None, time.monotonic() - started, {}, use, str(exc)[:300]
    seconds = time.monotonic() - started
    usage = data.get("usage") if isinstance(data, dict) else None
    choices = data.get("choices") if isinstance(data, dict) else None
    message = choices[0].get("message") if isinstance(choices, list) and choices else None
    content = message.get("content") if isinstance(message, dict) else None
    raw = parse_json_object(content) if isinstance(content, str) else None
    if raw is None:
        return None, seconds, usage or {}, use, "no JSON object"
    try:
        jsonschema.validate(raw, form, cls=jsonschema.Draft202012Validator)
    except jsonschema.ValidationError as exc:
        return None, seconds, usage or {}, use, f"off the form: {exc.message[:200]}"
    return raw, seconds, usage or {}, use, ""


def topic(t: Turn, n: int) -> str:
    """What a turn is about, for switch and return turns: its Akte, the Akte it opens, or (a
    ``neu`` that opens none) a topic of its own; ``keine`` stays ``keine``."""
    if t.opens is not None:
        return t.opens.id
    return f"{NEW}#{n}" if t.gold == NEW else t.gold


def run_case(
    gw: Gateway, model: str, case: Case, ablagen: list[str], lines: bool, no_schema: set[str]
) -> list[Outcome]:
    out: list[Outcome] = []
    golds: list[str] = []  # each earlier turn's topic()
    for n, t in enumerate(case.turns):
        akten = list(case.open_at[n])
        form = schema(akten, ablagen)
        raw, seconds, usage, used, error = ask(
            gw,
            model,
            prompt(akten, ablagen, lines),
            t.user,
            history(case.turns, n),
            form,
            no_schema,
        )
        prev = golds[-1] if golds else None
        now = topic(t, n)
        out.append(
            Outcome(
                case=case.id,
                turn=n + 1,
                gold=t.gold,
                got=raw["akte"] if raw else None,
                gold_ablage=t.ablage,
                got_ablage=raw["ablage"] if raw else "",
                title=raw["akte_title"] if raw else "",
                switch=prev is not None and now != prev,
                back=kind(t.gold) == "akte" and now != prev and now in golds,
                seconds=round(seconds, 2),
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                schema=used,
                error=error,
                user=t.user,
            )
        )
        golds.append(now)  # a turn's ``opens`` is open from the next turn: card accepted
    return out


# --- scoring -------------------------------------------------------------------------------------


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 3) if total else None


def score(outcomes: list[Outcome]) -> dict[str, Any]:
    """Hit rates and confusions of one model's outcomes."""
    total = len(outcomes)
    hits = sum(o.hit for o in outcomes)
    per: dict[str, dict[str, Any]] = {}
    for k in ("akte", NEW, NONE):
        group = [o for o in outcomes if kind(o.gold) == k]
        per[k] = {"turns": len(group), "hits": sum(o.hit for o in group)}
        per[k]["rate"] = _rate(per[k]["hits"], len(group))
    confusion: dict[str, int] = {}
    for o in outcomes:
        if o.hit:
            continue
        key = f"{kind(o.gold)}->{kind(o.got)}"
        if key == "akte->akte":
            key = "akte->wrong akte"
        confusion[key] = confusion.get(key, 0) + 1
    switches = [o for o in outcomes if o.switch]
    backs = [o for o in outcomes if o.back]
    proposed = [o for o in outcomes if o.gold == NEW and o.got == NEW and o.gold_ablage]
    seconds = [o.seconds for o in outcomes]
    rate = _rate(hits, total)
    return {
        "turns": total,
        "hits": hits,
        "rate": rate,
        "per_gold": per,
        "confusion": dict(sorted(confusion.items())),
        "wrong_akte": confusion.get("akte->wrong akte", 0) + confusion.get(f"{NEW}->akte", 0),
        "small_talk_filed": confusion.get(f"{NONE}->akte", 0),
        "switch": {
            "turns": len(switches),
            "rate": _rate(sum(o.hit for o in switches), len(switches)),
        },
        "return": {"turns": len(backs), "rate": _rate(sum(o.hit for o in backs), len(backs))},
        "ablage": {
            "turns": len(proposed),
            "rate": _rate(sum(o.got_ablage == o.gold_ablage for o in proposed), len(proposed)),
        },
        "unusable": sum(o.got is None for o in outcomes),
        "without_schema": sum(not o.schema for o in outcomes),
        "seconds_median": round(statistics.median(seconds), 2) if seconds else None,
        "seconds_max": round(max(seconds), 2) if seconds else None,
        "prompt_tokens_mean": round(statistics.mean(o.prompt_tokens for o in outcomes))
        if outcomes
        else None,
        "completion_tokens_mean": round(statistics.mean(o.completion_tokens for o in outcomes))
        if outcomes
        else None,
        "verdict": verdict(rate),
    }


def verdict(rate: float | None) -> str:
    if rate is None:
        return "no turns"
    if rate >= BAR:
        return f">= {BAR:.0%}: file the turn, chip allows a one-click re-file"
    return f"< {BAR:.0%}: chip only suggests, the person confirms"


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def report(model: str, s: dict[str, Any], outcomes: list[Outcome]) -> str:
    p = s["per_gold"]
    rows = [
        f"== {model}: {s['hits']}/{s['turns']} right ({_pct(s['rate'])}) - {s['verdict']}",
        f"   existing Akte {_pct(p['akte']['rate'])} of {p['akte']['turns']}, "
        f"neu {_pct(p[NEW]['rate'])} of {p[NEW]['turns']}, "
        f"keine {_pct(p[NONE]['rate'])} of {p[NONE]['turns']}",
        f"   switch turns {_pct(s['switch']['rate'])} of {s['switch']['turns']}, "
        f"returns {_pct(s['return']['rate'])} of {s['return']['turns']}, "
        f"Ablage of proposals {_pct(s['ablage']['rate'])} of {s['ablage']['turns']}",
        f"   filed into a wrong Akte: {s['wrong_akte']}, small talk filed: "
        f"{s['small_talk_filed']}, unusable answers: {s['unusable']}, "
        f"without response_format: {s['without_schema']}",
        f"   seconds median {s['seconds_median']} max {s['seconds_max']}, tokens prompt "
        f"{s['prompt_tokens_mean']} / completion {s['completion_tokens_mean']} per call",
    ]
    if s["confusion"]:
        rows.append("   misses: " + ", ".join(f"{k} {v}" for k, v in s["confusion"].items()))
    for o in outcomes:
        if not o.hit:
            why = f" ({o.error})" if o.error else ""
            rows.append(
                f"   x {o.case} #{o.turn}: gold {o.gold}, got {o.got}{why} - "
                f"{' '.join(o.user.split())[:80]}"
            )
    return "\n".join(rows)


def run(
    gw: Gateway,
    models: list[str],
    cases: list[Case],
    ablagen: list[str],
    lines: bool = False,
    log: Any = None,
) -> dict[str, Any]:
    """Every case for every model; the summary and every turn, per model."""
    result: dict[str, Any] = {"lines": lines, "cases": [c.id for c in cases], "models": {}}
    for model in models:
        no_schema: set[str] = set()
        outcomes: list[Outcome] = []
        for case in cases:
            outcomes += run_case(gw, model, case, ablagen, lines, no_schema)
            if log is not None:
                done = [o for o in outcomes if o.case == case.id]
                print(
                    f"{model} {case.id}: {sum(o.hit for o in done)}/{len(done)}",
                    file=log,
                    flush=True,
                )
        result["models"][model] = {
            "summary": score(outcomes),
            "turns": [asdict(o) for o in outcomes],
        }
    return result


def _token() -> str:
    token = os.environ.get("TOPCOAT_DEV_ADMIN_TOKEN", "").strip()
    if token:
        return token
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from hubapi import _token as from_env_file

    return from_env_file()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("models", nargs="*", help="MODEL[@NODE] as the hub's /v1 takes it")
    ap.add_argument("--cases", action="append", type=Path, help="case dir or file (repeatable)")
    ap.add_argument("--only", action="append", default=[], help="case id (repeatable)")
    ap.add_argument("--lines", action="store_true", help="give each open Akte its state line")
    ap.add_argument("--out", type=Path, help="write the summary and every turn as JSON")
    ap.add_argument("--dry-run", action="store_true", help="print prompt and form, no call")
    ap.add_argument("--url", default=os.environ.get("TOPCOAT_HUB_URL", "https://127.0.0.1:8443"))
    args = ap.parse_args(argv)
    try:
        ablagen, cases = load_cases(args.cases or [CASES])
    except CaseError as exc:
        print(f"cases: {exc}", file=sys.stderr)
        return 2
    if args.only:
        cases = [c for c in cases if c.id in set(args.only)]
    if not cases:
        print("no cases", file=sys.stderr)
        return 2
    turns = sum(len(c.turns) for c in cases)
    if args.dry_run:
        first = list(cases[0].open_at[0])
        print(prompt(first, ablagen, args.lines))
        print(json.dumps(schema(first, ablagen), indent=1, ensure_ascii=False))
        print(f"{len(cases)} cases, {turns} turns", file=sys.stderr)
        return 0
    if not args.models:
        ap.error("name at least one model")
    print(f"{len(cases)} cases, {turns} turns per model", file=sys.stderr)
    try:
        result = run(Hub(args.url, _token()), args.models, cases, ablagen, args.lines, sys.stderr)
    except HubError as exc:
        print(f"hub refused the token: {exc}", file=sys.stderr)
        return 1
    for model, r in result["models"].items():
        outcomes = [Outcome(**o) for o in r["turns"]]
        print(report(model, r["summary"], outcomes))
    if args.out:
        args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"written: {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
