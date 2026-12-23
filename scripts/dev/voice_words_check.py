"""What the recogniser hears: sentences with Topcoat's terms, spoken by the persona, read back.

Runs like ``voice_cascade_check.py`` (next to it on the hub host). Prints each sentence with what
was heard; nothing is asked and nothing is kept but the scratch conversation, which is deleted.

    voice_words_check.py [--language de] ["Sentence one." "Sentence two."]
"""

import argparse
import json
import sys
import time
from typing import Any

from voice_cascade_check import render
from voice_dialogue_check import call, new_conversation, socket

SENTENCES = [
    "Topcoat, welche Nodes sind gerade online?",
    "Welche Nodes sind gerade online?",
    "Welche Modelle sind gerade geladen?",
    "Starte bitte den Container Jellyfin neu.",
    "Zeig mir die Logs von Plex.",
    "Gibt es ein Update für Docker?",
    "Wie wird das Wetter morgen?",
    "Die Noten für das Klavierstück liegen auf dem Tisch.",
]
CHUNK = 3200


def heard(ws: Any, pcm: bytes, rate: int, language: str) -> str:
    ws.send(json.dumps({"type": "listen", "id": "u", "rate": rate, "language": language}))
    for i in range(0, len(pcm), CHUNK):
        ws.send(pcm[i : i + CHUNK])
    ws.send(json.dumps({"type": "end", "id": "u"}))
    while True:
        m = json.loads(ws.recv())
        if m["type"] == "transcript":
            return str(m["text"])
        if m["type"] == "error":
            sys.exit(f"voice.transcribe failed: {m['code']} {m['message']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--language", default="de")
    ap.add_argument("say", nargs="*", default=SENTENCES)
    args = ap.parse_args()
    ws = socket()
    cid = new_conversation(None)
    try:
        for text in args.say:
            pcm, rate = render(ws, cid, text)
            began = time.monotonic()
            got = heard(ws, pcm, rate, args.language)
            print(f"{text:56} {rate} Hz {time.monotonic() - began:4.1f} s  {got}")
        return 0
    finally:
        call("DELETE", f"/api/conversations/{cid}")


if __name__ == "__main__":
    sys.exit(main())
