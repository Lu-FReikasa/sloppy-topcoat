"""The voice path from a client to the node's voice services (D127, issue #55).

The browser or the desktop client holds one WebSocket to the hub (``api/voice.py``) over the
person's TLS connection. It sends recorded audio in chunks and gets the transcript back; it sends
the text of an answer, sentence by sentence as the answer is written, and gets audio chunks back.
This module is the part without the socket: which node may do it for this person, the WAV around
the raw recording, the pieces a text is spoken in, the voice of the conversation's persona.

The rules it keeps:

- **Nothing is stored.** The audio lives in memory for one request. The calls go through
  :meth:`ToolService.invoke` (grant, node config, schema: every check of a capability call) and are
  audited without their input or output (``private``), an incognito one too: the row says that
  a call happened, never what was said.
- **The transcript is not sent anywhere from here.** The client posts it as the person's message
  through the normal chat path, so every rule of the chat applies to it and a spoken "yes" is the
  same as a typed one: it never confirms an action, the approval cards stay click or key
  (D15, D83). Nothing in this module or its socket reaches an approval.
"""

import asyncio
import base64
import logging
import re
import struct
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import origin_marks
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.inbox import Candidate, InboxStore
from topcoat_hub.personas import PersonaStore
from topcoat_hub.protocol import envelope
from topcoat_hub.tools import MAX_INPUT_BYTES, Caller, ToolError, ToolService
from topcoat_hub.voice_agent import Floor, Handoff, Play
from topcoat_hub.voice_cascade import (
    FILLER_AFTER,
    MAX_SPOKEN_PIECES,
    CascadeDialogue,
    note,
    small_talk,
)
from topcoat_hub.voice_dialogue import (
    DIALOGUE,
    MIN_PAUSE_MS,
    PAUSE_MS,
    ROUTE_HOLD_MS,
    Diag,
    DialogueError,
    Frame,
    LiveDialogue,
    Said,
    caller_key,
    keep_message,
    role_of,
)
from topcoat_hub.voice_pronunciation import respell

log = logging.getLogger(__name__)

TRANSCRIBE = "voice.transcribe"
SPEAK = "voice.speak"

# the node's limits (node/internal/voice/voice.go): a WAV of at most 2.5 MB, 600 characters a call
MAX_WAV_BYTES = 2_500_000
WAV_HEADER_BYTES = 44
MAX_PCM_BYTES = MAX_WAV_BYTES - WAV_HEADER_BYTES
MAX_PIECE_CHARS = 600
# what one ``speak`` request may hold: a long answer, not a book
MAX_SPEAK_CHARS = 8000
MIN_RATE, MAX_RATE = 8000, 48000
# whisper on a CPU takes a while for a minute of speech; Piper is quick
TRANSCRIBE_TIMEOUT = 120.0
SPEAK_TIMEOUT = 60.0
# the base64 of the largest WAV plus the few other fields
TRANSCRIBE_INPUT_BYTES = (MAX_WAV_BYTES * 4) // 3 + 4096
PRIVATE = "voice: audio and speech are not kept (D127)"
# a spoken answer without a first sentence after this long goes on in the background (D127); the
# live setting ``voice_background_after_seconds`` overrides it
BACKGROUND_AFTER = 20.0
# the inbox note of a late answer when the dialogue was over by then
LATER_TITLE = {"de": "Antwort auf deine Frage: {asked}", "en": "Answer to your question: {asked}"}
LATER_FAILED = {
    "de": "Keine Antwort auf deine Frage: {asked}",
    "en": "No answer to your question: {asked}",
}

VOICE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# who answers in a live conversation (live setting ``voice_route``): the agent of the chat alone, or
# a full-duplex speech model in front of it (D127)
CASCADE, HOLD = "cascade", "hold"
LANGUAGE = re.compile(r"^(auto|[a-z]{2,3})$")
# at most one warm-up of a node's dialogue model this often (the Voice page opened again and again)
WARM_EVERY = 30.0


