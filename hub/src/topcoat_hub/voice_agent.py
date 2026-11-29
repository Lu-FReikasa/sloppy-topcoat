"""The agent behind the live voice (D127 "Chosen way", issue #253): Haru-4B leads the talk; what
needs knowledge, the person's data or a tool is answered by the text agent of the chat, and its
answer is spoken in the persona's voice while Haru yields.

- **Which utterance needs the agent** is decided per finished utterance of the person (the hub's
  transcript, ``voice_dialogue.Segmenter`` + ``voice.transcribe``). It starts simple, as the issue
  asks: a question or a request that names something only the agent can know or do (a project, a
  note, a file, a node, a search …), or one that addresses Topcoat by name. Small talk stays
  Haru's. The time from the end of the utterance to the first spoken word of the answer is
  measured and sent to the client.
- **The answer is a turn of the chat** (``api/chat.voice_turn``): the utterance becomes the person's
  message, the agent answers with its tools and rules as if it was typed, and the answer is stored
  like every answer. Its text is spoken sentence by sentence (``voice.pieces``) as it is written.
- **Haru yields** while the answer plays: its frames are not passed on (it keeps listening) until
  the spoken answer has had time to play; then it takes over again.
- **A short filler** is spoken when the first sentence takes a while (a tool runs).
- **A spoken yes never confirms anything** (D15, D83): an answer that brings a card to confirm says
  so and names it; the person confirms it by click or key, never by voice. This module has no path
  to an approval.
"""

from __future__ import annotations

import asyncio
import logging
import re
import struct
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# the first sentence of an answer that takes longer than this gets a filler first
FILLER_AFTER = 1.5
FILLER = {"de": "Moment, ich schaue nach.", "en": "One moment, let me check."}
CARD = {
    "de": "Dafür liegt jetzt eine Karte auf dem Bildschirm: {what}. Bestätige sie dort mit einem "
    "Klick, ein gesprochenes Ja zählt nicht.",
    "en": "There is a card on the screen for this now: {what}. Confirm it there with a click, a "
    "spoken yes does not count.",
}
CARD_DEFAULT = {"de": "ein Vorschlag", "en": "a proposal"}
FAILED = {
    "de": "Das konnte ich gerade nicht nachsehen.",
    "en": "I could not look that up just now.",
}
WAV_HEADER = 44

# What only the agent can answer (its tools, the person's data): matches "Was steht im Projekt
# Umzug?", "wie viele Nodes laufen", "search the wiki for backups", "Topcoat, erinnere mich";
# rejects "wie geht's dir", "erzähl mir einen Witz". https://regex101.com/?flags=i&regex=%5Cb(projekt%7Cproject)
_AGENT_WORDS = re.compile(
    r"\b(topcoat|projekt\w*|project\w*|aufgabe\w*|task\w*|notiz\w*|note[sd]?|erinner\w*|remind\w*|"
    r"termin\w*|kalender\w*|calendar|datei\w*|file[sd]?|dokument\w*|document\w*|wiki|bericht\w*|"
    r"report\w*|issue\w*|node[s]?|rechner\w*|server\w*|modell\w*|model[s]?|gedächtnis|memory|"
    r"speicher\w*|such\w*|search\w*|nachseh\w*|nachschau\w*|schau\w* nach|look\w* up|check\w*|"
    r"prüf\w*|recherch\w*|research\w*|status|log[s]?|fehler\w*|error[s]?|einkauf\w*|liste\w*|"
    r"list[s]?|mail\w*|nachricht\w*|message[s]?)\b",
    re.IGNORECASE,
)
# A question or a request: matches "Was steht …?", "zeig mir …", "can you check …";
# rejects "Ich bin müde." https://regex101.com/?flags=i&regex=%5E(was%7Cwie)%5Cb
_ASKS = re.compile(
    r"\?|^\s*(topcoat\W+)?(was|wie|wo|wann|wer|welche\w*|warum|wieviel\w*|hast|kannst|könntest|"
    r"zeig\w*|sag\w*|such\w*|schau\w*|prüf\w*|erinner\w*|leg\w*|schreib\w*|mach\w*|starte?\w*|"
    r"what|how|where|when|who|which|why|do|does|did|can|could|show|tell|find|search|check|look|"
    r"remind|create|write|make|start)\b",
    re.IGNORECASE,
)


def needs_agent(text: str) -> bool:
    """Whether a finished utterance needs the text agent (knowledge, data, a tool)."""
    said = text.strip()
    if not said:
        return False
    if re.match(r"^\s*topcoat\b", said, re.IGNORECASE):
        return True  # addressed by name
    return bool(_ASKS.search(said)) and bool(_AGENT_WORDS.search(said))


