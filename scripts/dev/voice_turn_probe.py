#!/usr/bin/env python3
"""How fast a text model answers a spoken turn, through the hub's /v1 route (run on the hub host).
Issue #489.

    voice_turn_probe.py MODEL NODE [--prefix-tokens N] [--turns K] [--lang de|en]

A voice agent's turn is: a long fixed prefix (system prompt and tool catalogue, ~16.6k tokens
today), the conversation so far, and one short new utterance. What the person hears first is the
first *sentence* of the answer, so this measures, per turn, streamed:

- ``ttft`` time to the first token,
- ``first`` time to the end of the first sentence (what a sentence-wise TTS can start speaking),
- ``prompt`` the prompt tokens the server reports, and ``cached`` the ones it reused (llama-server
  ``timings.cache_n``, when the server sends it).

Turn 1 pays the whole prefix; later turns show whether the prefix is reused from the KV cache (the
prefix must stay byte-identical between turns for that). Nothing spoken is sent: the utterances are
invented test sentences.

Unload the model afterwards if it was not loaded before. Environment as in
``model_speed_probe.py``: TOPCOAT_ENV_FILE (default ~/topcoat/deploy/hub.env), TOPCOAT_HUB_URL
(default https://127.0.0.1:8443).
"""

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.request
from pathlib import Path

ENV = Path(os.environ.get("TOPCOAT_ENV_FILE", "~/topcoat/deploy/hub.env")).expanduser()
URL = os.environ.get("TOPCOAT_HUB_URL", "https://127.0.0.1:8443") + "/v1/chat/completions"
CTX = ssl.create_default_context()
CTX.check_hostname, CTX.verify_mode = False, ssl.CERT_NONE

# the end of a sentence a TTS could speak: . ! ? : then a space or the end, after 2 words or more
SENTENCE_END = re.compile(r"\S+\s+\S+.*?[.!?:](\s|$)", re.S)

TURNS = {
    "de": [
        "Hallo, wie geht es dir heute?",
        "Was steht morgen in meinem Kalender?",
        "Kannst du mir kurz erklären, was ein Mixture-of-Experts-Modell ist?",
        "Danke, und wie warm wird es am Wochenende?",
    ],
    "en": [
        "Hi, how are you today?",
        "What is in my calendar tomorrow?",
        "Can you briefly explain what a mixture-of-experts model is?",
        "Thanks, and how warm will it be at the weekend?",
    ],
}


def _token() -> str:
    for line in ENV.read_text().splitlines():
        if line.startswith("TOPCOAT_DEV_ADMIN_TOKEN="):
            return line.split("=", 1)[1].strip().strip("'\"")
    sys.exit("TOPCOAT_DEV_ADMIN_TOKEN not found in the env file")


def prefix(tokens: int) -> str:
    """A fixed system prompt of about ``tokens`` tokens (~20 per line), the same on every turn."""
    lines = [
        "You are a voice assistant. Answer in short spoken sentences, the first one short. "
        "No lists, no markdown.",
        "The tool descriptions below are filler that stands in for the real tool catalogue.",
    ]
    lines += [
        f"Tool t{i}: reads record {i} of the person's data and returns it as plain text."
        for i in range(tokens // 20)
    ]
    return "\n".join(lines)


def first_sentence_at(text: str) -> bool:
    return SENTENCE_END.match(text) is not None


def turn(model: str, messages: list[dict], max_tokens: int) -> dict:
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.3,
            "stream": True,
            "cache_prompt": True,
            "stream_options": {"include_usage": True},
        }
    ).encode()
    req = urllib.request.Request(URL, data=body, method="POST")  # noqa: S310
    req.add_header("Authorization", f"Bearer {_token()}")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "text/event-stream")
    start = time.monotonic()
    ttft = first = None
    text = ""
    usage: dict = {}
    timings: dict = {}
    with urllib.request.urlopen(req, context=CTX, timeout=1500) as r:  # noqa: S310
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            event = json.loads(data)
            usage = event.get("usage") or usage
            timings = event.get("timings") or timings
            for choice in event.get("choices") or []:
                piece = (choice.get("delta") or {}).get("content") or ""
                if piece and ttft is None:
                    ttft = time.monotonic() - start
                text += piece
                if first is None and first_sentence_at(text):
                    first = time.monotonic() - start
    total = time.monotonic() - start
    return {
        "ttft": ttft,
        "first": first if first is not None else total,
        "total": total,
        "text": text,
        "prompt": usage.get("prompt_tokens"),
        "cached": timings.get("cache_n"),
    }


def _s(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}s"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("model")
    ap.add_argument("node")
    ap.add_argument("--prefix-tokens", type=int, default=16000)
    ap.add_argument("--turns", type=int, default=4)
    ap.add_argument("--lang", choices=sorted(TURNS), default="de")
    ap.add_argument("--max-tokens", type=int, default=120)
    args = ap.parse_args(argv[1:])
    target = f"{args.model}@{args.node}"
    messages = [{"role": "system", "content": prefix(args.prefix_tokens)}]
    utterances = (TURNS[args.lang] * ((args.turns // len(TURNS[args.lang])) + 1))[: args.turns]
    print(f"{target} prefix~{args.prefix_tokens}tok lang={args.lang}")
    for n, said in enumerate(utterances, 1):
        messages.append({"role": "user", "content": said})
        r = turn(target, messages, args.max_tokens)
        messages.append({"role": "assistant", "content": r["text"]})
        print(
            f"turn {n}: ttft={_s(r['ttft'])} first={_s(r['first'])} total={_s(r['total'])} "
            f"prompt={r['prompt']} cached={r['cached']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
