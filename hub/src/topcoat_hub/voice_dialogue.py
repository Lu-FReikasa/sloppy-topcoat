"""The live dialogue (D127, issue #251): the person talks with the full-duplex speech model of a
node (Haru-4B through ``speech.cpp``, #250) while both listen and speak at once.

The client streams its microphone over the voice socket (``api/voice.py``); the hub passes each
piece to the node session as ``dialogue_audio`` and each frame of the model back to the client as
it comes (docs/PROTOCOL.md "Live dialogue"). One dialogue per conversation.

- **The role comes from the persona** of the conversation (else the person's default persona): its
  name, its gender, its text as ``persona``, its voice (the name of a reference recording on the
  node, ``voice-models/dialogue-voices/<voice>.wav``; one the node lacks is dropped, the model's own
  voice speaks then). The language is fixed three times, since the model is steered, not forced
  (#59: one live run answered in Spanish): ``language``, a sentence in the persona and one in the
  situation.
- **The transcript is a normal part of the conversation.** What the model said becomes the
  assistant's message; what the person said is cut at pauses and read by ``voice.transcribe`` (when
  a node offers it) into the person's message. An utterance that needs knowledge or a tool is
  handed to the agent of the chat instead (``voice_agent.py``, #253); nothing spoken reaches an
  approval: nothing spoken confirms anything (D15, D83).
- **Nothing of the audio is kept**, and an incognito dialogue writes nothing and reads nothing back.
- **One answer per utterance** (D127 *One conversation* V2, #438): Haru answers within a few hundred
  ms of silence, long before the hub knows whether the agent takes the utterance. So where an agent
  turn is possible, Haru's frames are held from the person's pause until the utterance is routed
  (at most ``hold_ms``): dropped when the agent takes it, passed on when it stays Haru's (its silent
  frames skipped, so it gets back in step), and Haru's for good once the hold timed out.
- **The transcript per turn** (D127 *One conversation* V3, #438): a turn is everything one side says
  until the other has a real utterance. Haru's words become one message when the person next says
  something whisper can read, not at every pause; the person's cuts are joined while nobody answered
  between them (an agent turn gets the joined text); a Haru turn under ``FRAGMENT_WORDS`` words and
  a transcript that is only punctuation or a known whisper artefact are counted, not written.
- **Diagnostics** (D127 *One conversation* V4, #438): one log line when a dialogue starts, one per
  utterance (its route and why, how long whisper took, the agent's first word, Haru's frames passed
  on and dropped) and one when it ends, without any spoken text; the same events go to an admin's
  client (``diag``). The ``end`` event also says how evenly Haru's frames reached the hub
  (``FrameClock``): the mean and largest gap between two frames, how many came later than the
  previous frame's own length (plus ``LATE_SLACK_MS``), and how far the stream fell behind real
  time at most. A player needs at least that much lead to play without a gap.

The capability ``voice.dialogue`` is granted per person and node like every capability; the node
checks again that it is assigned. Real audio is UNVERIFIED on real hardware: the tests drive a fake
node.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import struct
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from topcoat_hub.chat_store import ChatStore
from topcoat_hub.live import STREAM_LOST, NodeSession
from topcoat_hub.models import VOICE_ORIGIN
from topcoat_hub.personas import PersonaStore, lang_of, parts_of
from topcoat_hub.protocol import envelope
from topcoat_hub.tools import Caller
from topcoat_hub.voice_agent import agent_reason, is_confirmation, topic_rule

log = logging.getLogger(__name__)

DIALOGUE = "voice.dialogue"
# The first frame says the model listens. It loads in about 3 s from the file cache (#59), but in
# 28 s from the disk, and the node may have to unload its language model first (2026-12-22).
FIRST_FRAME_TIMEOUT = 60.0
# one dialogue_audio holds at most 64 KiB of samples (proto/v1/dialogue_audio.schema.json)
MAX_CHUNK_BYTES = 64 * 1024
MAX_TEXT = 2000  # persona, situation (the node's limits)
MAX_NAME = 64
# the person's speech, cut into utterances for the transcript: a pause of this long ends one; one
# that runs on is cut anyway (whisper reads 30 s at a time); a cough is no utterance
SILENCE_LEVEL = 500  # RMS of 16-bit samples below which a chunk counts as quiet
PAUSE_MS = 700  # the default of the live setting ``voice_pause_ms``
MIN_PAUSE_MS = 300
ROUTE_HOLD_MS = 2500  # the default of the live setting ``voice_route_hold_ms``
MAX_UTTERANCE_MS = 30_000
MIN_SPEECH_MS = 300
# the start of a sentence must not get lost (a live test lost the "Kannst du mal …" of a request,
# exactly the words the route needed): the quiet just before speech is
# kept (a soft first sound is under SILENCE_LEVEL), and a piece too short to be an utterance on
# its own ("Kannst du mal …", then a pause to think) waits this long for the speech it begins
PRE_ROLL_MS = 300
CARRY_MS = 2500
# what voice.transcribe takes (MAX_PCM_BYTES of voice.py), and how many utterances may wait to be
# read: a client can send audio faster than real time, and each waiting one holds its samples
MAX_UTTERANCE_BYTES = 2_500_000 - 44
MAX_WAITING_UTTERANCES = 4
# a turn of Haru with fewer words is a fragment ("Ja", "Mhm", "Clip"): counted, not written
FRAGMENT_WORDS = 3
# what whisper writes for silence or noise (its training subtitles): never the person's words
_ARTEFACT = re.compile(
    r"^\W*(untertitel(ung)?\b.*|untertitel\w* im auftrag .*|vielen dank( f(ü|ue)rs zuschauen)?"
    r"|thanks? (you )?for watching|subtitles by .*|amara\.org.*|\[?musik\]?|\[?music\]?"
    r"|\*\w+\*)\W*$",
    re.IGNORECASE,
)
GENDERS = ("female", "male")
LANGUAGE_NAMES = {"de": ("Deutsch", "German"), "en": ("English", "English")}
_SPACES = re.compile(r"\s+")


# a frame that comes this much later than the previous frame lasts counts as late (jitter below it
# is the network's and the scheduler's, and the player's lead covers it)
LATE_SLACK_MS = 20


@dataclass
class FrameClock:
    """When Haru's frames reach the hub (#438): the gaps between them and how far the stream falls
    behind real time, for the diagnostics. Haru gives one frame per frame it hears, so on a fast
    enough GPU the frames come as evenly as the person's audio; anything else shows here."""

    frames: int = 0
    late: int = 0
    _gap_sum: float = 0.0
    _gap_max: float = 0.0
    _lag_max: float = 0.0
    _audio_ms: float = 0.0  # the audio of the frames so far
    _first: float | None = None
    _last: float = 0.0
    _last_ms: float = 0.0

    def arrived(self, at: float, ms: float) -> None:
        """A frame of ``ms`` of audio came at ``at`` (seconds, monotonic)."""
        if self._first is None:
            self._first = at
        else:
            gap = (at - self._last) * 1000
            self._gap_sum += gap
            self._gap_max = max(self._gap_max, gap)
            if gap > self._last_ms + LATE_SLACK_MS:
                self.late += 1
            # the audio before this frame should have lasted until now
            self._lag_max = max(self._lag_max, (at - self._first) * 1000 - self._audio_ms)
        self.frames += 1
        self._audio_ms += ms
        self._last, self._last_ms = at, ms

    def report(self) -> dict[str, Any]:
        gaps = self.frames - 1
        return {
            "frame_ms": round(self._last_ms),
            "gap_mean_ms": round(self._gap_sum / gaps) if gaps > 0 else None,
            "gap_max_ms": round(self._gap_max) if gaps > 0 else None,
            "late_frames": self.late,
            "lag_max_ms": round(self._lag_max) if gaps > 0 else None,
        }


