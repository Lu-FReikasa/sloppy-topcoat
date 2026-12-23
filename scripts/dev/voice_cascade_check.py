#!/usr/bin/env python3
"""Talk to the live hub with the assistant alone answering (D127, route ``cascade``) and measure it.

Runs like ``voice_dialogue_check.py`` (next to it and hubapi.py, with the hub's own Python, e.g.
inside the hub container; the token is read from hub.env and never printed). It makes a scratch
conversation "TEST voice check", speaks a few test sentences (rendered with ``voice.speak``) into a
live talk at real time and checks that

- nothing is spoken before the person asked, and nothing more once an answer has ended,
- every sentence gets one answer of the agent,
- a sentence spoken into an answer stops it (``playback`` stop) and is answered.

It prints per turn how long the reader took and the time from the end of the sentence to the first
spoken word. ``--show`` prints the spoken test answers, too. The conversation is deleted afterwards
unless ``--keep``. An echo cannot be tested here: there is no loudspeaker.

    voice_cascade_check.py [--show] [--quiet 6] [--say "Sentence one." "Sentence two."]
"""

import argparse
import json
import sys
import time
import uuid
import wave
from io import BytesIO
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from voice_dialogue_check import Collector, call, new_conversation, played_until, socket, stream

SENTENCES = [
    "Hallo, wie geht es dir heute?",
    "Wie viele Tage hat ein Schaltjahr?",
    "Topcoat, welche Nodes sind gerade online?",
]
# told at length, so there is something to cut into
LONG = "Erzähl mir bitte ausführlich etwas über den Herbst."
CUT = "Nein, erzähl mir lieber etwas über den Winter."
ANSWER_WAIT_S = 90.0
CUT_AFTER_S = 1.5  # this long after the answer's first sentence came


def render(ws: Any, cid: str, text: str) -> tuple[bytes, int]:
    """The sentence as the persona speaks it, as raw PCM."""
    ws.send(json.dumps({"type": "speak", "id": "r", "text": text, "conversation_id": cid}))
    pcm, rate = b"", 0
    while True:
        m = json.loads(ws.recv())
        if m["type"] == "audio":
            with wave.open(BytesIO(ws.recv())) as w:
                rate = w.getframerate()
                pcm += w.readframes(w.getnframes())
        elif m["type"] == "spoken":
            return pcm, rate
        elif m["type"] == "error":
            sys.exit(f"voice.speak failed: {m['code']} {m['message']}")


class Check:
    def __init__(self, ws: Any, collector: Collector, rate: int, show: bool) -> None:
        self.ws, self.collector, self.rate, self.show = ws, collector, rate, show
        self.failures: list[str] = []

    def since(self, at: float, kind: str) -> list[dict[str, Any]]:
        return [m for t, m in list(self.collector.got) if t >= at and m["type"] == kind]

    def wait(self, at: float, kind: str) -> bool:
        """Keep the microphone open until a message of ``kind`` came after ``at``."""
        end = time.monotonic() + ANSWER_WAIT_S
        while not self.since(at, kind):
            if time.monotonic() > end or self.collector.ended.is_set():
                return False
            stream(self.ws, b"", self.rate, 0.2)
        return True

    def say(self, name: str, pcm: bytes, cut: bool = False) -> None:
        """One sentence of the person; ``cut``: leave while the answer to it still plays."""
        stream(self.ws, pcm, self.rate, 0)
        at = time.monotonic()
        if not self.wait(at, "agent_audio" if cut else "agent_answer"):
            self.failures.append(f"{name}: no answer within {ANSWER_WAIT_S:.0f} s")
            return
        if cut:
            stream(self.ws, b"", self.rate, CUT_AFTER_S)
        else:
            until = played_until(self.collector.got, at) or 0.0
            stream(self.ws, b"", self.rate, max(0.0, until - time.monotonic()) + 1.0)
        self.report(name, at)

    def report(self, name: str, at: float) -> None:
        heard = [d for d in self.since(at, "diag") if d["event"] == "utterance"]
        answers = self.since(at, "agent_answer")
        spoken = [m["text"] for m in self.since(at, "agent_audio")]
        a = answers[-1] if answers else {}
        print(f"{name:12} route {[u.get('route') for u in heard]} read "
              f"{heard[0].get('read_ms') if heard else '-'} ms, first word "
              f"{a.get('first_word_ms', '-')} ms, filler {a.get('filler', '-')}, "
              f"{len(spoken)} pieces, {a.get('background') or a.get('error') or 'ok'}")  # fmt: skip
        if self.show:
            print("             " + " | ".join(spoken))
        if not answers and name != "long":
            self.failures.append(f"{name}: not answered")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--say", nargs="+", default=SENTENCES, help="the sentences of the person")
    ap.add_argument("--quiet", type=float, default=6.0, help="seconds of silence at both ends")
    ap.add_argument("--language", default="de")
    ap.add_argument("--no-cut", action="store_true", help="leave out the cut into an answer")
    ap.add_argument("--show", action="store_true", help="print what was spoken")
    ap.add_argument("--keep", action="store_true", help="keep the scratch conversation")
    args = ap.parse_args()
    cid = new_conversation(None)
    ws = socket()
    try:
        texts = [*args.say, *([] if args.no_cut else [LONG, CUT])]
        sounds = [render(ws, cid, t) for t in texts]
        rate = sounds[0][1]
        rid = str(uuid.uuid4())
        live = {"type": "live", "id": rid, "rate": rate, "language": args.language}
        ws.send(json.dumps({**live, "conversation_id": cid}))
        first = json.loads(ws.recv())
        while first["type"] == "diag":
            first = json.loads(ws.recv())
        if first["type"] != "live_ready":
            sys.exit(f"the talk did not start: {first}")
        collector = Collector(ws)
        collector.start()
        check = Check(ws, collector, rate, args.show)
        began = time.monotonic()
        stream(ws, b"", rate, args.quiet)
        if check.since(began, "agent_audio") or check.since(began, "live_audio"):
            check.failures.append("something was spoken before the person said a word")
        for i in range(len(args.say)):
            check.say(f"turn {i + 1}", sounds[i][0])
        if not args.no_cut:
            check.say("long", sounds[-2][0], cut=True)
            at = time.monotonic()
            check.say("cut", sounds[-1][0])
            if not any(m["action"] == "stop" for m in check.since(at, "playback")):
                check.failures.append("speaking into the answer did not stop it")
        at = time.monotonic()
        stream(ws, b"", rate, args.quiet)
        if check.since(at, "agent_audio") or check.since(at, "live_audio"):
            check.failures.append("something was spoken after the last answer had ended")
        ws.send(json.dumps({"type": "live_end", "id": rid}))
        if not collector.ended.wait(15):
            check.failures.append("the talk did not end")
    finally:
        ws.close()
        if args.keep:
            print(f"kept conversation {cid}")
        else:
            call("DELETE", f"/api/conversations/{cid}")
    for f in check.failures:
        print("FAIL", f)
    print("failed" if check.failures else "passed")
    return 1 if check.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
