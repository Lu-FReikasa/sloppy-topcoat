#!/usr/bin/env python3
"""Talk to the live hub's voice dialogue with recorded turns and check it is one conversation
(D127 "One conversation" V6, #438), and measure how fast it is (the voice speed plan, M0).

Runs on the hub host next to hubapi.py (same token handling: read from hub.env, never printed),
with the hub's own Python (it needs ``websockets``, which the hub ships), e.g. inside the hub
container. It makes a scratch conversation titled "TEST voice check", opens a live dialogue in it,
streams each WAV at real time followed by silence (as a microphone would; after a turn for the
agent, until its answer has played), collects what comes back and the hub's diagnostics (``diag``, sent to admins only; the token is the admin's), and
prints one row per turn. The conversation is deleted afterwards unless ``--keep``.

    voice_dialogue_check.py --make-case /tmp/voice-case [--language de]   (render the case once)
    voice_dialogue_check.py --case /tmp/voice-case --repeat 3 --summary --out /tmp/m0.jsonl
    voice_dialogue_check.py --summarize /tmp/m0.jsonl /tmp/m1.jsonl        (compare, no hub needed)
    voice_dialogue_check.py 1.wav 2.wav --expect haru,agent [--persona ID] [--gap 8] [--keep]

The case set (``CASE``) is ten turns per language that cover each way an utterance can go: small
talk and a question Haru answers itself, "Topcoat, ...", a question about the person's data, a
request in mid-sentence, a remark about a topic followed by a spoken yes (which hands the remark to
the agent), and a goodbye. ``--make-case`` renders it with ``voice.speak`` in the persona's voice
and writes ``case.json`` next to the WAVs (file, expected route and reason of each turn); the WAVs
stay outside the repository. The check fails (exit 1) when

- a turn got two answers (Haru spoke after the person's turn *and* the agent's answer played),
- a turn went another way than expected (``haru`` / ``agent``, and the reason with ``--case``),
- the dialogue was heard in two voices (the persona's voice was missing on the node, or the
  agent's answers are spoken on another node than Haru's, and both spoke),
- the transcript holds a fragment (a message of fewer than 3 words).

``--repeat N`` runs the turns in N dialogues one after the other (the first loads the model cold,
the next show what a warm worker saves). ``--summary`` prints, over all of them, the median, p95
and largest value of each number the plan measures (``SUMMARY``) next to its target, and counts
the routes, reasons, time-outs and misroutes. ``--out`` appends one JSON line per dialogue: the
hub's diagnostics and the numbers measured here, never anything spoken, so runs before and after a
change can be compared with ``--summarize``. Haru's frames are timed here too, as they reach this
client: the gap between two frames of one answer and how many came later than the frame before
lasted.

Audio is not stored by the hub; this script keeps nothing spoken either.
"""

import argparse
import json
import ssl
import sys
import threading
import time
import urllib.request
import uuid
import wave
from collections import Counter
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hubapi

BASE = "https://127.0.0.1:8443"
CHUNK_SECONDS = 0.1
FRAGMENT_WORDS = 3
# a frame that reaches this client later than the frame before it lasted, plus this, is late; a
# gap longer than BURST_MS starts a new answer (Haru is silent between answers)
LATE_SLACK_MS = 20
BURST_MS = 1000
# how long after a turn the check waits for the agent's answer to it to play out
AGENT_WAIT_S = 60.0


class Turn(NamedTuple):
    name: str  # the WAV's file name, without .wav
    sentence: str
    route: str  # haru | agent
    reason: str  # the start of the diag reason: small_talk, wake, rule:, confirm:


