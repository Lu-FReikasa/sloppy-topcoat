"""The live voice with one mind (D127 "One brain by default", route mode ``cascade``).

No speech model talks in front of the agent: an utterance of the person becomes text
(``voice.transcribe``), the agent of the chat answers it with its tools and rules
(``api/chat.voice_turn``), and its answer is spoken sentence by sentence (``voice.speak``). While
nobody asked anything there is silence. (Haru in front of the agent filled every silence with talk
of its own and knew nothing of what the agent said, live 2026-12-23.)

**Interrupting.** The person may speak at any time. Speech while the voice plays first *pauses* the
player, since a loudspeaker's echo and a cough are loud, too; its transcript then decides: words of
the person stop the answer and are answered, an echo, a noise or a "mhm" lets the voice go on. After
two echoes the player is no longer paused on loudness alone (there is no headset), only words count.

**What was heard.** An answer that was cut off stays whole in the chat, where the person can read
it. The next turn is told how far the voice had come, so the agent does not take the rest as said.

A spoken yes confirms nothing here either (D15, D83): this module has no path to an approval. Audio
lives in memory until it is read, as in the rest of the voice path.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from topcoat_hub.secretary import OrderStore
from topcoat_hub.voice_agent import Floor, Handoff, Play, Played, around
from topcoat_hub.voice_dialogue import (
    MAX_WAITING_UTTERANCES,
    MIN_PAUSE_MS,
    PAUSE_MS,
    Diag,
    DialogueError,
    Said,
    Segmenter,
    Transcribe,
    artefact,
    clean,
)

if TYPE_CHECKING:
    from topcoat_hub.tools import Caller
    from topcoat_hub.voice import VoiceService

log = logging.getLogger(__name__)

# the first sentence takes a routing decision and a prompt; "let me check" before that is noise
FILLER_AFTER = 4.0
# sentences of one answer that are spoken; the rest is in the chat
MAX_SPOKEN_PIECES = 8
# speech this long while the voice plays pauses it (a cough or a chair is shorter)
BARGE_MS = 450
# after this many echoes loudness alone pauses nothing any more
ECHOES = 2
# an utterance that began this shortly before the voice ended answers it, it does not interrupt it
OVERLAP_SLACK = 0.6
# an echo arrives this long after the voice ended at most, and holds this share of its words
ECHO_TAIL = 1.5
ECHO_SHARE = 0.7
LAST_SOUND = 1.0  # an utterance ends with its pause: a word in it began this long before its end
ECHO_WORDS = 3  # fewer words are too few to tell an echo by
ORDERS_EVERY = 3.0  # seconds between two looks for the answer of an employee
LAST_WORD_SECONDS = 2.0  # for the stop and the diagnostics when a talk ends
SPOKEN_KEPT = 12  # the pieces an echo is looked for in

_WORD = re.compile(r"[^\W_]+")
# said while listening: it asks for nothing
_BACKCHANNEL = frozenset(
    [
        "ja",
        "jo",
        "jap",
        "mhm",
        "hm",
        "hmm",
        "mh",
        "aha",
        "ah",
        "oh",
        "okay",
        "ok",
        "genau",
        "gut",
        "klar",
        "achso",
        "ach",
        "so",
        "stimmt",
        "verstehe",
        "yes",
        "yeah",
        "yep",
        "uh",
        "huh",
        "right",
        "sure",
        "i",
        "see",
    ]
)
# of these, the ones that never start a turn, also when the voice is silent
_HUMS = frozenset(["mhm", "hm", "hmm", "mh", "aha", "ah", "oh", "achso", "ach", "so", "uh", "huh"])
# the person wants quiet and nothing else
_QUIET = re.compile(
    r"^\W*((ok(ay)?|ja|nein|danke|bitte|halt|jetzt|mal|yes|no|please|thanks|now)\W+){0,2}"
    r"(stopp?|halt|ruhe|still|sei (bitte )?(still|leise|ruhig)|(das )?reicht|genug|"
    r"hör (bitte )?auf|schluss|stop it|be quiet|quiet|enough|shut up)"
    r"(\W+(bitte|jetzt|danke|mal|please|now|thanks))*\W*$",
    re.IGNORECASE,
)
# greetings and thanks: answered at once, without a look at tools or employees. A yes or no is not
# among them: it may answer an offer.
_SMALL_TALK = frozenset(
    [
        "heute",
        "denn",
        "dir's",
        "euch",
        "mir",
        "auch",
        "there",
        "today",
        "hallo",
        "hallöchen",
        "hi",
        "hey",
        "moin",
        "servus",
        "guten",
        "morgen",
        "tag",
        "abend",
        "nacht",
        "gute",
        "wie",
        "geht",
        "geht's",
        "gehts",
        "es",
        "dir",
        "so",
        "und",
        "selbst",
        "danke",
        "dankeschön",
        "vielen",
        "dank",
        "schön",
        "bitte",
        "tschüss",
        "tschau",
        "ciao",
        "bis",
        "bald",
        "später",
        "super",
        "toll",
        "prima",
        "cool",
        "hello",
        "good",
        "morning",
        "evening",
        "night",
        "how",
        "are",
        "you",
        "doing",
        "thanks",
        "thank",
        "bye",
        "goodbye",
        "great",
        "nice",
    ]
)
_SMALL_TALK_CORE = frozenset(
    [
        "hallo",
        "hallöchen",
        "hi",
        "hey",
        "moin",
        "servus",
        "danke",
        "dankeschön",
        "dank",
        "tschüss",
        "tschau",
        "ciao",
        "super",
        "toll",
        "prima",
        "cool",
        "hello",
        "thanks",
        "thank",
        "bye",
        "goodbye",
        "great",
        "nice",
    ]
)
# a time of day is a greeting only right after one of these: "und morgen?" asks for something
_TIMES = frozenset(["morgen", "tag", "abend", "nacht", "morning", "evening", "night"])
_BEFORE_TIMES = frozenset(["guten", "gute", "good", "bis"])
MAX_SMALL_TALK_WORDS = 7


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def small_talk(text: str) -> bool:
    """Only a greeting, thanks or a goodbye: every word is one of theirs."""
    said = [w.casefold() for w in re.findall(r"[^\W_]+(?:'[^\W_]+)?", text)]
    if not said or len(said) > MAX_SMALL_TALK_WORDS:
        return False
    if not all(w in _SMALL_TALK for w in said):
        return False
    greets = [b in _BEFORE_TIMES for b, w in pairwise(["", *said]) if w in _TIMES]
    if not all(greets):
        return False
    pairs = set(pairwise(said))
    how = {("wie", "geht"), ("wie", "geht's"), ("wie", "gehts"), ("you", "doing")}
    return bool(greets or pairs & how) or any(w in _SMALL_TALK_CORE for w in said)


def backchannel(text: str) -> bool:
    """A listener's "mhm", "ja genau": it asks for nothing."""
    said = _words(text)
    return 0 < len(said) <= 4 and all(w in _BACKCHANNEL for w in said)


