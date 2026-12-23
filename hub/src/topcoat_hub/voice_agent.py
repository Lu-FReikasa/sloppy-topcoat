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
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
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
# an answer whose first sentence takes longer goes on in the background (the default of the live
# setting ``voice_background_after_seconds``)
BACKGROUND = {
    "de": "Das dauert etwas. Ich melde mich, wenn es fertig ist.",
    "en": "This takes a while. I will get back to you when it is done.",
}
READY = {"de": "Die Antwort von eben ist da.", "en": "The answer from before is ready."}
DETAILS = {"de": "Den Rest findest du im Chat.", "en": "You find the rest in the chat."}
SUMMARY_PIECES = 2  # the sentences of a late answer that are spoken; the rest stays in the chat

# What only the agent can answer (its tools, the person's data): matches "Was steht im Projekt
# Umzug?", "wie viele Nodes laufen", "search the wiki for backups", "Topcoat, erinnere mich";
# rejects "wie geht's dir", "erzähl mir einen Witz". https://regex101.com/?flags=i&regex=%5Cb(projekt%7Cproject)
_AGENT_PATTERNS = (
    r"topcoat",
    r"projekt\w*",
    r"project\w*",
    r"aufgabe\w*",
    r"task\w*",
    r"notiz\w*",
    r"note[sd]?",
    r"erinner\w*",
    r"remind\w*",
    r"termin\w*",
    r"kalender\w*",
    r"calendar",
    r"datei\w*",
    r"file[sd]?",
    r"dokument\w*",
    r"document\w*",
    r"wiki",
    r"handbuch\w*",
    r"handbook",
    r"bericht\w*",
    r"report\w*",
    r"issue\w*",
    r"node[s]?",
    r"rechner\w*",
    r"server\w*",
    r"container\w*",
    r"docker",
    r"internet",
    r"web",
    r"verwaltung\w*",
    r"agent\w*",
    r"anfrage\w*",
    r"request[s]?",
    r"über mich",
    r"about me",
    r"modell\w*",
    r"model[s]?",
    r"gedächtnis",
    r"memory",
    r"speicher\w*",
    r"such\w*",
    r"search\w*",
    r"nachseh\w*",
    r"nachschau\w*",
    r"schau\w* nach",
    r"look\w* up",
    r"check\w*",
    r"prüf\w*",
    r"recherch\w*",
    r"research\w*",
    r"status",
    r"log[s]?",
    r"fehler\w*",
    r"error[s]?",
    r"einkauf\w*",
    r"liste\w*",
    r"list[s]?",
    r"mail\w*",
    r"nachricht\w*",
    r"message[s]?",
    r"sheet[s]?",
    r"[ck]apo\w*",
    r"transpon\w*",
    r"transpos\w*",
    r"halbt[oö]n\w*",
    r"semitone[s]?",
    r"akkord\w*",
    r"chord[s]?",
)
_AGENT_WORDS = re.compile(r"\b(" + "|".join(_AGENT_PATTERNS) + r")\b", re.IGNORECASE)
# each pattern on its own, with the name the diagnostics give it (never the person's own word)
_AGENT_RULES = tuple(
    (re.compile(rf"^(?:{p})$", re.IGNORECASE), re.sub(r"\\w\*|\[\w+\]\?", "", p))
    for p in _AGENT_PATTERNS
)
# A question or a request: matches "Was steht …?", "zeig mir …", "can you check …", also after a
# filler ("und wie viele …", "ok, zeig mal …"); rejects "Ich bin müde.", and "so mache ich das"
# (a verb with "ich"/"wir" right after it tells, it does not ask)
# https://regex101.com/?flags=i&regex=%5E(was%7Cwie)%5Cb
_ASKS = re.compile(
    r"\?|^\s*(topcoat\W+)?((und|jetzt|now|also|ok(ay)?|ähm?|äh|hm+|na|so|hey|hallo|hi|ja|nein|achso|"
    r"and|well|um|uh|yes|no)\W+){0,3}((was|wie|wo|wann|wer|welche\w*|warum|wieviel\w*|what|how|"
    r"where|when|who|which|why)\b|(hast|kannst|könntest|zeig\w*|sag\w*|such\w*|schau\w*|"
    r"prüf\w*|erinner\w*|leg\w*|schreib\w*|mach\w*|starte?\w*|do|does|did|can|could|show|"
    r"setz\w*|änder\w*|transpon\w*|entfern\w*|streich\w*|ersetz\w*|set|change|transpose|"
    r"remove|replace|"
    # the short form of a request that goes on ("und jetzt Kapo 3")
    r"[ck]apo\W+((auf|to|at)\W+)?(\d|null|eins|zwei|drei|vier|fünf|sechs|sieben|zero|one|two|"
    r"three|four|five|six|seven)|"
    r"tell|find|search|check|look|remind|create|write|make|start|"
    # a yes/no question whose "?" the transcript lost ("hat der Verwaltungsagent schon geantwortet")
    r"hat|haben|ist|sind|gibt|gab|läuft|laufen|has|have|is|are)\b(?!\W+(ich|wir)\b))",
    re.IGNORECASE,
)
# A request in mid-sentence (or one whose start was lost: "… rausfinden, was die Nodes machen"):
# matches "ich möchte wissen, wie …", "Clipper, kannst du mal …",
# "I want to know if …"; rejects "ich weiß nicht", "das musst du wissen", "ich bin erfahren".
_REQUESTS = re.compile(
    r"\b(kannst du|könntest du|würdest du|magst du|kann man|bitte|herausfind\w*|rausfind\w*|"
    r"find\w* (\w+ )?raus|(möchte|will|wollte|würde gerne?|wüsste gerne?)\W+(\w+\W+){0,3}"
    r"(wissen|erfahren)|nachseh\w*|nachschau\w*|nachguck\w*|"
    r"schau\w* (mal )?nach|zeig\w* mir|sag\w* mir|gib mir|überprüf\w*|"
    r"can you|could you|would you|please|find out|want to know|like to know|wanna know|tell me|"
    r"show me|let me know|look up|look into)\b",
    re.IGNORECASE,
)
# A spoken yes to go ahead ("Ja, tu das bitte.", "ok, mach das", "yes please, go ahead"): every
# word is one of these, and one of the first group is there. It is never the yes of a card (D15,
# D83): it only hands a request the person said before to the agent, which asks by card.
_YES = {"ja", "jo", "jap", "jep", "jawohl", "gern", "gerne", "bitte", "klar", "genau", "okay",
        "ok", "yes", "yeah", "yep", "sure", "please", "mach", "macht", "mache", "tu", "tut",
        "tue", "los", "ahead"}  # fmt: skip