# Each way an utterance can go (voice_agent.agent_reason and is_confirmation; hub test
# test_voice_dialogue_check.py keeps them in step). Turn 6 names a topic without asking, so Haru
# answers it and keeps it as an offer; turn 7's yes hands it to the agent.
CASE = {
    "de": [
        Turn("01-small-talk", "Hallo, wie geht es dir heute?", "haru", "small_talk"),
        Turn("02-tell", "Erzähl mir was Schönes über den Herbst.", "haru", "small_talk"),
        Turn("03-wake", "Topcoat, welche Nodes sind gerade online?", "agent", "wake"),
        Turn("04-data", "Was steht heute in meinem Kalender?", "agent", "rule:"),
        Turn("05-mid-sentence", "Ich hab gerade überlegt, kannst du mal nachschauen, welche "
             "Modelle geladen sind?", "agent", "rule:"),
        Turn("06-remark", "Die Server sind heute irgendwie langsam.", "haru", "small_talk"),
        Turn("07-yes", "Ja, schau mal nach.", "agent", "confirm:"),
        Turn("08-tired", "Ich bin heute ziemlich müde.", "haru", "small_talk"),
        Turn("09-question", "Wie spät ist es eigentlich?", "haru", "small_talk"),
        Turn("10-bye", "Danke, das war's für heute.", "haru", "small_talk"),
    ],
    "en": [
        Turn("01-small-talk", "Hello, how are you today?", "haru", "small_talk"),
        Turn("02-tell", "Tell me something nice about autumn.", "haru", "small_talk"),
        Turn("03-wake", "Topcoat, which nodes are online right now?", "agent", "wake"),
        Turn("04-data", "What is in my calendar today?", "agent", "rule:"),
        Turn("05-mid-sentence", "I was just thinking, could you look up which models are "
             "loaded?", "agent", "rule:"),
        Turn("06-remark", "The servers feel slow today.", "haru", "small_talk"),
        Turn("07-yes", "Yes please, do that.", "agent", "confirm:"),
        Turn("08-tired", "I am pretty tired today.", "haru", "small_talk"),
        Turn("09-question", "What time is it, by the way?", "haru", "small_talk"),
        Turn("10-bye", "Thanks, that is all for today.", "haru", "small_talk"),
    ],
}  # fmt: skip


def _ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False  # the hub's own CA on its loopback address
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)  # noqa: S310
    req.add_header("Authorization", "Bearer " + hubapi._token())
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, context=_ctx(), timeout=60) as resp:  # noqa: S310
        raw = resp.read()
    return json.loads(raw) if raw else None


def socket() -> Any:
    try:
        from websockets.sync.client import connect
    except ImportError:
        sys.exit("needs the websockets package: run it with the hub's Python")
    ws = connect(BASE.replace("https", "wss") + "/api/voice/ws", ssl=_ctx(), max_size=8 << 20)
    ws.send(json.dumps({"type": "auth", "token": hubapi._token()}))
    ready = json.loads(ws.recv())
    if ready.get("type") != "ready":
        sys.exit(f"the hub did not accept the sign-in: {ready}")
    return ws


def new_conversation(persona: str | None) -> str:
    body: dict[str, Any] = {"title": "TEST voice check"}
    if persona:
        body["persona_ref"] = persona
    return str(call("POST", "/api/conversations", body)["id"])


def make_case(folder: Path, language: str, persona: str | None) -> int:
    """Render the case set once with voice.speak in the persona's voice, and its case.json."""
    folder.mkdir(parents=True, exist_ok=True)
    cid = new_conversation(persona)
    ws = socket()
    try:
        for turn in CASE[language]:
            rid = str(uuid.uuid4())
            ws.send(
                json.dumps(
                    {
                        "type": "speak",
                        "id": rid,
                        "text": turn.sentence,
                        "conversation_id": cid,
                    }
                )
            )
            parts: list[bytes] = []
            while True:
                m = json.loads(ws.recv())
                if m["type"] == "audio":
                    parts.append(ws.recv())
                elif m["type"] == "spoken":
                    break
                elif m["type"] == "error":
                    sys.exit(f"voice.speak failed: {m['code']} {m['message']}")
            pcm, rate = b"", 0
            for part in parts:
                with wave.open(_buffer(part)) as w:
                    rate = w.getframerate()
                    pcm += w.readframes(w.getnframes())
            with wave.open(str(folder / f"{turn.name}.wav"), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(pcm)
            print(f"{folder / turn.name}.wav  {len(pcm) / 2 / rate:.1f} s  {turn.sentence!r}")
    finally:
        ws.close()
        call("DELETE", f"/api/conversations/{cid}")
    write_case(folder, language)
    return 0


def write_case(folder: Path, language: str) -> None:
    case = {
        "language": language,
        "turns": [
            {"file": f"{t.name}.wav", "route": t.route, "reason": t.reason} for t in CASE[language]
        ],
    }
    (folder / "case.json").write_text(json.dumps(case, indent=2) + "\n")


def read_case(folder: Path) -> tuple[str, list[Path], list[str], list[str]]:
    """The language, the WAVs and the expected route and reason of each turn of a made case."""
    case = json.loads((folder / "case.json").read_text())
    turns = case["turns"]
    return (
        str(case["language"]),
        [folder / t["file"] for t in turns],
        [str(t["route"]) for t in turns],
        [str(t.get("reason") or "") for t in turns],
    )


def _buffer(data: bytes) -> Any:
    import io

    return io.BytesIO(data)


def wav_ms(data: bytes) -> float:
    """How long a WAV the hub sent plays (0 when it is no WAV this can read)."""
    try:
        with wave.open(_buffer(data)) as w:
            return w.getnframes() / w.getframerate() * 1000
    except (wave.Error, EOFError, ZeroDivisionError):
        return 0.0


def read_turn(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path)) as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            sys.exit(f"{path}: needs 16-bit mono PCM")
        return w.readframes(w.getnframes()), w.getframerate()