def wants_quiet(text: str) -> bool:
    return bool(_QUIET.match(text))


# the transcript may write "4" where the voice said "vier"
_NUMBERS = (
    ("null", "zero"),
    ("ein", "eins", "eine", "einen", "einem", "einer", "one", "a", "an"),
    ("zwei", "zwo", "two"),
    ("drei", "three"),
    ("vier", "four"),
    ("fünf", "five"),
    ("sechs", "six"),
    ("sieben", "seven"),
    ("acht", "eight"),
    ("neun", "nine"),
    ("zehn", "ten"),
    ("elf", "eleven"),
    ("zwölf", "twelve"),
)
# and these words with another ending or first letter
_SPELLINGS = {
    "kapo": "capo",
    "halbtöne": "halbton",
    "halbtönen": "halbton",
    "ganztöne": "ganzton",
    "ganztönen": "ganzton",
    "semitones": "semitone",
    "steps": "step",
    "tones": "tone",
}
_SAME = {word: str(n) for n, words in enumerate(_NUMBERS) for word in words} | _SPELLINGS


def _sounds(text: str) -> list[str]:
    """The words of a text with one spelling for what sounds the same."""
    return [_SAME.get(w, w) for w in _words(text)]


def echo_of(text: str, spoken: list[str]) -> bool:
    """Whether a transcript is what the voice just said, heard back from the loudspeaker."""
    said = _sounds(text)
    if len(said) < ECHO_WORDS:
        return False
    own = set(_sounds(" ".join(spoken)))
    return sum(1 for w in said if w in own) / len(said) >= ECHO_SHARE


