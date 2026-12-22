#!/usr/bin/env python3
"""Let a local model read every view of a GUI census (web/scripts/gui-census.mjs) and say what is
too much, unclear or hidden. One request per view through the hub's /v1 gateway, so the model runs
on a node like any other request; the answers go into <census>/findings.md.

    BASE=https://127.0.0.1:18443 TC_TOKEN=... python scripts/dev/gui-census-review.py <census dir> [MODEL]

scripts/dev/gui-census.sh review <census dir> [MODEL] sets BASE and TC_TOKEN (port forward, token read
on the hub host). The census holds real data of the hub: findings.md stays next to it, outside the repo.
"""

import json
import os
import ssl
import sys
import time
import urllib.request
from pathlib import Path

PROMPT = """Du prüfst eine Ansicht der Web-GUI „Topcoat“ (Steuerzentrale für lokale KI im Heimnetz,
ein Benutzer, Desktop-Bildschirm). Unten steht der Barrierefreiheits-Baum der Ansicht
(Rolle "Name"), Einrückung = Verschachtelung, dazu Zählungen und Layout-Befunde.

Antworte auf Deutsch, knapp, genau in diesem Format:
ZWECK: <ein Satz: wofür ist die Ansicht da>
HAUPTAKTION: <die eine Aktion, die hier am häufigsten gebraucht wird, und ob sie sofort sichtbar ist>
ZU VIEL: <bis zu 5 Punkte: Bedienelemente, die für den Zweck nicht nötig sind oder sich wiederholen (mit Anzahl)>
UNKLAR: <bis zu 5 Punkte: Beschriftungen, die man nicht versteht, die doppelt sind oder Englisch/Deutsch mischen>
VERSTECKT: <bis zu 3 Punkte: Wichtiges, das schwer zu finden ist>
VORSCHLAG: <bis zu 3 konkrete Änderungen, die die Ansicht einfacher machen>
NOTE: <1-5, 5 = klar und minimal>
"""

MAX_CHARS = int(os.environ.get("MAX_CHARS", "18000"))


def ask(base: str, token: str, model: str, text: str) -> str:
    body = {
        "model": model,
        "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
        "temperature": 0.2,
        # a thinking model spends most of it before the answer (Gemma 4: 900 gave empty answers)
        "max_tokens": int(os.environ.get("MAX_TOKENS", "4000")),
    }
    req = urllib.request.Request(
        f"{base}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    ctx = ssl.create_default_context()  # the hub's own certificate through a forwarded port
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, context=ctx, timeout=900) as r:
        choice = json.load(r)["choices"][0]
    content = (choice["message"].get("content") or "").strip()
    return content or f"(leere Antwort, finish_reason={choice.get('finish_reason')})"


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    census = Path(sys.argv[1])
    model = sys.argv[2] if len(sys.argv) > 2 else "gemma-4-26B-A4B-it-UD-Q2_K_XL"
    base, token = os.environ["BASE"].rstrip("/"), os.environ["TC_TOKEN"]
    views = json.loads((census / "views.json").read_text(encoding="utf-8"))
    out = census / "findings.md"
    done = out.read_text(encoding="utf-8") if out.exists() else ""
    with out.open("a", encoding="utf-8") as f:
        if not done:
            f.write(f"# Befunde je Ansicht ({model})\n\n")
        for v in views:
            if v["variant"] != views[0]["variant"]:
                continue  # one reading per view: the other sizes and languages show the same controls
            head = f"## {v['key']}"
            if head + "\n" in done:
                continue  # a rerun goes on where the last one stopped
            tree = (census / f"{v['name']}.txt").read_text(encoding="utf-8")
            if len(tree) > MAX_CHARS:
                tree = tree[:MAX_CHARS] + f"\n… ({len(tree) - MAX_CHARS} Zeichen abgeschnitten)"
            t0 = time.monotonic()
            try:
                answer = ask(base, token, model, tree)
            except Exception as e:  # one view that fails does not stop the others
                answer = f"(Fehler: {e})"
            secs = time.monotonic() - t0
            f.write(
                f"{head}\n_{v['buttons']} Knöpfe, {v['fields']} Felder, {v['selects']} Auswahlen, {secs:.0f} s_\n\n{answer}\n\n"
            )
            f.flush()
            print(f"{v['name']}: {secs:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