_YES_FILL = {"das", "es", "mal", "doch", "dann", "schon", "sehr", "natürlich", "auf", "jeden",
             "fall", "do", "it", "that", "go", "then", "of", "course", "thanks", "danke", "und",
             "and", "sicher", "nach", "schau", "check"}  # fmt: skip
MAX_YES_WORDS = 6


def topic_rule(text: str) -> str | None:
    """The name of the rule whose word in ``text`` names something only the agent can answer, or
    ``None``; named after the pattern, so the diagnostics never carry the person's own word."""
    found = _AGENT_WORDS.search(text)
    if found is None:
        return None
    word = found.group(1)
    return next((name for pattern, name in _AGENT_RULES if pattern.match(word)), "word")


def agent_reason(text: str) -> str | None:
    """Why a finished utterance needs the text agent (knowledge, data, a tool), or ``None`` when it
    does not: ``wake`` (addressed by name) or ``rule:<pattern>``, named after the pattern that
    matched, so the diagnostics never carry the person's own words."""
    said = text.strip()
    if not said:
        return None
    if re.match(r"^\s*topcoat\b", said, re.IGNORECASE):
        return "wake"
    rule = topic_rule(said)
    if rule is None or not (_ASKS.search(said) or _REQUESTS.search(said)):
        return None
    return f"rule:{rule}"


def is_confirmation(text: str) -> bool:
    """Whether an utterance only says "yes, do it" (to what was said before)."""
    said = re.findall(r"[^\W\d_]+", text.lower())
    if not said or len(said) > MAX_YES_WORDS:
        return False
    return any(w in _YES for w in said) and all(w in _YES or w in _YES_FILL for w in said)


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
    waits = report.get("proposals_for") and not report.get("proposals_decided")
    if not (report.get("changes_for") or waits):
        return None
    proposal = report.get("proposal")
    if isinstance(proposal, dict) and proposal.get("text"):
        return str(proposal["text"])[:200]
    return ""