def part_of(text: str, piece: str) -> bool:
    """Whether a transcript of one or two words stands like that in what the voice is saying."""
    said, own = _sounds(text), _sounds(piece)
    n = len(said)
    return 0 < n < ECHO_WORDS and any(own[i : i + n] == said for i in range(len(own) - n + 1))


def heard_back(text: str, began: float, ended: float, played: Iterable[Played]) -> bool:
    """:func:`echo_of` and :func:`part_of` for the route ``hold``. Its transcripts may be read when
    the next answer plays already, so only what played while the words were heard counts. One or two
    words may be all that was read of several sentences, so they are looked for in all of them."""
    times = list(played)
    if echo_of(text, [t for start, end, t in times if start < ended and end > began - ECHO_TAIL]):
        return True
    now = around(times, began, ended - LAST_SOUND)
    playing = began < max((end for _, end, _ in now), default=began)
    return playing and part_of(text, " ".join(t for _, _, t in now))


NOTE = {
    "de": (
        "\n\n[Hinweis vom Hub: Das ist ein gesprochenes Gespräch. Deine Antwort wird vorgelesen. "
        "Antworte wie ein Mensch am Telefon: das Wichtigste zuerst, ein kurzer erster Satz, "
        "höchstens drei Sätze, außer die Person will es ausführlich. Sprich sie an, rede nie "
        "über sie in der dritten Person. Keine Listen, "
        "Überschriften, Tabellen, Links oder Zeichen, die man nicht sprechen kann. Der Text der "
        "Person kommt aus einer Spracherkennung: Ist er unverständlich, frag in einem Satz "
        "nach.{heard}]"
    ),
    "en": (
        "\n\n[Note from the hub: this is a spoken conversation. Your answer is read out. Answer "
        "as a person on the phone does: the main thing first, a short first sentence, three "
        "sentences at most unless they want it in full. Speak to them, never "
        "about them. No lists, headings, tables, links or "
        "signs that cannot be spoken. The person's text comes from speech recognition: if it makes "
        "no sense, ask back in one sentence.{heard}]"
    ),
}
HEARD = {
    "de": (
        " Die Person hat dich unterbrochen. Von deiner letzten Antwort hat sie nur gehört: {what}"
    ),
    "en": " The person interrupted you. Of your last answer they only heard: {what}",
}
NOTHING_HEARD = {"de": "nichts.", "en": "nothing."}
HEARD_CHARS = 300


def note(language: str, heard: str | None = None) -> str:
    """What the agent is told with a spoken message. ``heard``: how much of its last answer the
    person heard before they cut it off (``None``: all of it)."""
    lang = language if language in NOTE else "en"
    told = ""
    if heard is not None:
        words = f"„{heard[-HEARD_CHARS:]}“" if heard else NOTHING_HEARD[lang]
        told = HEARD[lang].format(what=words)
    return NOTE[lang].format(heard=told)


Playback = Callable[[str], Awaitable[None]]  # "pause" | "resume" | "stop" -> the client's player
# (what was said, how much of the last answer was heard) -> the hand-over that answers it
MakeHandoff = Callable[[str | None], Handoff]
StopAnswer = Callable[[int], Awaitable[None]]  # the message being written