class VoiceError(Exception):
    """A voice request that cannot be done; ``code`` goes to the client."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def wav(pcm: bytes, rate: int) -> bytes:
    """A mono 16-bit PCM WAV around raw little-endian samples."""
    if not MIN_RATE <= rate <= MAX_RATE:
        raise VoiceError("invalid_audio", f"the sample rate must be {MIN_RATE} to {MAX_RATE} Hz")
    if len(pcm) % 2:
        pcm = pcm[:-1]  # half a sample is a broken chunk's end
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    header += b"data" + struct.pack("<I", len(pcm))
    return header + pcm


_SENTENCE_END = re.compile(r"(?<=[.!?…:;])\s+|\n+")
_MARKUP = [
    (re.compile(r"```.*?(```|$)", re.S), " "),  # code is not read out
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"!\[[^\]]*\]\([^)]*\)"), " "),  # an image
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),  # a link: its text
    (re.compile(r"https?://\S+"), " "),
    (re.compile(r"^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+", re.M), ""),
    (re.compile(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1"), r"\2"),
    (re.compile(r"\|"), " "),
]


def speakable(text: str) -> str:
    """The text without the marks of Markdown and of its origins ("[live E1]") that a voice would
    read out as signs."""
    for pattern, repl in _MARKUP:
        text = pattern.sub(repl, text)
    text = origin_marks.strip(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def pieces(text: str, limit: int = MAX_PIECE_CHARS) -> list[str]:
    """The text in the pieces it is spoken in: one sentence each (the first sound comes sooner),
    a sentence longer than ``limit`` cut at a comma or a space before it."""
    out: list[str] = []
    for sentence in _SENTENCE_END.split(speakable(text)):
        rest = sentence.strip()
        while len(rest) > limit:
            cut = max(rest.rfind(", ", 0, limit), rest.rfind(" ", 0, limit))
            cut = cut + 1 if cut > limit // 3 else limit
            out.append(rest[:cut].strip())
            rest = rest[cut:].strip()
        if any(ch.isalnum() for ch in rest):
            out.append(rest)
    return out


@dataclass(frozen=True)
class Availability:
    transcribe: bool
    speak: bool
    dialogue: bool = False  # a live dialogue with a full-duplex model (#251)

    def view(self) -> dict[str, bool]:
        return {"transcribe": self.transcribe, "speak": self.speak, "dialogue": self.dialogue}


class VoiceService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], tools: ToolService) -> None:
        self.sessionmaker = sessionmaker
        self.tools = tools
        # the live dialogues going on: one per conversation (#251)
        self.live: dict[str, LiveDialogue | CascadeDialogue] = {}
        # who answers (main wires the live setting ``voice_route``)
        self.route: Callable[[], str] = lambda: HOLD
        # stop the answer that is being written into a message (main wires chat_runs)
        self.stop_answer: Callable[[uuid.UUID, int], Awaitable[Any]] | None = None
        self._watchers: set[asyncio.Task[None]] = set()
        # the text agent of the chat for the live voice (#253): (user, conversation, utterance) ->
        # its answer as events (main wires api/chat.voice_turn); None = Haru answers everything
        self.answer: Callable[..., AsyncIterator[tuple[str, Any]]] | None = None
        # seconds without a first sentence after which a spoken answer goes on in the background
        # (D127; main wires the live setting ``voice_background_after_seconds``; 0 = never)
        self.background_after: Callable[[], float] = lambda: BACKGROUND_AFTER
        # how long Haru's answer waits for the route of an utterance, and the pause that ends one
        # (D127 V2, #438; main wires the live settings ``voice_route_hold_ms``/``voice_pause_ms``)
        self.hold_ms: Callable[[], int] = lambda: ROUTE_HOLD_MS
        self.pause_ms: Callable[[], int] = lambda: PAUSE_MS
        # are English computing words respelled for a German voice (main wires the live setting
        # ``voice_pronunciation``)?
        self.pronunciation: Callable[[], bool] = lambda: False
        # the event bus (main): a late answer told in the inbox wakes the person's GUI
        self.bus: Any = None
        # answers that went on in the background and are announced when they end
        self._later: set[asyncio.Task[None]] = set()
        # when each node was last asked to warm its dialogue model up (monotonic seconds)
        self._warmed: dict[uuid.UUID, float] = {}

    def talking(self) -> bool:
        """Is a live dialogue running anywhere (the gateway reloads no model for a fill then)?"""
        return any(not d.ended.is_set() for d in self.live.values())

    async def _node(
        self, caller: Caller, capability: str, prefer: uuid.UUID | None = None
    ) -> uuid.UUID | None:
        """A connected node that offers the capability and that this person may use there;
        ``prefer`` when it is one of them (the live dialogue's own node speaks the agent's answers,
        D127 V1)."""
        nodes = [
            uuid.UUID(entry["node_id"])
            for entry in await self.tools.usable_tools(caller)
            if entry["capability"] == capability
        ]
        if prefer is not None and prefer in nodes:
            return prefer
        return nodes[0] if nodes else None

    async def available(self, caller: Caller) -> Availability:
        usable = {e["capability"] for e in await self.tools.usable_tools(caller)}
        listens, speaks = TRANSCRIBE in usable, SPEAK in usable
        live = (listens and speaks) if self.route() == CASCADE else DIALOGUE in usable
        return Availability(listens, speaks, live)

    async def _call(
        self,
        caller: Caller,
        capability: str,
        tool_input: dict[str, Any],
        *,
        wait_seconds: float,
        max_input_bytes: int | None = None,
        prefer: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        node_id = await self._node(caller, capability, prefer)
        if node_id is None:
            raise VoiceError(
                "no_voice_node",
                f"no connected node offers {capability} to you (switch on tools.voice on a node)",
            )
        try:
            result = await self.tools.invoke(
                caller,
                node_id,
                capability,
                tool_input,
                private=PRIVATE,
                wait_seconds=wait_seconds,
                max_input_bytes=max_input_bytes or MAX_INPUT_BYTES,
            )
        except ToolError as exc:
            raise VoiceError(exc.code, exc.message) from exc
        if not result.get("ok"):
            err = result.get("error") or {}
            raise VoiceError(err.get("code", "error"), err.get("message", f"{capability} failed"))
        output = result.get("output")
        if not isinstance(output, dict):
            raise VoiceError("error", f"{capability} gave no answer")
        return output

    async def transcribe(
        self, caller: Caller, pcm: bytes, rate: int, language: str = "auto"
    ) -> dict[str, str]:
        """The text of one recording (raw 16-bit mono samples at ``rate``)."""
        if not pcm:
            return {"text": "", "language": ""}
        if len(pcm) > MAX_PCM_BYTES:
            raise VoiceError("too_long", "the recording is too long")
        if not LANGUAGE.match(language):
            raise VoiceError("invalid_input", "the language must be auto or a language code")
        audio = base64.b64encode(wav(pcm, rate)).decode("ascii")
        out = await self._call(
            caller,
            TRANSCRIBE,
            {"audio_base64": audio, "language": language},
            wait_seconds=TRANSCRIBE_TIMEOUT,
            max_input_bytes=TRANSCRIBE_INPUT_BYTES,
        )
        return {"text": str(out.get("text", "")).strip(), "language": str(out.get("language", ""))}

    def _said(self, text: str, voice: str | None) -> str:
        """``text`` as ``voice`` gets it, with the pronunciation aid when that is on."""
        said = respell(text, voice) if self.pronunciation() else text
        # a respelling may be longer; past the node's limit the piece would lose its end
        return said if len(said) <= MAX_PIECE_CHARS else text

    async def speak(
        self,
        caller: Caller,
        text: str,
        voice: str | None = None,
        node: uuid.UUID | None = None,
    ) -> bytes:
        """One piece (at most 600 characters) as a WAV, on ``node`` when it offers voice.speak to
        this person. A persona's voice that the node does not have is not a failure: the node's own
        voice speaks then."""
        text = text[:MAX_PIECE_CHARS]
        tool_input: dict[str, Any] = {"text": self._said(text, voice)}
        if voice:
            tool_input["voice"] = voice
        try:
            out = await self._call(
                caller,
                SPEAK,
                tool_input,
                wait_seconds=SPEAK_TIMEOUT,
                prefer=node,
            )
        except VoiceError as exc:
            if not voice or exc.code in ("no_voice_node", "not_granted", "node_offline"):
                raise
            log.info("voice %s failed (%s), speaking with the node's voice", voice, exc.code)
            out = await self._call(
                caller,
                SPEAK,
                {"text": self._said(text, None)},
                wait_seconds=SPEAK_TIMEOUT,
                prefer=node,
            )
        try:
            return base64.b64decode(str(out.get("audio_base64", "")), validate=True)
        except ValueError as exc:
            raise VoiceError("error", "voice.speak gave no audio") from exc

    async def voice_of(self, user_id: uuid.UUID, conversation_id: uuid.UUID | None) -> str | None:
        """The voice of the persona this conversation speaks with (else of the person's default
        persona); ``None`` = the node's own voice. Only what this user may read (D20)."""
        async with self.sessionmaker() as db:
            personas = PersonaStore(db, user_id)
            persona = None
            if conversation_id is not None:
                conv = await ChatStore(db, user_id).get_conversation(conversation_id)
                ref = conv.persona_ref if conv is not None else None
                if ref:
                    try:
                        persona = await personas.get(uuid.UUID(ref.split("@", 1)[0]))
                    except ValueError:
                        persona = None
            if persona is None:
                persona = await personas.default()
            name = (persona.defaults or {}).get("voice") if persona is not None else None
        return name if isinstance(name, str) and VOICE_NAME.match(name) else None

    # --- the live dialogue (#251) ---------------------------------------------------------------

    async def warm(
        self,
        caller: Caller,
        conversation_id: uuid.UUID | None,
        language: str,
        person: str = "",
    ) -> bool:
        """Load the dialogue model on the node a live dialogue would take, in the voice of the
        conversation's persona (D127 speed plan: the Voice page opened). Nothing is answered; the
        node keeps the model for its warm time. At most one warm-up per node every WARM_EVERY
        seconds. Returns whether one was sent."""
        if self.route() == CASCADE:
            return False  # no speech model takes part
        node_id = await self._node(caller, DIALOGUE)
        session = self.tools.sessions.get(node_id) if node_id is not None else None
        if node_id is None or session is None:
            return False
        now = time.monotonic()
        if now - self._warmed.get(node_id, -WARM_EVERY) < WARM_EVERY:
            return False
        self._warmed[node_id] = now
        try:
            options = await role_of(
                self.sessionmaker, caller.user_id, conversation_id, language, person
            )
        except LookupError:
            options = {}
        body: dict[str, Any] = {}
        if options.get("voice"):
            body["voice"] = options["voice"]
        if options.get("language") and options["language"] != "auto":
            body["language"] = options["language"]
        await session.send(envelope("dialogue_warm", body))
        return True

    async def start_live(
        self,
        caller: Caller,
        *,
        rate: int,
        language: str,
        conversation_id: uuid.UUID | None,
        incognito: bool,
        on_frame: Frame,
        on_said: Said,
        person: str = "",
        user: Any = None,
        on_agent_audio: Play | None = None,
        on_agent_answer: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_diag: Diag | None = None,
        on_playback: Callable[[str], Awaitable[None]] | None = None,
    ) -> LiveDialogue | CascadeDialogue:
        """Open a live dialogue: with the agent of the chat alone (route ``cascade``), or on a node
        that offers ``voice.dialogue`` to this person, in the role of the conversation's persona. A
        voice the node lacks is dropped (its own speaks)."""
        if not MIN_RATE <= rate <= MAX_RATE:
            raise DialogueError("invalid_input", "the sample rate is out of range")
        key = caller_key(caller, conversation_id)
        if key in self.live:
            raise DialogueError("busy", "this conversation already has a live dialogue")
        if conversation_id is not None and not incognito:
            async with self.sessionmaker() as db:
                if await ChatStore(db, caller.user_id).get_conversation(conversation_id) is None:
                    raise DialogueError("not_found", "there is no such conversation")
        if self.route() == CASCADE:
            if conversation_id is None or incognito:
                raise DialogueError(
                    "needs_chat", "a live conversation needs a chat it can be written into"
                )
            if on_agent_audio is None or on_agent_answer is None or on_playback is None:
                raise DialogueError("error", "the client cannot play a live conversation")
            return await self._start_cascade(
                key,
                caller,
                user,
                conversation_id,
                rate,
                language,
                on_said=on_said,
                play=on_agent_audio,
                on_answer=on_agent_answer,
                playback=on_playback,
                diag=on_diag,
            )
        node_id = await self._node(caller, DIALOGUE)
        session = self.tools.sessions.get(node_id) if node_id is not None else None
        if session is None:
            raise DialogueError(
                "no_voice_node",
                f"no connected node offers {DIALOGUE} to you (switch on tools.voice.dialogue)",
            )
        options = await role_of(
            self.sessionmaker, caller.user_id, conversation_id, language, person
        )
        has_reader = TRANSCRIBE in {e["capability"] for e in await self.tools.usable_tools(caller)}
        # where the agent's answers are spoken: the dialogue's own node when it can (one voice)
        speaker = await self._node(caller, SPEAK, prefer=node_id)

        async def read(pcm: bytes, at: int, lang: str) -> str:
            return (await self.transcribe(caller, pcm, at, lang))["text"]

        async def write(role: str, text: str) -> None:
            if conversation_id is not None:  # a dialogue without one keeps no transcript
                await keep_message(self.sessionmaker, caller.user_id, conversation_id, role, text)

        handing_over = (
            self.answer is not None
            and user is not None
            and conversation_id is not None
            and not incognito
            and on_agent_audio is not None
        )
        # the hand-overs that play or wait in the background; one speaks at a time (``floor``)
        current: list[Handoff] = []
        floor = Floor()
        live_now: list[LiveDialogue] = []

        def muted() -> bool:
            return any(h.muted() for h in current)

        def live() -> bool:
            return bool(live_now) and not live_now[0].ended.is_set()

        async def agent(text: str, ended_at: float) -> dict[str, Any] | None:
            answer, conv = self.answer, conversation_id
            if answer is None or on_agent_audio is None or conv is None:
                return None  # only set when all three are there (handing_over)

            async def speak(piece: str) -> bytes:
                # the dialogue's own node, whose Piper voice Haru speaks in too (D127 V1)
                return await self.speak(caller, piece, options.get("voice"), node=node_id)

            async def told(asked: str, out: dict[str, Any]) -> None:
                await self._tell_later(caller.user_id, conv, asked, out, language)

            handoff = Handoff(
                lambda said: answer(user, conv, said),
                speak,
                on_agent_audio,
                language,
                background_after=max(0.0, float(self.background_after())),
                live=live,
                told=told,
                floor=floor,
            )
            current[:] = [h for h in current if h.background] + [handoff]
            try:
                out = await handoff.run(text, ended_at)
                if on_agent_answer is not None:
                    await on_agent_answer(out)
            finally:
                if handoff.later is None:
                    current.remove(handoff)
            if handoff.later is not None:
                watch = asyncio.create_task(self._announce_later(handoff, current, on_agent_answer))
                self._later.add(watch)
                watch.add_done_callback(self._later.discard)
            return out

        self.live[key] = placeholder = LiveDialogue(  # holds the place while the model loads
            session, "", rate, language, conversation_id, incognito, on_frame, on_said, write, None
        )
        try:
            for attempt in (options, {k: v for k, v in options.items() if k != "voice"}):
                dialogue = LiveDialogue(
                    session,
                    str(uuid.uuid4()),
                    rate,
                    language,
                    conversation_id,
                    incognito,
                    on_frame,
                    on_said,
                    write,
                    read if has_reader else None,
                    agent=agent if handing_over else None,
                    muted=muted,
                    node=str(node_id),
                    speak_node=str(speaker) if speaker is not None else "",
                    voice_missing="voice" in options and "voice" not in attempt,
                    diag=on_diag,
                    hold_ms=max(0, int(self.hold_ms())),
                    pause_ms=max(MIN_PAUSE_MS, int(self.pause_ms())),
                )
                try:
                    await dialogue.open(attempt)
                except DialogueError as exc:
                    lacks_voice = exc.code == "invalid_args" and "voice" in exc.message
                    if "voice" in attempt and lacks_voice:
                        log.info("dialogue voice %s missing, the model's own speaks", attempt)
                        continue
                    raise
                self.live[key] = dialogue
                live_now[:] = [dialogue]
                watch = asyncio.create_task(self._forget_when_ended(key, dialogue))
                self._watchers.add(watch)
                watch.add_done_callback(self._watchers.discard)
                return dialogue
            raise DialogueError("error", "the dialogue did not start")
        finally:
            if self.live.get(key) is placeholder:
                del self.live[key]

    async def _start_cascade(
        self,
        key: str,
        caller: Caller,
        user: Any,
        conversation_id: uuid.UUID,
        rate: int,
        language: str,
        *,
        on_said: Said,
        play: Play,
        on_answer: Callable[[dict[str, Any]], Awaitable[None]],
        playback: Callable[[str], Awaitable[None]],
        diag: Diag | None,
    ) -> CascadeDialogue:
        """A live conversation with the agent of the chat alone (voice_cascade.py)."""
        answer = self.answer
        can = await self.available(caller)
        if answer is None or user is None or not (can.transcribe and can.speak):
            raise DialogueError(
                "no_voice_node",
                f"no connected node offers {TRANSCRIBE} and {SPEAK} to you "
                "(switch on tools.voice on a node)",
            )
        # one node for the whole talk, so its voice does not change between two sentences
        speaker = await self._node(caller, SPEAK)
        floor = Floor()
        current: list[Handoff] = []

        async def read(pcm: bytes, at: int, lang: str) -> str:
            return (await self.transcribe(caller, pcm, at, lang))["text"]

        async def speak(piece: str) -> bytes:
            # read per piece: a voice chosen while the talk goes on speaks from then on (#619)
            voice = await self.voice_of(caller.user_id, conversation_id)
            return await self.speak(caller, piece, voice, node=speaker)

        async def told(asked: str, out: dict[str, Any]) -> None:
            await self._tell_later(caller.user_id, conversation_id, asked, out, language)

        def make(heard: str | None) -> Handoff:
            return Handoff(
                lambda said: answer(
                    user,
                    conversation_id,
                    said,
                    note=note(language, heard),
                    tools="off" if small_talk(said) else "auto",
                ),
                speak,
                play,
                language,
                background_after=max(0.0, float(self.background_after())),
                live=lambda: not dialogue.ended.is_set(),
                told=told,
                floor=floor,
                filler_after=FILLER_AFTER,
                max_pieces=MAX_SPOKEN_PIECES,
            )

        async def stop(message_id: int) -> None:
            if self.stop_answer is not None:
                await self.stop_answer(caller.user_id, message_id)

        def follow(handoff: Handoff) -> None:
            current.append(handoff)
            watch = asyncio.create_task(self._announce_later(handoff, current, on_answer))
            self._later.add(watch)
            watch.add_done_callback(self._later.discard)

        dialogue = CascadeDialogue(
            rate,
            language,
            read,
            make,
            floor,
            on_said,
            playback,
            on_answer,
            stop,
            follow,
            pause_ms=max(MIN_PAUSE_MS, int(self.pause_ms())),
            diag=diag,
        )
        self.live[key] = dialogue
        watch = asyncio.create_task(self._forget_when_ended(key, dialogue))
        self._watchers.add(watch)
        watch.add_done_callback(self._watchers.discard)
        return dialogue

    async def _announce_later(
        self,
        handoff: Handoff,
        current: list[Handoff],
        on_answer: Callable[[dict[str, Any]], Awaitable[None]] | None,
    ) -> None:
        """An answer that went on in the background: tell the client when it was announced in the
        voice (the dialogue still goes on); otherwise ``Handoff.told`` left an inbox note."""
        try:
            out = await handoff.later if handoff.later is not None else None
            if out is not None and on_answer is not None:
                await on_answer(out)
        except Exception:
            log.exception("voice: a late answer could not be told")
        finally:
            if handoff in current:
                current.remove(handoff)

    async def _tell_later(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        asked: str,
        out: dict[str, Any],
        language: str,
    ) -> None:
        """The dialogue is over when a late answer ends: a note in the person's inbox that opens
        the conversation (the answer itself is a message there already)."""
        lang = language if language in LATER_TITLE else "en"
        failed = out.get("error") is not None and not str(out.get("content") or "").strip()
        said = " ".join(asked.split())
        said = said if len(said) <= 80 else said[:79].rstrip() + "…"
        title = (LATER_FAILED if failed else LATER_TITLE)[lang].format(asked=said)
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        async with self.sessionmaker() as db:
            conv = await ChatStore(db, user_id).get_conversation(conversation_id)
            if conv is None:
                return  # deleted meanwhile: nothing to point at
            await InboxStore(db, user_id).add(
                Candidate(
                    kind="voice_answer",
                    source_type="voice_answer",
                    source_ref=f"{conversation_id}:{stamp}",
                    title=title,
                    summary=speakable(str(out.get("content") or ""))[:500],
                    application=conv.application or "chat",
                    ref={"module": "page.chat", "props": {"id": str(conversation_id)}},
                )
            )
            await db.commit()
        if self.bus is not None:
            self.bus.publish("inbox", {"_user": str(user_id)})

    async def _forget_when_ended(self, key: str, dialogue: LiveDialogue | CascadeDialogue) -> None:
        await dialogue.ended.wait()
        if self.live.get(key) is dialogue:
            del self.live[key]