# ("run", the message being written), ("delta", text), ("discard", ""), ("report", a report
# message), ("order", ""), ("done", the stored answer), ("error", why)
Answer = Callable[[str], AsyncIterator[tuple[str, Any]]]
Speak = Callable[[str], Awaitable[bytes]]  # one piece -> its WAV in the persona's voice
Play = Callable[[bytes, str, int], Awaitable[None]]  # WAV, text, seq -> to the client
# the answer of a turn that went to the background is ready: (what was asked, what is told)
Later = Callable[[str, dict[str, Any]], Awaitable[None]]


Played = tuple[float, float, str]  # one piece at the client: (from, to, text)


def around(times: Iterable[Played], at: float, to: float = 0.0) -> list[Played]:
    """The pieces that play around ``at``, or from there until ``to`` (the client plays a little
    later than it is sent)."""
    return [t for t in times if t[0] < max(at + 1.0, to) and t[1] > at - 0.5]


class _Gone(Exception):
    """The dialogue ended before a late answer had the floor: it is told another way."""


@dataclass
class Floor:
    """What the hand-overs of one dialogue share: one speaks at a time, and the client plays all
    they sent one after the other (so Haru yields until the last of it is heard)."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    until: float = 0.0  # monotonic clock
    # what they sent and when it plays, for a player that is never held. All of a dialogue: a long
    # answer is sent much faster than it plays, and an utterance may be read minutes later
    played: list[Played] = field(default_factory=list)
    queued: float = 0.0  # when the client has played the speech model's frames it got

    def queue(self, seconds: float) -> None:
        """The client got a frame of the speech model: an answer plays after it."""
        self.queued = max(self.queued, time.monotonic()) + seconds


@dataclass
class Handoff:
    """One answer of the agent to one utterance, spoken while Haru yields.

    An answer whose first sentence has not come after ``background_after`` seconds (0 = never)
    goes on in the background (D127, the maintainer's note of 2026-12-04): the voice says once that
    it will report back, Haru gets the floor again, and the chat turn runs on (it is a run of the
    hub and does not need the voice to wait). When it ends, :attr:`later` announces it in the voice
    (its first sentences, the rest stays in the chat) while the dialogue is live, else ``told``
    leaves a note in the person's inbox."""

    answer: Answer
    speak: Speak
    play: Play
    language: str
    mute_until: float = 0.0  # Haru's frames are dropped until then (monotonic clock)
    played_until: float = 0.0  # when the client will have played all it got
    seq: int = 0
    first_word_ms: int | None = None
    spoken: list[str] = field(default_factory=list)
    background_after: float = 0.0
    live: Callable[[], bool] = lambda: True  # is the dialogue still going on?
    told: Later | None = None  # the dialogue is over: tell the person another way
    floor: Floor = field(default_factory=Floor)
    filler_after: float | None = None  # None: FILLER_AFTER
    max_pieces: int = 0  # sentences of the answer that are spoken, the rest is in the chat (0: all)
    background: bool = False  # the answer went on in the background
    announcing: bool = False  # a late answer is being told now
    message_id: int | None = None  # the chat's message that is being written
    later: asyncio.Task[dict[str, Any] | None] | None = None
    # what the answer brought so far
    _text: str = ""
    _done: int = 0
    _final: dict[str, Any] | None = None
    _error: str | None = None
    _what: str | None = None
    _first: asyncio.Event = field(default_factory=asyncio.Event)
    _parts: int = 0  # sentences of the answer spoken so far
    _cut: bool = False  # there were more than ``max_pieces``
    # when each piece plays at the client: (from, to, text)
    _times: list[Played] = field(default_factory=list)

    def _lang(self) -> str:
        return self.language if self.language in FILLER else "en"

    def muted(self) -> bool:
        return time.monotonic() < self.mute_until

    def heard(self, at: float) -> str:
        """What the person had heard by ``at``: the pieces of which at least half was played."""
        return " ".join(text for start, end, text in self._times if (start + end) / 2 <= at)

    def saying(self, at: float, to: float = 0.0) -> str:
        """The pieces that play around ``at``, or from there until ``to``."""
        return " ".join(text for _, _, text in around(self._times, at, to))

    def cut(self, at: float) -> None:
        """The player was emptied at ``at``: what was to come was never played."""
        self._times = [
            (start, min(end, at), text) for start, end, text in self._times if start < at
        ]

    def shift(self, since: float, by: float) -> None:
        """The player stood still for ``by`` seconds from ``since`` on: the rest plays later."""
        if self.played_until <= since:
            return
        self.played_until += by
        self._times = [
            (start + by if start >= since else start, end + by if end > since else end, text)
            for start, end, text in self._times
        ]

    async def _speak_part(self, part: str, started: float) -> None:
        """One sentence of the answer itself, as long as there is room for it."""
        if self.max_pieces and self._parts >= self.max_pieces:
            self._cut = True
            return
        self._parts += 1
        await self._say(part, started)

    async def _say(
        self, text: str, started: float, counts: bool = True, aside: bool = False
    ) -> None:
        """Speak one piece. While the answer runs in the background only what is said ``aside``
        of it (the line that it went there, the announcement) is played."""
        try:
            audio = await self.speak(text)
        except Exception as exc:  # the answer stays in the chat even when it cannot be spoken
            log.info("voice agent: a sentence was not spoken (%s)", exc)
            return
        if self.background and not aside:
            return  # a sentence that was being voiced when the answer went to the background
        now = time.monotonic()
        # the client plays what it gets one after the other: Haru waits until all of it is heard
        begins = max(self.played_until, self.floor.until, self.floor.queued, now)
        self.played_until = begins + wav_seconds(audio)
        self._times.append((begins, self.played_until, text))
        self.floor.played.append((begins, self.played_until, text))
        self.floor.until = self.played_until
        if counts and self.first_word_ms is None:
            self.first_word_ms = int((now - started) * 1000)
            self._first.set()
        self.spoken.append(text)
        await self.play(audio, text, self.seq)
        self.seq += 1

    async def _consume(self, utterance: str, started: float, waiting: asyncio.Task[None]) -> None:
        """Read the answer to its end; speak its sentences as they come unless it went on in
        the background."""
        from topcoat_hub.voice import pieces  # voice imports this module through voice_dialogue

        async for kind, value in self.answer(utterance):
            if kind == "delta":
                self._text += str(value)
                if self.background:
                    continue
                parts = pieces(self._text)  # the last of them may go on
                for part in parts[self._done : max(len(parts) - 1, self._done)]:
                    waiting.cancel()
                    await self._speak_part(part, started)
                    if self.background:
                        break
                self._done = max(self._done, len(parts) - 1)
            elif kind == "discard":
                self._text, self._done = "", 0
            elif kind == "report":
                found = card_of(value) if isinstance(value, dict) else None
                if found is not None and not self._what:
                    self._what = found
            elif kind == "order" and self._what is None:
                self._what = ""  # a prepared order: it goes out only by a click (D142)
            elif kind == "run":
                self.message_id = int(value)
            elif kind == "done":
                self._final = value if isinstance(value, dict) else {}
            elif kind == "error":
                self._error = str(value)

    def _source(self) -> str:
        return str((self._final or {}).get("content") or self._text)

    async def _close(self, started: float) -> None:
        """The rest of the answer, a word when it failed, and the card to click."""
        from topcoat_hub.voice import pieces

        for part in pieces(self._source())[self._done :]:
            await self._speak_part(part, started)
        if self._cut:
            await self._say(DETAILS[self._lang()], started, counts=False)
        if self._error is not None and not self.spoken:
            await self._say(FAILED[self._lang()], started, counts=False)
        if self._what is not None:
            line = CARD[self._lang()].format(what=self._what or CARD_DEFAULT[self._lang()])
            await self._say(line, started, counts=False)

    def _outcome(self, filler: bool) -> dict[str, Any]:
        out: dict[str, Any] = {"first_word_ms": self.first_word_ms, "filler": filler}
        if self._error is not None:
            out["error"] = self._error
        if self._what is not None:
            out["card"] = True
        return out

    async def run(self, utterance: str, started: float | None = None) -> dict[str, Any]:
        """Ask, speak the answer as it comes, name a card; returns what the client is told."""
        started = time.monotonic() if started is None else started
        self.mute_until = float("inf")  # Haru yields from the first moment on
        filler_said = False

        async def filler() -> None:
            nonlocal filler_said
            await asyncio.sleep(FILLER_AFTER if self.filler_after is None else self.filler_after)
            if not self.spoken:
                filler_said = True
                await self._say(FILLER[self._lang()], started, counts=False)

        waiting: asyncio.Task[None] | None = None
        work: asyncio.Task[None] | None = None
        try:
            # a late answer that is being announced finishes first (it is short): two answers
            # never speak into each other
            async with self.floor.lock:
                waiting = asyncio.create_task(filler())
                work = asyncio.create_task(self._consume(utterance, started, waiting))
                if self.background_after > 0:
                    first = asyncio.create_task(self._first.wait())
                    try:
                        done, _ = await asyncio.wait(
                            {work, first},
                            timeout=self.background_after,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                    finally:
                        first.cancel()
                    if not done:  # no first sentence yet: the answer goes on in the background
                        self.background = True
                        waiting.cancel()
                        await self._say(BACKGROUND[self._lang()], started, counts=False, aside=True)
                        self.later = asyncio.create_task(self._later(utterance, work))
                        return {**self._outcome(filler_said), "background": "moved"}
                await work
                waiting.cancel()
                await self._close(started)
        except BaseException:
            if work is not None:
                work.cancel()
            raise
        finally:
            if waiting is not None:
                waiting.cancel()
            # Haru takes over once all of it was heard (at once when nothing was spoken), also
            # when the answer broke off: it must never stay muted for the rest of the dialogue
            self.mute_until = max(self.played_until, time.monotonic())
        return self._outcome(filler_said)

    async def _later(self, utterance: str, work: asyncio.Task[None]) -> dict[str, Any] | None:
        """Wait for the answer that went to the background and announce it: in the voice while the
        dialogue goes on (what the client is told comes back), else with ``told``."""
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # it ended with an error: said like one
            log.info("voice agent: an answer in the background failed (%s)", exc)
            self._error = self._error or "the answer failed"
        if self.live():
            try:
                return await self._announce()
            except _Gone:
                pass  # the dialogue ended while the announcement waited for the floor
            except Exception as exc:
                # the client went away while it was told: its socket can close before the
                # dialogue has ended, so the inbox note is left whatever ``live()`` says now
                log.info("voice agent: a late answer was not spoken (%s)", exc)
                self.mute_until = max(self.played_until, time.monotonic())
        if self.told is not None:
            out = {"content": self._source(), "message_id": self.message_id}
            await self.told(utterance, {**out, **self._outcome(False)})
        return None

    def announce(self, text: str) -> None:
        """Tell something that is in the chat already (an employee's answer to an order)."""
        self._final, self.background = {"content": text}, True
        self.later = asyncio.create_task(self._announce_or_leave())

    async def _announce_or_leave(self) -> dict[str, Any] | None:
        try:
            return await self._announce()
        except _Gone:
            return None  # the talk is over; the text is in the chat

    async def _announce(self) -> dict[str, Any]:
        """The late answer in the voice: a line that it is there, its first sentences, a pointer to
        the chat for the rest and the card to click."""
        from topcoat_hub.voice import pieces

        lang = self._lang()
        started = time.monotonic()
        parts = pieces(self._source())
        async with self.floor.lock:
            if not self.live():  # it waited for another answer, and the dialogue ended meanwhile
                raise _Gone
            self.mute_until = float("inf")
            self.first_word_ms = None
            self.announcing = True
            try:
                if self._error is not None and not parts:
                    await self._say(FAILED[lang], started, counts=False, aside=True)
                else:
                    await self._say(READY[lang], started, counts=False, aside=True)
                    for part in parts[:SUMMARY_PIECES]:
                        await self._say(part, started, aside=True)
                    if len(parts) > SUMMARY_PIECES:
                        await self._say(DETAILS[lang], started, counts=False, aside=True)
                if self._what is not None:
                    line = CARD[lang].format(what=self._what or CARD_DEFAULT[lang])
                    await self._say(line, started, counts=False, aside=True)
            finally:
                self.mute_until = max(self.played_until, time.monotonic())
                self.announcing = False
        return {**self._outcome(False), "background": "done"}