@dataclass
class CascadeDialogue:
    """One spoken conversation: audio in, the agent's sentences out. The same face to the socket
    as :class:`~topcoat_hub.voice_dialogue.LiveDialogue`."""

    rate: int
    language: str
    transcribe: Transcribe
    make: MakeHandoff
    floor: Floor
    on_said: Said
    playback: Playback
    on_answer: Callable[[dict[str, Any]], Awaitable[None]]
    stop_answer: StopAnswer
    # an answer that went on in the background: told when it is ready (VoiceService.announce_later)
    follow_later: Callable[[Handoff], None]
    pause_ms: int = PAUSE_MS
    diag: Diag | None = None
    clock: Callable[[], float] = time.monotonic
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    error: DialogueError | None = None
    echoes: int = 0
    utterances: int = 0
    skipped: int = 0
    _ending: bool = False
    _segmenter: Segmenter | None = None
    _waiting: asyncio.Queue[tuple[bytes, float]] = field(
        default_factory=lambda: asyncio.Queue(MAX_WAITING_UTTERANCES)
    )
    _reader: asyncio.Task[None] | None = None
    _handoff: Handoff | None = None
    _turn: asyncio.Task[None] | None = None
    _background: list[Handoff] = field(default_factory=list)
    _recent: list[Handoff] = field(
        default_factory=list
    )  # the last few and all that still play, oldest first
    _paused_at: float | None = None
    _heard: str | None = None  # of the answer that was cut off, for the next turn
    _pieces: int = 0

    # --- the socket's side ----------------------------------------------------------------------

    @property
    def frames(self) -> int:
        """The pieces that were sent to be played."""
        return self._pieces + (self._handoff.seq if self._handoff is not None else 0)

    async def begin(self) -> None:
        self._segmenter = Segmenter(self.rate, self.pause_ms)
        self._reader = asyncio.create_task(self._read_all())
        await self._report("start", route="cascade", pause_ms=self.pause_ms)

    async def audio(self, chunk: bytes) -> None:
        """What the microphone heard. Nothing of it is kept once its utterance is read."""
        if self._ending or self._segmenter is None:
            return
        done = self._segmenter.feed(chunk)
        if done is not None:
            try:
                self._waiting.put_nowait((done, self.clock()))
            except asyncio.QueueFull:  # a client that sends faster than anyone speaks
                self.skipped += 1
        elif (
            self._paused_at is None
            and self.echoes < ECHOES
            and self._segmenter.speech_ms >= BARGE_MS
            and self._playing()
        ):
            self._paused_at = self.clock()
            await self.playback("pause")

    async def hang_up(self) -> None:
        """The person ends the talk: the voice is quiet at once. An answer that is being written
        is finished in the chat."""
        await self._end()

    async def cancel(self) -> None:
        await self._end()

    async def abandon(self) -> None:
        await self._end()

    async def _end(self) -> None:
        if self._ending:
            return
        self._ending = True
        me = asyncio.current_task()
        open_ = (self._reader, self._turn)
        tasks: list[asyncio.Task[Any]] = [t for t in open_ if t is not None and t is not me]
        for h in self._background:
            if h.announcing and h.later is not None:
                tasks.append(h.later)
        try:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with contextlib.suppress(Exception):  # the client may be gone
                async with asyncio.timeout(LAST_WORD_SECONDS):
                    await self.playback("stop")
                    await self._report(
                        "end", utterances=self.utterances, skipped=self.skipped, echoes=self.echoes
                    )
        finally:
            self.ended.set()  # last: the client hears that it is over behind the stop

    # --- who has the floor ----------------------------------------------------------------------

    def _playing(self) -> bool:
        return self._paused_at is not None or self.clock() < self.floor.until

    def _speaker(self, at: float) -> Handoff | None:
        """The answer that is heard at ``at`` (what is sent plays on after it was sent, also a late
        one that was announced), else the newest."""
        return next((h for h in reversed(self._recent) if h.played_until > at), self._handoff)

    async def _resume(self) -> None:
        """It was nothing: the voice goes on where it paused."""
        if self._paused_at is None:
            return
        gone = self.clock() - self._paused_at
        self.floor.until += gone
        for h in self._recent:
            h.shift(self._paused_at, gone)
        self._paused_at = None
        await self.playback("resume")

    async def _interrupt(self) -> None:
        """The person took the floor: the player is emptied, the answer that is being written
        stops, and what was heard of it is kept for the next turn. An answer that went on in the
        background goes on; only its announcement is cut off."""
        at = self._paused_at if self._paused_at is not None else self.clock()
        speaker, busy = self._speaker(at), self._turn is not None and not self._turn.done()
        if not busy and at >= self.floor.until and self._paused_at is None:
            return  # nobody was speaking or thinking: nothing is cut off
        self._paused_at = None
        self._heard = speaker.heard(at) if speaker is not None else None
        cut_off = list(self._recent)
        for h in [h for h in self._background if h.announcing]:
            if h.later is not None:
                h.later.cancel()
        turn, handoff = self._turn, self._handoff
        if busy and turn is not None:
            turn.cancel()
            await asyncio.gather(turn, return_exceptions=True)
        for h in cut_off:
            h.cut(at)
        # after the writer: no sentence may slip in behind the stop
        await self.playback("stop")
        self.floor.until = self.clock()
        writing = busy and handoff is not None and not handoff.background
        if writing and handoff is not None and handoff.message_id is not None:
            try:
                await self.stop_answer(handoff.message_id)
            except Exception:  # what the person says now is answered all the same
                log.exception("voice: the answer %s could not be stopped", handoff.message_id)

    # --- the person's utterances ----------------------------------------------------------------

    async def _read_all(self) -> None:
        while True:  # until the talk ends (_end cancels it)
            pcm, ended_at = await self._waiting.get()
            try:
                await self._utterance(pcm, ended_at)
            except Exception:
                log.exception("voice: an utterance was not answered")
                with contextlib.suppress(Exception):
                    await self._resume()

    async def _utterance(self, pcm: bytes, ended_at: float) -> None:
        self.utterances += 1
        began = ended_at - len(pcm) / 2 / self.rate
        started = self.clock()
        try:
            text = clean(await self.transcribe(pcm, self.rate, self.language))
        except Exception as exc:
            log.info("voice: an utterance was not read (%s)", exc)
            await self._resume()
            return await self._report("utterance", n=self.utterances, route="unread")
        read_ms = int((self.clock() - started) * 1000)
        route = self._route(text, began, ended_at)
        if route == "echo":
            self.echoes += 1
        if route in ("agent", "quiet"):
            await self._interrupt()
        else:
            await self._resume()
        await self._report("utterance", n=self.utterances, route=route, read_ms=read_ms)
        if route != "agent" or self._ending:
            return
        await self.on_said("person", text)
        self._start(text, ended_at)

    def _route(self, text: str, began: float, ended: float) -> str:
        """What becomes of an utterance: ``agent``, ``quiet`` (the person wants silence), or why it
        is passed over: ``artefact``, ``echo``, ``backchannel``."""
        if artefact(text):
            return "artefact"
        until, last = self.floor.until, ended - LAST_SOUND
        if self._paused_at is not None:  # the voice stands still since then
            until += self.clock() - self._paused_at
            last = min(last, self._paused_at)
        thinking = self._turn is not None and not self._turn.done()
        if wants_quiet(text) and (thinking or began < until + ECHO_TAIL):
            return "quiet"
        speaker = self._speaker(began)
        spoken = speaker.spoken[-SPOKEN_KEPT:] if speaker is not None else []
        # what played during the utterance: the end of one answer, and one announced right after it
        played = [h.saying(began, last) for h in self._recent]
        if began < until + ECHO_TAIL and (echo_of(text, spoken) or echo_of(text, played)):
            return "echo"
        over = began < until - OVERLAP_SLACK
        # one or two words are compared with every sentence that played during the utterance
        if began < until and any(part_of(text, piece) for piece in played):
            return "echo"
        asked = bool(spoken) and spoken[-1].rstrip().endswith("?") and not thinking
        hums = all(w in _HUMS for w in _words(text))
        if backchannel(text) and (over or thinking or hums) and not asked:
            return "backchannel"
        return "agent"

    def _remember(self, handoff: Handoff) -> None:
        """Keep the last answers, and of the ones before them those that wait or still play."""
        now = self.clock()
        open_ = [h for h in self._recent[:-3] if h in self._background or h.played_until > now]
        self._recent = [*open_, *self._recent[-3:], handoff]

    def announce(self, text: str) -> None:
        """Say that something came into the chat that the person waits for."""
        handoff = self.make(None)
        handoff.announce(text)
        self._remember(handoff)
        self._beside(handoff)

    def _beside(self, handoff: Handoff) -> None:
        """An answer that is told when it is there, while the talk goes on."""
        if handoff.later is None:
            return
        self._background.append(handoff)
        handoff.later.add_done_callback(lambda _t: self._background.remove(handoff))
        self.follow_later(handoff)

    def _start(self, text: str, ended_at: float) -> None:
        if self._handoff is not None:
            self._pieces += self._handoff.seq
        heard, self._heard = self._heard, None
        self._handoff = handoff = self.make(heard)
        self._remember(handoff)
        self._turn = asyncio.create_task(self._answer(handoff, text, ended_at))

    async def _answer(self, handoff: Handoff, text: str, ended_at: float) -> None:
        try:
            out = await handoff.run(text, ended_at)
            self._beside(handoff)
            await self.on_answer(out)
            await self._report("answer", n=self.utterances, **out)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("voice: an answer broke off")
            with contextlib.suppress(Exception):  # the client must not wait for it for ever
                await self.on_answer({"first_word_ms": None, "filler": False, "error": "failed"})

    async def _report(self, event: str, **fields: Any) -> None:
        """One event of the diagnostics: routes and timings, never what was said."""
        log.info("voice cascade: %s %s", event, " ".join(f"{k}={v}" for k, v in fields.items()))
        if self.diag is not None:
            with contextlib.suppress(Exception):
                await self.diag({"event": event, **fields})