class Collector(threading.Thread):
    """Everything the hub sends, with the time it came (and how long each WAV of it plays)."""

    def __init__(self, ws: Any) -> None:
        super().__init__(daemon=True)
        self.ws, self.got = ws, []  # (monotonic time, message)
        self.ended = threading.Event()

    def run(self) -> None:
        try:
            while True:
                m = json.loads(self.ws.recv())
                if m.get("bytes") and m["type"] in ("live_audio", "agent_audio"):
                    m["_ms"] = wav_ms(self.ws.recv())  # the WAV behind it: only its length counts
                self.got.append((time.monotonic(), m))
                if m["type"] == "live_ended":
                    self.ended.set()
                    return
        except Exception:
            self.ended.set()


def client_frames(got: list[tuple[float, dict[str, Any]]]) -> dict[str, Any]:
    """How evenly Haru's frames reached this client: the gaps between two frames of one answer
    (a gap over BURST_MS starts the next answer) and how many came later than the frame before
    them lasted, plus LATE_SLACK_MS."""
    gaps: list[float] = []
    late = 0
    last: tuple[float, float] | None = None  # (when, how long it plays)
    for at, m in got:
        if m.get("type") != "live_audio":
            continue
        if last is not None:
            gap = (at - last[0]) * 1000
            if gap <= BURST_MS:
                gaps.append(gap)
                late += gap > last[1] + LATE_SLACK_MS
        last = (at, float(m.get("_ms") or 0.0))
    return {
        "frames": sum(1 for _, m in got if m.get("type") == "live_audio"),
        "gaps_ms": [round(g) for g in gaps],
        "late_frames": late,
    }


def stream(ws: Any, pcm: bytes, rate: int, seconds_of_silence: float) -> None:
    """At real time, in chunks of 100 ms, then silence (a microphone stays open)."""
    step = int(rate * CHUNK_SECONDS) * 2
    audio = pcm + b"\x00\x00" * int(rate * seconds_of_silence)
    start = time.monotonic()
    for i, at in enumerate(range(0, len(audio), step)):
        ws.send(audio[at : at + step])
        wait = start + (i + 1) * CHUNK_SECONDS - time.monotonic()
        if wait > 0:
            time.sleep(wait)


def played_until(got: list[tuple[float, dict[str, Any]]], since: float) -> float | None:
    """When the agent's answer that began after ``since`` has played out at the client (its
    sentences play one after the other, each from when it came or when the one before ended), or
    ``None`` while no sentence of it came."""
    until: float | None = None
    for at, m in list(got):
        if at >= since and m.get("type") == "agent_audio":
            until = max(at, until or at) + float(m.get("_ms") or 0.0) / 1000
    return until


def settle(ws: Any, collector: "Collector", rate: int, since: float, agent: bool) -> None:
    """Keep the microphone open (silence) until the agent's answer to the turn that ended at
    ``since`` has played, plus a second, so it is not taken for the next turn's (no longer than
    AGENT_WAIT_S; a turn not meant for the agent waits only for an answer that already came)."""
    limit = since + AGENT_WAIT_S
    while time.monotonic() < limit and not collector.ended.is_set():
        until = played_until(collector.got, since)
        if until is None and not agent:
            return
        if until is not None and time.monotonic() >= until + 1.0:
            return
        stream(ws, b"", rate, 0.5)


