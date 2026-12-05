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
- **Diagnostics** (D127 *One conversation* V4, #438): one log line when a dialogue starts, one per
  utterance (its route and why, how long whisper took, the agent's first word, Haru's frames passed
  on and dropped) and one when it ends, without any spoken text; the same events go to an admin's
  client (``diag``).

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
from topcoat_hub.personas import PersonaStore, render
from topcoat_hub.protocol import envelope
from topcoat_hub.tools import Caller
from topcoat_hub.voice_agent import agent_reason

log = logging.getLogger(__name__)

DIALOGUE = "voice.dialogue"
# the model loads in about 3 s (#59); the first frame says it listens
FIRST_FRAME_TIMEOUT = 30.0
# one dialogue_audio holds at most 64 KiB of samples (proto/v1/dialogue_audio.schema.json)
MAX_CHUNK_BYTES = 64 * 1024
MAX_TEXT = 2000  # persona, situation (the node's limits)
MAX_NAME = 64
# the person's speech, cut into utterances for the transcript: a pause of this long ends one; one
# that runs on is cut anyway (whisper reads 30 s at a time); a cough is no utterance
SILENCE_LEVEL = 500  # RMS of 16-bit samples below which a chunk counts as quiet
PAUSE_MS = 800
MAX_UTTERANCE_MS = 30_000
MIN_SPEECH_MS = 300
# what voice.transcribe takes (MAX_PCM_BYTES of voice.py), and how many utterances may wait to be
# read: a client can send audio faster than real time, and each waiting one holds its samples
MAX_UTTERANCE_BYTES = 2_500_000 - 44
MAX_WAITING_UTTERANCES = 4
GENDERS = ("female", "male")
LANGUAGE_NAMES = {"de": ("Deutsch", "German"), "en": ("English", "English")}
_SPACES = re.compile(r"\s+")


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

    def __init__(self, rate: int) -> None:
        self.rate = rate
        self.buf = bytearray()
        self.speech_ms = 0.0
        self.quiet_ms = 0.0
        self.last_speech_ms = 0.0  # how much speech the utterance last cut held

    def _ms(self, pcm: bytes | bytearray) -> float:
        return len(pcm) / 2 / self.rate * 1000

    def feed(self, pcm: bytes) -> bytes | None:
        """A finished utterance when this chunk ends one, else ``None``."""
        ms = self._ms(pcm)
        loud = rms(pcm) >= SILENCE_LEVEL
        if not loud and self.speech_ms == 0:
            return None  # quiet before anyone speaks: nothing to keep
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
        if self.quiet_ms >= PAUSE_MS or self._ms(self.buf) >= MAX_UTTERANCE_MS:
            return self.flush()
        return None

    def flush(self) -> bytes | None:
        """What is left as an utterance (``None`` when it holds too little speech)."""
        out, enough = bytes(self.buf), self.speech_ms >= MIN_SPEECH_MS
        self.last_speech_ms = self.speech_ms
        self.buf.clear()
        self.speech_ms = self.quiet_ms = 0.0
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
        text = render(persona.components or {}, persona.example or {}, lang).text
    opts["persona"] = clean(f"{text} {speak}")[:MAX_TEXT]
    who = f" with {clean(person)[:MAX_NAME]}" if person.strip() else ""
    opts["situation"] = clean(
        f"A live spoken conversation{who} through Topcoat, the household's own assistant. "
        f"Keep turns short and natural. {speak}"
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
    said: list[str] = field(default_factory=list)
    segmenter: Segmenter | None = None
    pump: asyncio.Task[None] | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    error: DialogueError | None = None
    # the hand-over to the text agent (#253): the utterance and when it ended -> its answer is
    # spoken; while ``muted()`` says so the model's frames are dropped (it yields)
    # the agent's turn returns what the client is told of it (first word, filler, background)
    agent: Callable[[str, float], Awaitable[dict[str, Any] | None]] | None = None
    muted: Callable[[], bool] = lambda: False
    dropped: int = 0
    # the diagnostics (#438): where it runs, Haru's frames passed on, the utterances so far
    node: str = ""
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
            self.segmenter = Segmenter(self.rate)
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
            voice=self._voice or "own",
            voice_missing=self.voice_missing,
            load_ms=self._load_ms,
            transcript=self.segmenter is not None,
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

    async def hang_up(self) -> None:
        """End once the model heard the audio sent (its last frames still come)."""
        if not self.ended.is_set():
            await self.session.send(envelope("dialogue_hang_up", {"stream_id": self.stream_id}))

    async def cancel(self) -> None:
        """End at once (the client went away)."""
        with contextlib.suppress(Exception):
            await self.session.send(envelope("proxy_cancel", {"stream_id": self.stream_id}))

    async def _frame(self, body: dict[str, Any]) -> None:
        self.frames += 1
        if self.muted():  # the agent's answer plays: the model listens but is not heard
            self.dropped += 1
            return
        self.passed += 1
        text = str(body.get("text") or "")
        if text:
            self.said.append(text)
        try:
            pcm = base64.b64decode(str(body.get("pcm") or ""), validate=True)
        except ValueError:
            pcm = b""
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
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        async with self._order:
            await self._flush_said()
        await self._report(
            "end",
            frames=self.frames,
            passed=self.passed,
            dropped=self.dropped,
            utterances=self.utterances,
            skipped=self.skipped,
            seconds=round(time.monotonic() - self._began, 1) if self._began else 0,
            error=self.error.code if self.error is not None else None,
        )
        self.ended.set()

    async def _flush_said(self) -> None:
        """What the model said since the last flush, as one message (called under ``_order``)."""
        text = clean("".join(self.said))
        self.said.clear()
        if text:
            await self._keep("assistant", text)

    def _utterance(self, pcm: bytes) -> None:
        """The person finished a sentence: what the model said before it is its turn, then the
        person's words follow (read in the background, in order)."""
        self.utterances += 1
        n = self.utterances
        speech_ms = int(self.segmenter.last_speech_ms) if self.segmenter is not None else 0
        if len(self._tasks) >= MAX_WAITING_UTTERANCES:
            # the model's words before it stay in ``said`` and go with the next turn; counted, not
            # reported one by one (a client that sends faster than real time makes many)
            log.info("live dialogue: too many utterances wait to be read, one is skipped")
            self.skipped += 1
            return
        before = clean("".join(self.said))
        self.said.clear()
        task = asyncio.create_task(self._read(n, speech_ms, before, pcm, time.monotonic()))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _read(self, n: int, speech_ms: int, before: str, pcm: bytes, ended_at: float) -> None:
        async with self._order:
            if before:
                await self._keep("assistant", before)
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
            whisper_ms = int((time.monotonic() - started) * 1000)
            if not text:
                await self._utterance_report(
                    n, speech_ms, route="none", reason=reason, whisper_ms=whisper_ms
                )
                return
            words = len(text.split())
            why = agent_reason(text)
            if self.agent is not None and not self.incognito and why is not None:
                # the agent answers it as a turn of the chat, which stores the person's message
                out: dict[str, Any] | None = None
                try:
                    out = await self.agent(text, ended_at)
                except Exception:
                    log.exception("live dialogue: the agent's answer failed")
                    out = {"error": "failed"}
                with contextlib.suppress(Exception):
                    await self.on_said("person", text)
                out = out or {}
                await self._utterance_report(
                    n,
                    speech_ms,
                    route="agent",
                    reason=why,
                    whisper_ms=whisper_ms,
                    words=words,
                    first_word_ms=out.get("first_word_ms"),
                    filler=bool(out.get("filler")),
                    background=out.get("background"),
                    error=out.get("error"),
                )
                return
            await self._keep("person", text)
            await self._utterance_report(
                n,
                speech_ms,
                route="haru",
                reason="small_talk" if why is None else "no_agent",
                whisper_ms=whisper_ms,
                words=words,
            )

    async def _utterance_report(
        self, n: int, speech_ms: int, *, route: str, reason: str, **more: Any
    ) -> None:
        """The event of one utterance, with Haru's frames passed on and dropped since the last."""
        passed, dropped = self.passed - self._mark[0], self.dropped - self._mark[1]
        self._mark = (self.passed, self.dropped)
        await self._report(
            "utterance",
            n=n,
            speech_ms=speech_ms,
            route=route,
            reason=reason,
            **more,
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
    """One line of the transcript as a message of the person's conversation (LookupError for a
    conversation that is not theirs)."""
    async with sessionmaker() as db:
        await ChatStore(db, user_id).add_message(conversation_id, role, text)
        await db.commit()


def caller_key(caller: Caller, conversation_id: uuid.UUID | None) -> str:
    return f"{caller.user_id}:{conversation_id or 'none'}"