class DialogueError(Exception):
    """A dialogue that cannot start or ended with an error; ``code`` goes to the client."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def rms(pcm: bytes) -> float:
    """The loudness of 16-bit little-endian mono samples."""
    count = len(pcm) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm[: count * 2])
    return (sum(s * s for s in samples) / count) ** 0.5


class Segmenter:
    """The person's audio cut into utterances at pauses (for the transcript, not for the model,
    which hears everything as it comes)."""

    def __init__(self, rate: int, pause_ms: int = PAUSE_MS) -> None:
        self.rate = rate
        self.pause_ms = pause_ms
        self.buf = bytearray()
        self.speech_ms = 0.0
        self.quiet_ms = 0.0
        self.last_speech_ms = 0.0  # how much speech the utterance last cut held
        self.last_carried_ms = 0.0  # how much of it came from a short piece before
        self.lost = 0  # short pieces no speech followed in time (a cough, a click): dropped
        self._before = bytearray()  # the quiet just before speech (PRE_ROLL_MS at most)
        self._carry = b""  # a piece too short to be an utterance, waiting for more speech
        self._carry_ms = 0.0  # its speech
        self._carry_quiet = 0.0  # the quiet since it
        self._carried = 0.0  # the speech of the piece the utterance in ``buf`` began with

    def _ms(self, pcm: bytes | bytearray) -> float:
        return len(pcm) / 2 / self.rate * 1000

    def _waiting(self, pcm: bytes, ms: float) -> None:
        """Quiet before anyone speaks: the last of it is kept, a short piece ages."""
        self._before.extend(pcm)
        keep = int(self.rate * PRE_ROLL_MS / 1000) * 2
        if len(self._before) > keep:
            del self._before[: len(self._before) - keep]
        if self._carry:
            self._carry_quiet += ms
            if self._carry_quiet > CARRY_MS:
                self._carry, self._carry_ms = b"", 0.0
                self.lost += 1

    def feed(self, pcm: bytes) -> bytes | None:
        """A finished utterance when this chunk ends one, else ``None``."""
        ms = self._ms(pcm)
        loud = rms(pcm) >= SILENCE_LEVEL
        if not loud and self.speech_ms == 0:
            self._waiting(pcm, ms)
            return None  # quiet before anyone speaks: only its last bit is kept
        if self.speech_ms == 0 and not self.buf:
            # speech begins: after the short piece that waited for it and the quiet before it
            self.buf.extend(self._carry)
            self.buf.extend(self._before)
            self.speech_ms = self._carry_ms
            self._carried = self._carry_ms
            self._before.clear()
            self._carry, self._carry_ms, self._carry_quiet = b"", 0.0, 0.0
        out = None
        if self.buf and len(self.buf) + len(pcm) > MAX_UTTERANCE_BYTES:
            out = self.flush()  # one that runs on is cut before it grows past what can be read
        self.buf.extend(pcm)
        if loud:
            self.speech_ms += ms
            self.quiet_ms = 0.0
        else:
            self.quiet_ms += ms
        if out is not None:
            return out
        if self.quiet_ms >= self.pause_ms or self._ms(self.buf) >= MAX_UTTERANCE_MS:
            return self.flush()
        return None

    def pausing(self) -> bool:
        """The person said enough and is quiet now: the end of an utterance may be coming."""
        return self.speech_ms >= MIN_SPEECH_MS and self.quiet_ms > 0

    def flush(self) -> bytes | None:
        """What is left as an utterance (``None`` when it holds too little speech: then it waits
        ``CARRY_MS`` for more speech to begin with it)."""
        out, enough = bytes(self.buf), self.speech_ms >= MIN_SPEECH_MS
        if enough:
            self.last_speech_ms, self.last_carried_ms = self.speech_ms, self._carried
        elif out and self.speech_ms > 0:
            self._carry, self._carry_ms, self._carry_quiet = out, self.speech_ms, 0.0
        self.buf.clear()
        self.speech_ms = self.quiet_ms = self._carried = 0.0
        return out if enough else None


def clean(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


def _logged(value: Any) -> str:
    """A value of a diagnostics log line: quoted when it holds a space or a line break (the rule
    ``schau nach``, an error message), so the line stays one line of ``key=value`` pairs."""
    text = str(value)
    if isinstance(value, str) and (not text or any(c.isspace() for c in text) or "'" in text):
        return repr(text[:160])
    return text


def words(text: str) -> int:
    """The words of a line (punctuation alone is none)."""
    return sum(1 for w in text.split() if any(c.isalnum() for c in w))


def artefact(text: str) -> bool:
    """Whether a transcript is no speech: only punctuation, or what whisper writes for noise."""
    return words(text) == 0 or bool(_ARTEFACT.match(text.strip()))


# what of a persona the speech model gets: who it is, nothing more. The text agent's persona also
# holds an example answer and rules about evidence, numbers and questions; a base speech model
# takes those as text to go on with (live test 2026-12-05: it spoke Clipper's example "Na gut, ich
# hab nachgesehen. Der Container läuft." as its answer, a check that never ran, and recited the
# role as a monologue).
MAX_ROLE_CHARS = 400


def speech_role(components: dict[str, Any], language: str) -> str:
    """The persona's role for the speech model: the role block alone (or the first sentences of a
    persona that is just a text), at most ``MAX_ROLE_CHARS``, cut at a sentence end."""
    free = " ".join(str(components.get("free_text") or "").split())
    text = free or parts_of(components, "", lang_of(language)).get("role", "")
    if len(text) <= MAX_ROLE_CHARS:
        return text
    cut = text[:MAX_ROLE_CHARS]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > 0 else cut


def role_options(
    persona: Any | None, language: str, voice: str | None = None, person: str = ""
) -> dict[str, Any]:
    """The model's steering options (dialogue_open ``options``) from a persona and the language."""
    lang = language if language in LANGUAGE_NAMES else "de"
    own, english = LANGUAGE_NAMES[lang]
    speak = f"Speak {english} ({own}) only, whatever language you hear."
    opts: dict[str, Any] = {"language": lang, "backchannel": "mid"}
    text = ""
    if persona is not None:
        opts["name"] = clean(str(persona.name))[:MAX_NAME]
        gender = (persona.defaults or {}).get("gender")
        if gender in GENDERS:
            opts["gender"] = gender
        text = speech_role(persona.components or {}, lang)
    opts["persona"] = clean(f"{text} {speak}")[:MAX_TEXT]
    who = f" with {clean(person)[:MAX_NAME]}" if person.strip() else ""
    opts["situation"] = clean(
        f"A live spoken conversation{who} through Topcoat, the household's own assistant. "
        "Keep turns short and natural. You cannot look anything up, check computers or use "
        f"tools yourself: never offer or promise to. {speak}"
    )[:MAX_TEXT]
    if person.strip():
        opts["other_name"] = clean(person)[:MAX_NAME]
    if voice:
        opts["voice"] = voice
    return opts