def words(text: str) -> int:
    return len([w for w in text.split() if any(c.isalnum() for c in w)])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("turns", nargs="*", type=Path, help="one WAV per turn of the person")
    ap.add_argument("--make-case", type=Path, help="render the case set into this folder")
    ap.add_argument("--case", type=Path, help="run the case set made with --make-case")
    ap.add_argument("--expect", default="", help="the route of each turn, e.g. haru,agent")
    ap.add_argument("--persona", default=None, help="the persona of the scratch conversation")
    ap.add_argument("--language", default="de", choices=sorted(CASE))
    ap.add_argument("--gap", type=float, default=8.0, help="seconds of silence after each turn")
    ap.add_argument("--repeat", type=int, default=1, help="run the turns in this many dialogues")
    ap.add_argument("--summary", action="store_true", help="print the numbers over all dialogues")
    ap.add_argument("--out", type=Path, help="append one JSON line per dialogue to this file")
    ap.add_argument("--label", default="", help="a name for the runs in --out (e.g. m0)")
    ap.add_argument("--summarize", type=Path, nargs="+", help="summarize --out files, no hub")
    ap.add_argument("--keep", action="store_true", help="keep the scratch conversation")
    args = ap.parse_args()
    if args.summarize:
        for path in args.summarize:
            print(f"== {path}")
            records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
            print("\n".join(summary(records)))
        return 0
    if args.make_case:
        return make_case(args.make_case, args.language, args.persona)
    reasons: list[str] = []
    if args.case:
        args.language, paths, expect, reasons = read_case(args.case)
    elif args.turns:
        paths, expect = args.turns, [e for e in args.expect.split(",") if e]
    else:
        ap.error("give the WAV of each turn, --case or --make-case")
    turns = [read_turn(p) for p in paths]
    rate = turns[0][1]
    if any(r != rate for _, r in turns):
        sys.exit("all turns need the same sample rate")

    code, records = 0, []
    for run in range(max(1, args.repeat)):
        if args.repeat > 1:
            print(f"-- dialogue {run + 1} of {args.repeat}")
        cid = new_conversation(args.persona)
        try:  # the scratch conversation goes also when the check stops early
            failed, record = check(cid, turns, rate, expect, reasons, args.language, args.gap)
        finally:
            if args.keep:
                print(f"kept conversation {cid}")
            else:
                call("DELETE", f"/api/conversations/{cid}")
        code |= failed
        record.update(label=args.label, run=run + 1, at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        records.append(record)
        if args.out:
            with args.out.open("a") as out:
                out.write(json.dumps(record) + "\n")
    if args.summary:
        print("\n".join(summary(records)))
    return code


def check(
    cid: str,
    turns: list[tuple[bytes, int]],
    rate: int,
    expect: list[str],
    reasons: list[str],
    language: str,
    gap: float,
) -> tuple[int, dict[str, Any]]:
    """Stream the turns into a live dialogue in ``cid`` and judge what came back; the exit code
    and the record of the dialogue (diagnostics and numbers, nothing spoken)."""
    ws = socket()
    failures: list[str] = []
    try:
        rid = str(uuid.uuid4())
        live = {"type": "live", "id": rid, "rate": rate, "language": language}
        asked = time.monotonic()
        ws.send(json.dumps({**live, "conversation_id": cid}))
        while True:  # the model loads (a few seconds)
            m = json.loads(ws.recv())
            if m["type"] == "live_ready":
                break
            if m["type"] == "live_ended" or m["type"] == "error":
                sys.exit(f"the dialogue did not start: {m}")
        ready_ms = round((time.monotonic() - asked) * 1000)
        collector = Collector(ws)
        collector.start()
        marks: list[float] = []  # when each turn's audio ended
        for i, (pcm, _) in enumerate(turns):
            stream(ws, pcm, rate, 0)
            marks.append(time.monotonic())
            stream(ws, b"", rate, gap)
            settle(ws, collector, rate, marks[-1], i < len(expect) and expect[i] == "agent")
        ws.send(json.dumps({"type": "live_end", "id": rid}))
        collector.ended.wait(90)
        got = collector.got
    finally:
        ws.close()

    diag = [m for _, m in got if m["type"] == "diag"]
    start = next((d for d in diag if d["event"] == "start"), {})
    end = next((d for d in diag if d["event"] == "end"), {})
    utterances = [d for d in diag if d["event"] == "utterance"]
    # a cut that was read as nothing (silence, an artefact) is no turn of the person's
    heard = [u for u in utterances if u.get("route") != "none"]
    if not start:
        failures.append("no diagnostics came: is the token an admin's, and the hub new enough?")
    print(f"dialogue {start.get('dialogue')} on {start.get('node')}: model {start.get('model')}, "
          f"voice {start.get('voice')} (missing on the node: {start.get('voice_missing')}), "
          f"loaded in {start.get('load_ms')} ms, ready here after {ready_ms} ms")  # fmt: skip
    print(f"{'turn':>4} {'route':6} {'reason':16} {'speech':>7} {'whisper':>8} {'1st word':>9} "
          f"{'haru words':>10} {'agent':>6}  verdict")  # fmt: skip
    haru_spoke = agent_spoke = False
    rows: list[dict[str, Any]] = []
    for i, end_at in enumerate(marks):
        until = marks[i + 1] if i + 1 < len(marks) else float("inf")
        after = [m for t, m in got if end_at <= t < until]
        haru = " ".join(m["text"] for m in after if m["type"] == "live_audio" and m.get("text"))
        agent = sum(1 for m in after if m["type"] == "agent_audio")
        haru_spoke |= words(haru) > 0
        agent_spoke |= agent > 0
        u = heard[i] if i < len(heard) else {}
        verdict = []
        if words(haru) >= 2 and agent:
            verdict.append("two answers")
        if i < len(expect) and u.get("route") != expect[i]:
            verdict.append(f"expected {expect[i]}")
        elif i < len(reasons) and not str(u.get("reason") or "").startswith(reasons[i]):
            verdict.append(f"expected reason {reasons[i]}")
        failures += [f"turn {i + 1}: {v}" for v in verdict]
        rows.append({"turn": i + 1, "haru_words": words(haru), "agent_frames": agent,
                     "verdict": verdict})  # fmt: skip
        print(f"{i + 1:>4} {u.get('route', '?'):6} {u.get('reason', '?'):16} "
              f"{u.get('speech_ms', '?'):>7} {u.get('whisper_ms', '?'):>8} "
              f"{u.get('first_word_ms', '-')!s:>9} {words(haru):>10} {agent:>6}  "
              f"{', '.join(verdict) or 'ok'}")  # fmt: skip
    if len(utterances) != len(marks):
        print(f"note: the hub cut {len(utterances)} utterances from {len(marks)} turns")
    two = start.get("voice_missing") or not start.get("one_voice")
    if two and haru_spoke and agent_spoke:
        failures.append(
            "two voices: Haru and the agent's answers do not come from the same Piper voice"
            f" (voice {start.get('voice')}, speech on {start.get('speak_node')})"
        )

    if end.get("gap_max_ms") is not None:  # how evenly Haru's frames reached the hub (#438)
        print(f"frames at the hub: {end.get('frames')} of {end.get('frame_ms')} ms, gap mean "
              f"{end.get('gap_mean_ms')} ms / max {end.get('gap_max_ms')} ms, "
              f"{end.get('late_frames')} late, behind real time at most "
              f"{end.get('lag_max_ms')} ms")  # fmt: skip
    here = client_frames(got)
    if here["gaps_ms"]:
        print(f"frames here: {here['frames']}, gap p50 {pct(here['gaps_ms'], 50)} ms / p95 "
              f"{pct(here['gaps_ms'], 95)} ms / max {max(here['gaps_ms'])} ms, "
              f"{here['late_frames']} late")  # fmt: skip

    messages = call("GET", f"/api/conversations/{cid}").get("messages", [])
    fragments = [m for m in messages if m.get("role") in ("user", "assistant")
                 and words(str(m.get("content") or "")) < FRAGMENT_WORDS]  # fmt: skip
    print(f"transcript: {len(messages)} messages, {len(fragments)} fragments")
    if fragments:
        failures.append(f"{len(fragments)} fragment(s) in the transcript")
    for f in failures:
        print("FAIL", f)
    record = {
        "ready_ms": ready_ms,
        "start": start,
        "utterances": utterances,
        "end": end,
        "client": here,
        "turns": rows,
        "expect": expect,
        "fragments": len(fragments),
        "failures": failures,
    }
    return (1 if failures else 0), record


# What --summary shows: (name, where it comes from, which percentile the target is for, target in
# ms or None). The targets are the voice speed plan's (2026-12-05); each is met when that
# percentile is under it.
SUMMARY: list[tuple[str, str, str, int | None]] = [
    ("ready_ms", "dialogue", "p50", 3000),  # warm: ready in under 3 s
    ("load_ms", "start", "", None),  # the hub's part of it: the model's load on the node
    ("speech_ms", "utterance", "", None),
    ("whisper_ms", "utterance", "p95", 1000),
    ("held_ms", "utterance", "", None),
    ("first_word_ms", "utterance", "p50", 2500),
    ("haru_passed", "utterance", "", None),
    ("haru_dropped", "utterance", "", None),
    ("gap_mean_ms", "end", "", None),  # the hub's FrameClock (#465), when the hub has it
    ("gap_max_ms", "end", "", None),
    ("late_frames", "end", "", None),
    ("lag_max_ms", "end", "", None),
    ("gaps_ms", "client", "p95", 120),  # between two frames of one answer, here
]


def pct(values: list[float], p: int) -> float:
    """The p-th percentile (nearest rank) of ``values``."""
    ordered = sorted(values)
    rank = max(1, -(-p * len(ordered) // 100))  # ceil
    return ordered[rank - 1]


def _values(records: list[dict[str, Any]], name: str, where: str) -> list[float]:
    out: list[float] = []
    for r in records:
        if where == "dialogue":
            found: list[Any] = [r.get(name)]
        elif where == "utterance":
            found = [u.get(name) for u in r.get("utterances") or []]
        elif where == "client":
            found = list((r.get("client") or {}).get(name) or [])
        else:
            found = [(r.get(where) or {}).get(name)]
        out += [float(v) for v in found if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return out


def summary(records: list[dict[str, Any]]) -> list[str]:
    """The numbers of the plan over all dialogues: one line each with n, p50, p95, max and the
    target, then the routes, reasons, time-outs and misroutes."""
    lines = [f"{len(records)} dialogue(s)",
             f"{'':16} {'n':>5} {'p50':>7} {'p95':>7} {'max':>7}  target"]  # fmt: skip
    for name, where, at, target in SUMMARY:
        values = _values(records, name, where)
        if not values:
            lines.append(f"{name:16} {0:>5} {'-':>7} {'-':>7} {'-':>7}")
            continue
        p50, p95 = pct(values, 50), pct(values, 95)
        goal = ""
        if target is not None:
            met = (p50 if at == "p50" else p95) < target
            goal = f"{at} < {target}: {'met' if met else 'MISSED'}"
        lines.append(f"{name:16} {len(values):>5} {p50:>7.0f} {p95:>7.0f} {max(values):>7.0f}  "
                     f"{goal}")  # fmt: skip
    utterances = [u for r in records for u in r.get("utterances") or []]
    routes = Counter(str(u.get("route")) for u in utterances).most_common()
    reasons = Counter(str(u.get("reason")) for u in utterances).most_common()
    failed = sum(1 for r in records for t in r.get("turns") or [] if t.get("verdict"))
    two = sum(
        1 for r in records for t in r.get("turns") or [] if "two answers" in t.get("verdict", [])
    )
    lines.append("routes: " + ", ".join(f"{k} {v}" for k, v in routes) if routes else "routes: -")
    lines.append(
        "reasons: " + ", ".join(f"{k} {v}" for k, v in reasons) if reasons else "reasons: -"
    )
    lines.append(f"time-outs: {dict(reasons).get('timeout', 0)}, failed turns: {failed} "
                 f"(two answers: {two}), fragments: "
                 f"{sum(int(r.get('fragments') or 0) for r in records)}")  # fmt: skip
    return lines


if __name__ == "__main__":
    raise SystemExit(main())