def wav_seconds(wav: bytes) -> float:
    """How long a mono 16-bit WAV plays (0 for anything that is not one)."""
    if len(wav) <= WAV_HEADER or wav[:4] != b"RIFF":
        return 0.0
    rate = struct.unpack("<I", wav[24:28])[0]
    return (len(wav) - WAV_HEADER) / (2 * rate) if rate else 0.0


def card_of(message: dict[str, Any]) -> str | None:
    """What a report of the answer asks the person to confirm on its card, if anything: prepared
    changes or proposals with their buttons (the advice of a report alone confirms nothing)."""
    report = message.get("report") if isinstance(message, dict) else None
    if not isinstance(report, dict):
        return None
    if not (report.get("changes_for") or report.get("proposals_for")):
        return None
    proposal = report.get("proposal")
    if isinstance(proposal, dict) and proposal.get("text"):
        return str(proposal["text"])[:200]
    return ""


# ("delta", text), ("discard", ""), ("report", a report message), ("handover", ""), ("done", the
# stored answer), ("error", why)
Answer = Callable[[str], AsyncIterator[tuple[str, Any]]]
Speak = Callable[[str], Awaitable[bytes]]  # one piece -> its WAV in the persona's voice
Play = Callable[[bytes, str, int], Awaitable[None]]  # WAV, text, seq -> to the client


@dataclass
class Handoff:
    """One answer of the agent to one utterance, spoken while Haru yields."""

    answer: Answer
    speak: Speak
    play: Play
    language: str
    mute_until: float = 0.0  # Haru's frames are dropped until then (monotonic clock)
    played_until: float = 0.0  # when the client will have played all it got
    seq: int = 0
    first_word_ms: int | None = None
    spoken: list[str] = field(default_factory=list)

    def _lang(self) -> str:
        return self.language if self.language in FILLER else "en"

    def muted(self) -> bool:
        return time.monotonic() < self.mute_until

    async def _say(self, text: str, started: float, counts: bool = True) -> None:
        try:
            audio = await self.speak(text)
        except Exception as exc:  # the answer stays in the chat even when it cannot be spoken
            log.info("voice agent: a sentence was not spoken (%s)", exc)
            return
        now = time.monotonic()
        # the client plays what it gets one after the other: Haru waits until all of it is heard
        self.played_until = max(self.played_until, now) + wav_seconds(audio)
        if counts and self.first_word_ms is None:
            self.first_word_ms = int((now - started) * 1000)
        self.spoken.append(text)
        await self.play(audio, text, self.seq)
        self.seq += 1

    async def run(self, utterance: str, started: float | None = None) -> dict[str, Any]:
        """Ask, speak the answer as it comes, name a card; returns what the client is told."""
        from topcoat_hub.voice import pieces  # voice imports this module through voice_dialogue

        started = time.monotonic() if started is None else started
        self.mute_until = float("inf")  # Haru yields from the first moment on
        text, done, final, error = "", 0, None, None
        what: str | None = None
        filler_said = False

        async def filler() -> None:
            nonlocal filler_said
            await asyncio.sleep(FILLER_AFTER)
            if not self.spoken:
                filler_said = True
                await self._say(FILLER[self._lang()], started, counts=False)

        waiting = asyncio.create_task(filler())
        try:
            try:
                async for kind, value in self.answer(utterance):
                    if kind == "delta":
                        text += str(value)
                        parts = pieces(text)
                        for part in parts[done : max(len(parts) - 1, done)]:  # the last may go on
                            waiting.cancel()
                            await self._say(part, started)
                        done = max(done, len(parts) - 1)
                    elif kind == "discard":
                        text, done = "", 0
                    elif kind == "report":
                        found = card_of(value) if isinstance(value, dict) else None
                        if found is not None and not what:
                            what = found
                    elif kind == "handover" and what is None:
                        what = ""  # a prepared hand-over: it is sent only by a click
                    elif kind == "done":
                        final = value if isinstance(value, dict) else {}
                    elif kind == "error":
                        error = str(value)
            finally:
                waiting.cancel()
            source = str((final or {}).get("content") or text)
            for part in pieces(source)[done:]:
                await self._say(part, started)
            if error is not None and not self.spoken:
                await self._say(FAILED[self._lang()], started, counts=False)
            if what is not None:
                line = CARD[self._lang()].format(what=what or CARD_DEFAULT[self._lang()])
                await self._say(line, started, counts=False)
        finally:
            waiting.cancel()
            # Haru takes over once all of it was heard (at once when nothing was spoken), also
            # when the answer broke off: it must never stay muted for the rest of the dialogue
            self.mute_until = max(self.played_until, time.monotonic())
        out: dict[str, Any] = {"first_word_ms": self.first_word_ms, "filler": filler_said}
        if error is not None:
            out["error"] = error
        if what is not None:
            out["card"] = True
        return out