Frame = Callable[[int, bytes, str, int], Awaitable[None]]  # seq, pcm, text, sample rate
Said = Callable[[str, str], Awaitable[None]]  # who ("person" | "assistant"), text
Transcribe = Callable[[bytes, int, str], Awaitable[str]]  # pcm, rate, language -> text
Diag = Callable[[dict[str, Any]], Awaitable[None]]  # one event of the diagnostics (no spoken text)


@dataclass
class LiveDialogue:
    """One conversation with the model on one node: open, audio in, frames out, end."""

    session: NodeSession
    stream_id: str
    rate: int
    language: str
    conversation_id: uuid.UUID | None
    incognito: bool
    on_frame: Frame
    on_said: Said
    write: Callable[[str, str], Awaitable[None]]
    transcribe: Transcribe | None
    queue: asyncio.Queue[dict[str, Any]] = field(default_factory=asyncio.Queue)
    model_rate: int = 0
    seq: int = 0
    frames: int = 0
    said: list[str] = field(default_factory=list)  # Haru's words not written yet
    # the transcript per turn (V3): ``said[0]`` is Haru's piece number ``_said_base`` of the
    # dialogue; the person's cuts read since Haru last had a turn; fragments not written
    _said_base: int = 0
    _person: list[str] = field(default_factory=list)
    # a cut not read yet -> the count of Haru's pieces before it
    _marks: dict[int, int] = field(default_factory=dict)
    fragments: int = 0
    _side: set[asyncio.Task[None]] = field(default_factory=set)
    _turn_check: bool = False
    segmenter: Segmenter | None = None
    pump: asyncio.Task[None] | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    error: DialogueError | None = None
    # the hand-over to the text agent (#253): the utterance and when it ended -> its answer is
    # spoken; while ``muted()`` says so the model's frames are dropped (it yields)
    # the agent's turn returns what the client is told of it (first word, filler, background)
    agent: Callable[[str, float], Awaitable[dict[str, Any] | None]] | None = None
    muted: Callable[[], bool] = lambda: False
    # whether a transcript, heard from .. to, is what the agent's voice said then
    echo: Callable[[str, float, float], bool] = lambda _text, _began, _ended: False
    dropped: int = 0
    # the diagnostics (#438): where it runs, Haru's frames passed on, the utterances so far
    node: str = ""
    speak_node: str = ""  # where the agent's answers are spoken ("" = nowhere)
    voice_missing: bool = False  # the persona's voice was asked for, the node lacks it
    diag: Diag | None = None
    passed: int = 0
    utterances: int = 0
    skipped: int = 0  # utterances not read: too many waited
    _voice: str | None = None
    _model: str | None = None
    _load_ms: int = 0
    _began: float = 0.0
    _mark: tuple[int, int] = (0, 0)  # (passed, dropped) at the last utterance's event
    clock: FrameClock = field(default_factory=FrameClock)  # when the frames after the first came
    # the hold (V2): ms at most (0 = never), the pause that ends an utterance, Haru's frames held,
    # since when, the utterances not routed yet and those whose hold timed out (Haru's for good)
    hold_ms: int = 0
    pause_ms: int = PAUSE_MS
    held: list[dict[str, Any]] = field(default_factory=list)
    skipped_silent: int = 0
    _hold_since: float | None = None
    _hold_gen: int = 0
    _hold_timer: asyncio.Task[None] | None = None
    _resumed: bool = False  # the person spoke again while held: the next pause restarts the clock
    _pending: set[int] = field(default_factory=set)
    _timed_out: set[int] = field(default_factory=set)
    _held_for: dict[int, int] = field(default_factory=dict)  # utterance -> ms its hold lasted
    _carried_for: dict[int, int] = field(default_factory=dict)  # utterance -> ms of a short piece
    # the person's last utterance when it named something for the agent but did not go there (no
    # request word, or its route came late): a spoken "yes, do it" next hands it over
    _offer: str | None = None
    _offer_rule: str = ""
    _debt: int = 0  # frames Haru is behind after a released backlog
    _agent_turn: bool = False
    _gate: asyncio.Lock = field(default_factory=asyncio.Lock)
    _first: dict[str, Any] | None = None
    _order: asyncio.Lock = field(default_factory=asyncio.Lock)
    _tasks: set[asyncio.Task[None]] = field(default_factory=set)

    async def open(self, options: dict[str, Any], model: str | None = None) -> int:
        """Start the model; returns its sample rate once its first frame came."""
        self.queue = self.session.open_stream(self.stream_id)
        body: dict[str, Any] = {"stream_id": self.stream_id, "sample_rate": self.rate}
        if model:
            body["model"] = model
        if options:
            body["options"] = options
        self._voice, self._model = options.get("voice"), model
        sent = time.monotonic()
        await self.session.send(envelope("dialogue_open", body))
        try:
            first = await asyncio.wait_for(self.queue.get(), FIRST_FRAME_TIMEOUT)
        except TimeoutError as exc:
            await self.cancel()
            self.session.close_stream(self.stream_id)
            raise DialogueError("timeout", "the speech model did not start in time") from exc
        except asyncio.CancelledError:  # called off while the model loads: the node stops it
            await self.cancel()
            self.session.close_stream(self.stream_id)
            raise
        if first is STREAM_LOST:
            self.session.close_stream(self.stream_id)
            raise DialogueError("node_offline", "the node went away")
        if first["type"] == "dialogue_end":
            self.session.close_stream(self.stream_id)
            err = first["body"].get("error") or {}
            raise DialogueError(err.get("code", "error"), err.get("message", "it ended at once"))
        self._load_ms = int((time.monotonic() - sent) * 1000)
        self.model_rate = int(first["body"].get("sample_rate") or 24000)
        if not self.incognito and self.transcribe is not None:
            self.segmenter = Segmenter(self.rate, self.pause_ms)
        self._first = first["body"]
        return self.model_rate

    async def begin(self) -> None:
        """Pass on the first frame and then every one as it comes (after the client was told that
        the model listens)."""
        self._began = time.monotonic()
        await self._report(
            "start",
            node=self.node,
            model=self._model or "default",
            # "default": none was asked for; the node then takes its first Piper voice when it
            # speaks too (D127 V1), else the model's own
            voice=self._voice or "default",
            voice_missing=self.voice_missing,
            speak_node=self.speak_node or None,
            one_voice=bool(self.speak_node) and self.speak_node == self.node,
            load_ms=self._load_ms,
            transcript=self.segmenter is not None,
            hold_ms=self.hold_ms if self._holds() else 0,
        )
        if self._first is not None:
            first, self._first = self._first, None
            await self._frame(first)
        self.pump = asyncio.create_task(self._pump())

    async def audio(self, pcm: bytes) -> None:
        """A piece of the person's audio: to the model at once, and to the transcript."""
        if self.ended.is_set() or not pcm:
            return
        for at in range(0, len(pcm), MAX_CHUNK_BYTES):
            part = pcm[at : at + MAX_CHUNK_BYTES]
            body = {
                "stream_id": self.stream_id,
                "seq": self.seq,
                "pcm": base64.b64encode(part).decode("ascii"),
            }
            self.seq += 1
            await self.session.send(envelope("dialogue_audio", body))
        if self.segmenter is not None:
            # in pieces, so one large frame is cut like many small ones (and stays under the cap)
            for at in range(0, len(pcm), MAX_CHUNK_BYTES // 4):
                done = self.segmenter.feed(pcm[at : at + MAX_CHUNK_BYTES // 4])
                if done is not None:
                    self._utterance(done)
                elif self._holds() and self.segmenter.pausing():
                    self._start_hold()  # Haru may answer now: it waits for the route
                elif self._hold_since is not None and self.segmenter.quiet_ms == 0:
                    self._resumed = True  # speaking again: the next pause starts the clock anew

    async def hang_up(self) -> None:
        """End once the model heard the audio sent (its last frames still come)."""
        if not self.ended.is_set():
            await self.session.send(envelope("dialogue_hang_up", {"stream_id": self.stream_id}))

    async def cancel(self) -> None:
        """End at once (the client went away)."""
        with contextlib.suppress(Exception):
            await self.session.send(envelope("proxy_cancel", {"stream_id": self.stream_id}))

    async def abandon(self) -> None:
        """End a dialogue that failed before :meth:`begin` was through: no pump reads its stream, so
        nobody else would stop the model or free the conversation for the next dialogue."""
        if self.pump is None and not self.ended.is_set():
            await self.cancel()
            self.session.close_stream(self.stream_id)
            self.ended.set()

    # --- the hold (V2) ---------------------------------------------------------------------------

    def _holds(self) -> bool:
        """Whether utterances can go to the agent here, so Haru must wait for the route."""
        return (
            self.hold_ms > 0
            and self.segmenter is not None
            and self.agent is not None
            and not self.incognito
        )

    def _start_hold(self) -> None:
        """Hold from this pause on. A hold that runs goes on; when the person spoke again since it
        began, its clock starts anew here, so a pause in mid-sentence (any quiet chunk starts a
        hold) does not eat the time the route of the utterance has after its end."""
        if self.ended.is_set():
            return
        if self._hold_since is not None:
            if not self._resumed:
                return
            self._resumed = False  # what is held stays held; the old timer finds nothing to do
        else:
            self._hold_since = time.monotonic()
        self._hold_gen += 1
        self._hold_timer = asyncio.create_task(self._hold_timeout(self._hold_gen))

    async def _hold_timeout(self, gen: int) -> None:
        await asyncio.sleep(self.hold_ms / 1000)
        async with self._gate:
            if gen != self._hold_gen or self._hold_since is None:
                return
            # the route did not come in time: what waits is Haru's, also when its transcript asks
            # for the agent later (it was heard already, it must not get a second answer)
            self._timed_out |= self._pending
            await self._release()

    def _end_hold(self) -> list[dict[str, Any]]:
        """Stop holding (under ``_gate``): the frames held, and how long for each waiting one."""
        held, self.held = self.held, []
        if self._hold_since is not None:
            ms = int((time.monotonic() - self._hold_since) * 1000)
            for n in self._pending:
                self._held_for.setdefault(n, ms)
        self._hold_since = None
        self._resumed = False
        self._hold_gen += 1  # the timer of this hold finds nothing to do
        return held

    async def _release(self) -> None:
        """Haru keeps the floor: its held frames are passed on in order, those in which it is
        silent skipped; it is that many frames behind until it is silent again (under ``_gate``)."""
        for body in self._end_hold():
            if self._silent(body):
                self.skipped_silent += 1
                continue
            await self._pass(body)
            self._debt += 1

    def _drop_held(self) -> None:
        """The agent takes the utterance: what Haru began to answer is never heard (under
        ``_gate``)."""
        self.dropped += len(self._end_hold())

    async def _routed(self, n: int, agent: bool) -> str:
        """Utterance ``n`` has its route (``agent``: its transcript asks for the agent). Decided
        under ``_gate``, so a time-out of the hold that came first is never overtaken: ``late``
        when Haru was heard answering it already (it stays Haru's), ``agent`` (the hold is
        dropped) or ``haru`` (the hold is released once nothing else waits for a route and the
        person is not speaking again)."""
        async with self._gate:
            late = n in self._timed_out
            self._timed_out.discard(n)
            self._pending.discard(n)
            if agent and not late:
                self._drop_held()
                self._agent_turn = True  # until the hand-over mutes Haru itself
                return "agent"
            speaking = self.segmenter is not None and self.segmenter.speech_ms > 0
            if self._hold_since is not None and not self._pending and not speaking:
                await self._release()
            return "late" if late else "haru"

    @staticmethod
    def _decode(body: dict[str, Any]) -> bytes:
        try:
            return base64.b64decode(str(body.get("pcm") or ""), validate=True)
        except ValueError:
            return b""

    def _frame_ms(self, body: dict[str, Any]) -> float:
        """How long a frame plays, from its base64 length (16-bit mono at the model's rate)."""
        pcm = str(body.get("pcm") or "")
        size = len(pcm) * 3 // 4 - pcm[-2:].count("=")
        return size / 2 / self.model_rate * 1000 if self.model_rate else 0.0

    def _silent(self, body: dict[str, Any]) -> bool:
        return not str(body.get("text") or "").strip() and rms(self._decode(body)) < SILENCE_LEVEL

    async def _frame(self, body: dict[str, Any]) -> None:
        self.frames += 1
        if self.muted() or self._agent_turn:  # the agent answers: Haru listens, is not heard
            self.dropped += 1
            return
        async with self._gate:
            if self._hold_since is not None:
                self.held.append(body)  # bounded by time: at most hold_ms of frames
                return
            if self._debt > 0 and self._silent(body):
                self._debt -= 1  # back in step by one frame
                self.skipped_silent += 1
                return
            await self._pass(body)

    async def _pass(self, body: dict[str, Any]) -> None:
        """One of Haru's frames to the client, its words to the transcript."""
        self.passed += 1
        text = str(body.get("text") or "")
        if text:
            self.said.append(text)
            if self._person and not self._turn_check:
                # Haru answers the person: their joined words are a turn of their own now
                self._turn_check = True
                task = asyncio.create_task(self._person_turn_if_answered())
                self._side.add(task)
                task.add_done_callback(self._side.discard)
        pcm = self._decode(body)
        await self.on_frame(int(body.get("seq", self.frames - 1)), pcm, text, self.model_rate)

    async def _pump(self) -> None:
        over = False  # the node ended the dialogue or went away
        try:
            while True:
                msg = await self.queue.get()
                if msg is STREAM_LOST:
                    over = True
                    self.error = DialogueError("node_offline", "the node went away")
                    return
                if msg["type"] == "dialogue_frame":
                    self.clock.arrived(time.monotonic(), self._frame_ms(msg["body"]))
                    await self._frame(msg["body"])
                elif msg["type"] == "dialogue_end":
                    over = True
                    err = msg["body"].get("error")
                    if err and err.get("code") != "canceled":
                        self.error = DialogueError(err.get("code", "error"), err.get("message", ""))
                    return
        finally:
            if not over:  # the client went away while a frame was passed on: stop the model too
                await self.cancel()
            self.session.close_stream(self.stream_id)
            await self._finish()

    async def _finish(self) -> None:
        if self.segmenter is not None:
            rest = self.segmenter.flush()
            if rest is not None:
                self._utterance(rest)
        if self._tasks or self._side:
            await asyncio.gather(*self._tasks, *self._side, return_exceptions=True)
        async with self._gate:  # what is still held is never heard: the dialogue is over
            self.dropped += len(self._end_hold())
            self._pending.clear()
        if self._hold_timer is not None:
            self._hold_timer.cancel()
        async with self._order:
            await self._write_person()
            await self._write_haru(self._said_until(self._said_base + len(self.said)))
        await self._report(
            "end",
            frames=self.frames,
            passed=self.passed,
            dropped=self.dropped,
            skipped_silent=self.skipped_silent,
            utterances=self.utterances,
            skipped=self.skipped,
            fragments=self.fragments,
            lost=self.segmenter.lost if self.segmenter is not None else None,
            seconds=round(time.monotonic() - self._began, 1) if self._began else 0,
            **self.clock.report(),
            error=self.error.code if self.error is not None else None,
        )
        self.ended.set()

    # --- the transcript per turn (V3; all called under ``_order``) -----------------------------

    def _said_until(self, mark: int) -> str:
        """Haru's words up to its piece number ``mark`` (taken out of ``said``)."""
        cut = max(0, min(len(self.said), mark - self._said_base))
        text = clean("".join(self.said[:cut]))
        del self.said[:cut]
        self._said_base += cut
        return text

    async def _write_haru(self, text: str) -> bool:
        """Haru's turn as one message; a fragment is counted, not written."""
        if not text:
            return False
        if words(text) < FRAGMENT_WORDS:
            self.fragments += 1
            return False
        await self._keep("assistant", text)
        return True

    async def _write_person(self) -> None:
        """The person's cuts since Haru last had a turn, as one message."""
        if self._person:
            text, self._person = clean(" ".join(self._person)), []
            await self._keep("person", text)

    async def _person_turn_if_answered(self) -> None:
        """Haru began to answer: once it said a real turn's worth, the person's joined words are
        written (so the transcript does not wait for the person's next utterance)."""
        async with self._order:
            self._turn_check = False
            if self._person and self._answered():
                await self._write_person()

    def _answered(self) -> bool:
        """Whether Haru answered the person's joined cuts with a real turn: its words before the
        next cut that is not read yet (what comes after that cut may answer it instead)."""
        upto = min(self._marks.values(), default=self._said_base + len(self.said))
        return words("".join(self.said[: max(0, upto - self._said_base)])) >= FRAGMENT_WORDS

    def _utterance(self, pcm: bytes) -> None:
        """The person finished a sentence: what the model said before it is its turn, then the
        person's words follow (read in the background, in order)."""
        self.utterances += 1
        n = self.utterances
        speech_ms = int(self.segmenter.last_speech_ms) if self.segmenter is not None else 0
        if self.segmenter is not None and self.segmenter.last_carried_ms:
            self._carried_for[n] = int(self.segmenter.last_carried_ms)
        if len(self._tasks) >= MAX_WAITING_UTTERANCES:
            # the model's words before it stay in ``said`` and go with the next turn; counted, not
            # reported one by one (a client that sends faster than real time makes many)
            log.info("live dialogue: too many utterances wait to be read, one is skipped")
            self.skipped += 1
            return
        mark = self._said_base + len(self.said)  # Haru's words so far came before this cut
        self._marks[n] = mark
        if self._holds():
            self._pending.add(n)
            self._start_hold()  # cut without a quiet piece before (a long one): hold now too
        task = asyncio.create_task(self._read(n, speech_ms, mark, pcm, time.monotonic()))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _read(self, n: int, speech_ms: int, mark: int, pcm: bytes, ended_at: float) -> None:
        async with self._order:
            self._marks.pop(n, None)
            if self.transcribe is None:
                return
            started = time.monotonic()
            try:
                text = clean(await self.transcribe(pcm, self.rate, self.language))
            except Exception as exc:  # a transcript is a bonus: the talk goes on without it
                log.info("live dialogue: an utterance was not read (%s)", exc)
                text, reason = "", "no_transcript"
            else:
                reason = "empty"
                if text and artefact(text):
                    text, reason = "", "artefact"
                    self.fragments += 1
                elif self.echo(text, ended_at - len(pcm) / 2 / self.rate, ended_at):
                    text, reason = "", "echo"
            whisper_ms = int((time.monotonic() - started) * 1000)
            if not text:  # the person did not speak: Haru's turn goes on
                await self._routed(n, agent=False)
                if self._person and self._answered():
                    await self._write_person()  # a check that waited for this cut
                await self._utterance_report(
                    n, speech_ms, route="none", reason=reason, whisper_ms=whisper_ms
                )
                return
            # the person spoke: what Haru said before is its turn; a fragment of it is no answer,
            # so the person's cuts go on being one turn
            haru = self._said_until(mark)
            if words(haru) >= FRAGMENT_WORDS:
                await self._write_person()  # the person's earlier cuts, then Haru's answer
            await self._write_haru(haru)
            count = words(text)
            why = agent_reason(text)
            offer, self._offer = self._offer, None
            if why is None and offer is not None and is_confirmation(text):
                why = f"confirm:{self._offer_rule}"  # "ja, mach das": the request before is meant
            else:
                offer = None
            wants = self.agent is not None and not self.incognito and why is not None
            route = await self._routed(n, agent=wants)
            if route == "agent" and self.agent is not None and why is not None:
                # the agent answers it as a turn of the chat, which stores the person's message:
                # all of what they said since Haru last had a turn (with the request a yes means,
                # when it is not among them)
                before = [offer] if offer is not None and offer not in self._person else []
                text, self._person = clean(" ".join([*before, *self._person, text])), []
                out: dict[str, Any] | None = None
                try:
                    out = await self.agent(text, ended_at)
                except Exception:
                    log.exception("live dialogue: the agent's answer failed")
                    out = {"error": "failed"}
                finally:
                    self._agent_turn = False  # the hand-over keeps Haru muted until it played
                with contextlib.suppress(Exception):
                    await self.on_said("person", text)
                out = out or {}
                await self._utterance_report(
                    n,
                    speech_ms,
                    route="agent",
                    reason=why,
                    whisper_ms=whisper_ms,
                    words=count,
                    first_word_ms=out.get("first_word_ms"),
                    filler=bool(out.get("filler")),
                    background=out.get("background"),
                    error=out.get("error"),
                )
                return
            self._person.append(text)
            rule = topic_rule(text) if why is None or not why.startswith("confirm:") else None
            if rule is not None:
                self._offer, self._offer_rule = text, rule
            elif offer is not None and route != "agent":
                # a yes whose route came late: the request it meant still waits for one
                self._offer = offer
            if self._answered():
                await self._write_person()  # Haru's held answer to it was released already
            late_reason = "timeout" if route == "late" else "no_agent"
            reason = "small_talk" if why is None else late_reason
            await self._utterance_report(
                n,
                speech_ms,
                route="haru",
                reason=reason,
                whisper_ms=whisper_ms,
                words=count,
            )

    async def _utterance_report(
        self, n: int, speech_ms: int, *, route: str, reason: str, **more: Any
    ) -> None:
        """The event of one utterance, with Haru's frames passed on and dropped since the last."""
        passed, dropped = self.passed - self._mark[0], self.dropped - self._mark[1]
        if n in self._carried_for:  # the utterance began with a short piece before a pause
            more["carried_ms"] = self._carried_for.pop(n)
        self._mark = (self.passed, self.dropped)
        await self._report(
            "utterance",
            n=n,
            speech_ms=speech_ms,
            route=route,
            reason=reason,
            **more,
            held_ms=self._held_for.pop(n, 0),
            haru_passed=passed,
            haru_dropped=dropped,
        )

    async def _report(self, event: str, **fields: Any) -> None:
        """One event of the diagnostics: a log line and, for an admin's client, a ``diag``.
        Never any spoken text."""
        body = {"event": event, "dialogue": self.stream_id[:8], **fields}
        log.info(
            "voice dialogue %s %s",
            event,
            " ".join(
                f"{k}={_logged(v)}" for k, v in body.items() if k != "event" and v is not None
            ),
        )
        if self.diag is not None:
            with contextlib.suppress(Exception):
                await self.diag(body)

    async def _keep(self, who: str, text: str) -> None:
        if self.incognito:
            return
        if self.conversation_id is not None:
            try:
                await self.write("user" if who == "person" else "assistant", text)
            except LookupError:
                log.info("live dialogue: the conversation is gone, the transcript is not kept")
        with contextlib.suppress(Exception):
            await self.on_said(who, text)


async def role_of(
    sessionmaker: Any,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    language: str,
    person: str = "",
) -> dict[str, Any]:
    """The options of a dialogue in this conversation: its persona's (else the default persona's)
    role and voice. Only what this user may read (D20)."""
    async with sessionmaker() as db:
        personas = PersonaStore(db, user_id)
        persona = None
        if conversation_id is not None:
            conv = await ChatStore(db, user_id).get_conversation(conversation_id)
            ref = conv.persona_ref if conv is not None else None
            if ref:
                with contextlib.suppress(ValueError):
                    persona = await personas.get(uuid.UUID(ref.split("@", 1)[0]))
        if persona is None:
            persona = await personas.default()
    from topcoat_hub.voice import VOICE_NAME  # the same names as the voices of voice.speak

    voice = (persona.defaults or {}).get("voice") if persona is not None else None
    voice = voice if isinstance(voice, str) and VOICE_NAME.match(voice) else None
    return role_options(persona, language, voice, person)


async def keep_message(
    sessionmaker: Any, user_id: uuid.UUID, conversation_id: uuid.UUID, role: str, text: str
) -> None:
    """One line of the transcript as a message of the person's conversation, marked as heard by the
    voice (LookupError for a conversation that is not theirs)."""
    async with sessionmaker() as db:
        await ChatStore(db, user_id).add_message(conversation_id, role, text, origin=VOICE_ORIGIN)
        await db.commit()


def caller_key(caller: Caller, conversation_id: uuid.UUID | None) -> str:
    return f"{caller.user_id}:{conversation_id or 'none'}"