# --- a talk on the hub's services --------------------------------------------------------------


@dataclass(frozen=True)
class Wires:
    """What a talk sends to its client."""

    on_said: Said
    play: Play | None
    on_answer: Callable[[dict[str, Any]], Awaitable[None]] | None
    playback: Playback | None
    diag: Diag | None = None


async def start_cascade(
    service: VoiceService,
    caller: Caller,
    user: Any,
    conversation_id: uuid.UUID | None,
    rate: int,
    language: str,
    wires: Wires,
) -> CascadeDialogue:
    """A live talk of ``user`` with the agent of the chat, in the voice of its persona."""
    if conversation_id is None:
        raise DialogueError("needs_chat", "a live conversation needs a chat it can be written into")
    if wires.play is None or wires.on_answer is None or wires.playback is None:
        raise DialogueError("error", "the client cannot play a live conversation")
    up = await service.rouse(caller)
    if service.answer is None or user is None or not up:
        raise DialogueError(
            "no_voice_node",
            "no connected node can listen and speak for you (switch on tools.voice on a node)",
        )
    play, on_answer, answer, floor = wires.play, wires.on_answer, service.answer, Floor()
    # one node for the whole talk, so its voice does not change between two sentences
    speaker = await service.node_for(caller, "voice.speak")

    async def read(pcm: bytes, at: int, lang: str) -> str:
        return (await service.transcribe(caller, pcm, at, lang))["text"]

    async def speak(piece: str) -> bytes:
        # read per piece: a voice chosen while the talk goes on speaks from then on (#619)
        voice = await service.voice_of(caller.user_id, conversation_id)
        return await service.speak(caller, piece, voice, node=speaker)

    async def told(asked: str, out: dict[str, Any]) -> None:
        await service.tell_later(caller.user_id, conversation_id, asked, out, language)

    async def stop(message_id: int) -> None:
        if service.stop_answer is not None:
            await service.stop_answer(caller.user_id, message_id)

    def make(heard: str | None) -> Handoff:
        told_with = note(language, heard)

        def ask(said: str) -> Any:
            tools = "off" if small_talk(said) else "auto"
            return answer(user, conversation_id, said, note=told_with, tools=tools)

        handoff = Handoff(ask, speak, play, language, told=told, floor=floor)
        handoff.background_after = max(0.0, float(service.background_after()))
        handoff.live = lambda: not talk.ended.is_set()
        handoff.filler_after, handoff.max_pieces = FILLER_AFTER, MAX_SPOKEN_PIECES
        return handoff

    def follow(handoff: Handoff) -> None:
        service.announce_later(handoff, on_answer)

    talk = CascadeDialogue(
        rate, language, read, make, floor, wires.on_said, wires.playback, on_answer, stop, follow,
        pause_ms=max(MIN_PAUSE_MS, int(service.pause_ms())), diag=wires.diag,
    )  # fmt: skip
    service.beside(_tell_orders(service, caller.user_id, conversation_id, talk))
    return talk


async def _tell_orders(
    service: VoiceService, user_id: uuid.UUID, conversation_id: uuid.UUID, talk: CascadeDialogue
) -> None:
    """What the chat handed to an employee comes back as a message of the conversation (D112,
    D149): the voice says so while the talk goes on, else it would stay silent about it."""
    since = datetime.now(UTC)
    while not talk.ended.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(talk.ended.wait(), ORDERS_EVERY)
        try:
            async with service.sessionmaker() as db:
                reports = await OrderStore(db, user_id).reports_since(conversation_id, since)
        except Exception as exc:  # the next look may work
            log.info("voice: the orders of a talk were not read (%s)", exc)
            continue
        for at, text in reports:
            since = max(since, at)
            if not talk.ended.is_set():
                talk.announce(text)
