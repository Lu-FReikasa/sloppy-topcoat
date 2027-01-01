"""The chat's answer to "woran arbeitet node-b?" (live 2026-12-29: a helper looked only in the
knowledge base and named a stale project entry while a research was running on the machine). The
hub knows what runs ("Gerade läuft", overview_running.py): fixed wording, no agent run, no model.
It tells the person's own work only."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime

from topcoat_hub import chat_tools
from topcoat_hub.running_item import Running

QUESTION_MAX_CHARS = 120
_NOW = r"(?:\s+(?:gerade|jetzt|aktuell|momentan|derzeit|denn|eigentlich|noch|so))*"
_EN_NOW = r"(?:\s+(?:right now|now|currently|at the moment))?"
# the whole message must be this one question: "was macht node-b so langsam?" is another one
_ASKS = re.compile(
    rf"(?:(?:hey|hallo|hi)\s+)?(?:topcoat\W+)?(?:"
    rf"(?:woran|an was|was)\s+(?:arbeitet|rechnet|macht|tut){_NOW}\s+§{_NOW}"
    rf"(?:\s+(?:gerade|dran))?"
    rf"|was läuft{_NOW}\s+(?:auf|bei)\s+§{_NOW}"
    rf"|what(?:'s| is)\s+§\s+(?:working on|doing|computing){_EN_NOW}"
    rf"|what(?:'s| is)\s+running\s+on\s+§{_EN_NOW}"
    rf")\s*[?.!]*"
)


def asks(text: str, node_names: Iterable[str]) -> str | None:
    """The node the message asks about, when it is only the question what it works on."""
    low = " ".join(text.casefold().split())
    if not 0 < len(low) <= QUESTION_MAX_CHARS:
        return None
    names = sorted(node_names, key=len, reverse=True)
    for name in names:  # a whole name first: "geonosis" is not "dev-geonosis"
        if _asked(low, name.casefold()):
            return name
    tails = [n for n in names if chat_tools.names_a_node(low, [n])]
    found = [n for n in tails if _asked(low, n.casefold().rsplit("-", 1)[-1])]
    return found[0] if len(found) == 1 else None


def _asked(low: str, said: str) -> bool:
    """Is the message the question, with ``said`` as the machine's name (not a part of one)?"""
    at = re.search(rf"(?<![\w-]){re.escape(said)}(?![\w-])", low)
    return at is not None and bool(_ASKS.fullmatch(low[: at.start()] + "§" + low[at.end() :]))


def text(entries: Sequence[Running], node: str, language: str, now: datetime) -> str:
    """One line per piece of the person's work on ``node``."""
    de = language == "de"
    lines = []
    for e in entries:
        waits = e.reason is not None
        where = {*e.nodes, str((e.step or {}).get("node") or ""), str((e.reason or {}).get("node"))}
        if e.ended or node not in where:
            continue
        notes = [("wartet" if de else "waiting") if waits else ("läuft" if de else "running")]
        if e.since is not None:
            minutes = max(int((now - e.since).total_seconds() // 60), 0)
            notes.append(f"seit {minutes} Min." if de else f"for {minutes} min")
        if e.percent is not None:
            notes.append(f"{e.percent} %")
        lines.append(f"- {e.title} ({', '.join(notes)})")
    if not lines:
        if de:
            return f"Auf {node} läuft gerade keine Arbeit von dir."
        return f"No work of yours is running on {node} right now."
    head = f"Auf {node} gerade von dir:" if de else f"Your work on {node} right now:"
    return "\n".join([head, *lines])
