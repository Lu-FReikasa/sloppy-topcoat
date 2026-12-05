#!/usr/bin/env python3
"""Talk to the live hub's voice dialogue with recorded turns and check it is one conversation
(D127 "One conversation" V6, #438).

Runs on the hub host next to hubapi.py (same token handling: read from hub.env, never printed),
with the hub's own Python (it needs ``websockets``, which the hub ships), e.g. inside the hub
container. It makes a scratch conversation titled "TEST voice check", opens a live dialogue in it,
streams each WAV at real time followed by silence (as a microphone would), collects what comes
back and the hub's diagnostics (``diag``, sent to admins only; the token is the admin's), and
prints one row per turn. The conversation is deleted afterwards unless ``--keep``.

    voice_dialogue_check.py --make-case /tmp/voice-case            (render the two-turn case once)
    voice_dialogue_check.py /tmp/voice-case/1-small-talk.wav /tmp/voice-case/2-topcoat.wav \\
        --expect haru,agent [--persona ID] [--language de] [--gap 8] [--keep]

The two-turn case is small talk and a "Topcoat, ..." question, rendered with ``voice.speak`` in the
persona's voice; the WAVs stay outside the repository. The check fails (exit 1) when

- a turn got two answers (Haru spoke after the person's turn *and* the agent's answer played),
- a turn went another way than ``--expect`` says (``haru`` / ``agent``),
- the dialogue was heard in two voices (the persona's voice was missing on the node, or the
  agent's answers are spoken on another node than Haru's, and both spoke),
- the transcript holds a fragment (a message of fewer than 3 words).

Audio is not stored by the hub; this script keeps nothing either.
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
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hubapi

BASE = "https://127.0.0.1:8443"
CHUNK_SECONDS = 0.1
FRAGMENT_WORDS = 3
CASE = {
    "de": [("1-small-talk", "Hallo, wie geht es dir heute?"),
           ("2-topcoat", "Topcoat, welche Nodes sind gerade online?")],
    "en": [("1-small-talk", "Hello, how are you today?"),
           ("2-topcoat", "Topcoat, which nodes are online right now?")],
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
    """Render the two turns once with voice.speak in the persona's voice."""
    folder.mkdir(parents=True, exist_ok=True)
    cid = new_conversation(persona)
    ws = socket()
    try:
        for name, sentence in CASE[language]:
            rid = str(uuid.uuid4())
            ws.send(
                json.dumps(
                    {
                        "type": "speak",
                        "id": rid,
                        "text": sentence,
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
            with wave.open(str(folder / f"{name}.wav"), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(pcm)
            print(f"{folder / name}.wav  {len(pcm) / 2 / rate:.1f} s  {sentence!r}")
    finally:
        ws.close()
        call("DELETE", f"/api/conversations/{cid}")
    return 0


def _buffer(data: bytes) -> Any:
    import io

    return io.BytesIO(data)


def read_turn(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path)) as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            sys.exit(f"{path}: needs 16-bit mono PCM")
        return w.readframes(w.getnframes()), w.getframerate()


class Collector(threading.Thread):
    """Everything the hub sends, with the time it came."""

    def __init__(self, ws: Any) -> None:
        super().__init__(daemon=True)
        self.ws, self.got = ws, []  # (monotonic time, message)
        self.ended = threading.Event()

    def run(self) -> None:
        try:
            while True:
                m = json.loads(self.ws.recv())
                if m.get("bytes") and m["type"] in ("live_audio", "agent_audio"):
                    self.ws.recv()  # the WAV behind it; only its presence counts here
                self.got.append((time.monotonic(), m))
                if m["type"] == "live_ended":
                    self.ended.set()
                    return
        except Exception:
            self.ended.set()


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


def words(text: str) -> int:
    return len([w for w in text.split() if any(c.isalnum() for c in w)])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("turns", nargs="*", type=Path, help="one WAV per turn of the person")
    ap.add_argument("--make-case", type=Path, help="render the two-turn case into this folder")
    ap.add_argument("--expect", default="", help="the route of each turn, e.g. haru,agent")
    ap.add_argument("--persona", default=None, help="the persona of the scratch conversation")
    ap.add_argument("--language", default="de", choices=sorted(CASE))
    ap.add_argument("--gap", type=float, default=8.0, help="seconds of silence after each turn")
    ap.add_argument("--keep", action="store_true", help="keep the scratch conversation")
    args = ap.parse_args()
    if args.make_case:
        return make_case(args.make_case, args.language, args.persona)
    if not args.turns:
        ap.error("give the WAV of each turn, or --make-case")
    turns = [read_turn(p) for p in args.turns]
    rate = turns[0][1]
    if any(r != rate for _, r in turns):
        sys.exit("all turns need the same sample rate")
    expect = [e for e in args.expect.split(",") if e]

    cid = new_conversation(args.persona)
    try:  # the scratch conversation goes also when the check stops early
        return check(cid, turns, rate, expect, args.language, args.gap)
    finally:
        if args.keep:
            print(f"kept conversation {cid}")
        else:
            call("DELETE", f"/api/conversations/{cid}")


def check(
    cid: str,
    turns: list[tuple[bytes, int]],
    rate: int,
    expect: list[str],
    language: str,
    gap: float,
) -> int:
    """Stream the turns into a live dialogue in ``cid`` and judge what came back."""
    ws = socket()
    failures: list[str] = []
    try:
        rid = str(uuid.uuid4())
        live = {"type": "live", "id": rid, "rate": rate, "language": language}
        ws.send(json.dumps({**live, "conversation_id": cid}))
        while True:  # the model loads (a few seconds)
            m = json.loads(ws.recv())
            if m["type"] == "live_ready":
                break
            if m["type"] == "live_ended" or m["type"] == "error":
                sys.exit(f"the dialogue did not start: {m}")
        collector = Collector(ws)
        collector.start()
        marks: list[float] = []  # when each turn's audio ended
        for pcm, _ in turns:
            stream(ws, pcm, rate, 0)
            marks.append(time.monotonic())
            stream(ws, b"", rate, gap)
        ws.send(json.dumps({"type": "live_end", "id": rid}))
        collector.ended.wait(90)
        got = collector.got
    finally:
        ws.close()

    diag = [m for _, m in got if m["type"] == "diag"]
    start = next((d for d in diag if d["event"] == "start"), {})
    utterances = [d for d in diag if d["event"] == "utterance"]
    if not start:
        failures.append("no diagnostics came: is the token an admin's, and the hub new enough?")
    print(f"dialogue {start.get('dialogue')} on {start.get('node')}: model {start.get('model')}, "
          f"voice {start.get('voice')} (missing on the node: {start.get('voice_missing')}), "
          f"loaded in {start.get('load_ms')} ms")  # fmt: skip
    print(f"{'turn':>4} {'route':6} {'reason':16} {'speech':>7} {'whisper':>8} {'1st word':>9} "
          f"{'haru words':>10} {'agent':>6}  verdict")  # fmt: skip
    haru_spoke = agent_spoke = False
    for i, end in enumerate(marks):
        until = marks[i + 1] if i + 1 < len(marks) else float("inf")
        after = [m for t, m in got if end <= t < until]
        haru = " ".join(m["text"] for m in after if m["type"] == "live_audio" and m.get("text"))
        agent = sum(1 for m in after if m["type"] == "agent_audio")
        haru_spoke |= words(haru) > 0
        agent_spoke |= agent > 0
        u = utterances[i] if i < len(utterances) else {}
        verdict = []
        if words(haru) >= 2 and agent:
            verdict.append("two answers")
        if i < len(expect) and u.get("route") != expect[i]:
            verdict.append(f"expected {expect[i]}")
        failures += [f"turn {i + 1}: {v}" for v in verdict]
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

    end = next((d for d in diag if d["event"] == "end"), {})
    if end.get("gap_max_ms") is not None:  # how evenly Haru's frames reached the hub (#438)
        print(f"frames: {end.get('frames')} of {end.get('frame_ms')} ms, gap mean "
              f"{end.get('gap_mean_ms')} ms / max {end.get('gap_max_ms')} ms, "
              f"{end.get('late_frames')} late, behind real time at most "
              f"{end.get('lag_max_ms')} ms")  # fmt: skip

    messages = call("GET", f"/api/conversations/{cid}").get("messages", [])
    fragments = [m for m in messages if m.get("role") in ("user", "assistant")
                 and words(str(m.get("content") or "")) < FRAGMENT_WORDS]  # fmt: skip
    print(f"transcript: {len(messages)} messages, {len(fragments)} fragments")
    if fragments:
        failures.append(f"{len(fragments)} fragment(s) in the transcript")
    for f in failures:
        print("FAIL", f)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
