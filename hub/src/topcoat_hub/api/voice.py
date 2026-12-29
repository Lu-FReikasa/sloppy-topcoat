"""The voice WebSocket (D127, issue #55; docs/HUB-API.md "Voice"): audio chunks in, transcript out;
answer text in, audio chunks out; cancel at any time (barge-in, #60 builds on it).

A browser cannot put a header on a WebSocket, so the token is the first frame. Without an ambient
credential (no cookie) another site's page cannot open this socket for the person."""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect

from topcoat_hub.auth import (
    SESSION_COOKIE,
    CurrentUser,
    api_user,
    client_address,
    origin_ok,
    sign_in_check,
    user_of_session,
    user_of_token,
)
from topcoat_hub.job_log import set_job_context
from topcoat_hub.services import services
from topcoat_hub.tools import Caller
from topcoat_hub.voice import (
    LANGUAGE,
    MAX_PCM_BYTES,
    MAX_RATE,
    MAX_SPEAK_CHARS,
    MIN_RATE,
    VOICE_NAME,
    VoiceError,
    VoiceService,
    pieces,
    wav,
)
from topcoat_hub.voice_cascade import CascadeDialogue
from topcoat_hub.voice_dialogue import DialogueError, LiveDialogue

log = logging.getLogger(__name__)

router = APIRouter()

CLOSE_UNAUTHORIZED = 4401
CLOSE_TOO_BIG = 1009
AUTH_TIMEOUT = 10.0  # for the whole sign-in frame; a client that sends nothing is closed
# the sign-in frame holds a type and one token (a few hundred characters at most); before sign-in
# nobody is known, so nothing larger is read, parsed or looked up
MAX_AUTH_FRAME = 4 * 1024
MAX_TEXT_FRAME = 64 * 1024
MAX_QUEUED = 64  # speak requests waiting (sentences of the answers being written)
# recordings being turned into text at once: push to talk has one, a quick second press may add
# one more; each holds up to 2.5 MB and a node call, so a client cannot start an unbounded number
MAX_TRANSCRIBING = 2
ID_MAX = 64
# how often an open socket checks that its sign-in still holds (the session was not ended, the key
# not revoked); once it does not, the socket is closed with CLOSE_UNAUTHORIZED, like the GUI's
# event stream (#358)
RECHECK_SECONDS = 30.0
# how long the closing waits for a send in progress (a client that stops reading blocks it)
CLOSE_WAIT_SECONDS = 5.0


@dataclass
class _Utterance:
    id: str
    rate: int
    language: str
    pcm: bytearray = field(default_factory=bytearray)
    too_long: bool = False


@dataclass
class _Speech:
    id: str
    text: str
    conversation_id: uuid.UUID | None
    voice: str | None = None  # the voice asked for; "" = the node's own; None = as chosen


class VoiceSession:
    """One client's socket: at most one recording at a time, speech spoken in the order asked."""

    def __init__(
        self,
        ws: WebSocket,
        service: VoiceService,
        caller: Caller,
        user: CurrentUser,
        signed_in: Callable[[], Awaitable[bool]] | None = None,
        recheck_seconds: float = RECHECK_SECONDS,
    ) -> None:
        self.ws, self.service, self.caller, self.user = ws, service, caller, user
        self.signed_in, self.recheck_seconds = signed_in, recheck_seconds
        self.ended = False  # the guard found the sign-in ended and closed the socket
        self.send_lock = asyncio.Lock()
        self.utterance: _Utterance | None = None
        self.transcribing: dict[str, asyncio.Task[None]] = {}
        self.queue: list[_Speech] = []
        self.wake = asyncio.Event()
        self.current: _Speech | None = None
        self.current_task: asyncio.Task[None] | None = None
        # the live dialogue of this socket (#251): at most one, its id the client's
        self.live_id: str | None = None
        self.dialogue: LiveDialogue | CascadeDialogue | None = None
        self.live_task: asyncio.Task[None] | None = None

    async def send(self, message: dict[str, Any], audio: bytes | None = None) -> None:
        """A message, and the audio it announces right behind it (nothing gets between them)."""
        async with self.send_lock:
            await self.ws.send_text(json.dumps(message))
            if audio is not None:
                await self.ws.send_bytes(audio)

    async def error(self, rid: str | None, code: str, message: str) -> None:
        await self.send({"type": "error", "id": rid, "code": code, "message": message})

    # --- the loop -----------------------------------------------------------------------------

    async def run(self) -> None:
        """Serve the socket until the client leaves, or until its sign-in has ended: then the guard
        closes it with CLOSE_UNAUTHORIZED and stops the serving (a signed-out person's socket must
        not go on talking to the agent)."""
        serving = asyncio.current_task()
        guard = None
        if self.signed_in is not None and serving is not None:
            guard = asyncio.create_task(self._guard(self.signed_in, serving))
        try:
            await self._serve()
        except asyncio.CancelledError:
            if not self.ended or serving is None:
                raise  # the client or the hub ended it
            if serving.uncancel() > 0:
                raise  # the hub ended it too
        finally:
            if guard is not None:
                guard.cancel()

    async def _guard(
        self, signed_in: Callable[[], Awaitable[bool]], serving: asyncio.Task[Any]
    ) -> None:
        """Ends the socket once the sign-in no longer holds, or cannot be checked (fails closed)."""
        while True:
            await asyncio.sleep(self.recheck_seconds)
            try:
                if await signed_in():
                    continue
            except Exception:
                log.warning("voice socket: the sign-in could not be checked", exc_info=True)
            break
        self.ended = True
        log.info("voice socket of user %s closed: its sign-in has ended", self.user.id)
        # never between a message and the audio it announces; but a client that stops reading
        # holds a send (and the lock) forever: then the serving ends without waiting for it
        with contextlib.suppress(Exception):
            async with asyncio.timeout(CLOSE_WAIT_SECONDS), self.send_lock:
                await self.ws.close(CLOSE_UNAUTHORIZED, "the sign-in has ended")
        serving.cancel()

    async def _serve(self) -> None:
        speaker = asyncio.create_task(self._speaker())
        try:
            while True:
                frame = await self.ws.receive()
                if frame["type"] == "websocket.disconnect":
                    return
                if frame.get("bytes") is not None:
                    if self.utterance is None and self.dialogue is not None:
                        await self.dialogue.audio(frame["bytes"])  # live: to the model at once
                    else:
                        self._audio(frame["bytes"])
                elif frame.get("text") is not None:
                    await self._message(frame["text"])
        finally:
            speaker.cancel()
            for task in [*self.transcribing.values(), self.current_task]:
                if task is not None:
                    task.cancel()
            await self._stop_live(at_once=True)

    def _audio(self, chunk: bytes) -> None:
        u = self.utterance
        if u is None or u.too_long:
            return  # a chunk after "end" or "cancel" is late, not an error
        if len(u.pcm) + len(chunk) > MAX_PCM_BYTES:
            u.too_long = True
            u.pcm.clear()
            return
        u.pcm.extend(chunk)

    async def _message(self, raw: str) -> None:
        if len(raw) > MAX_TEXT_FRAME:
            return await self.error(None, "invalid_input", "the message is too large")
        try:
            msg = json.loads(raw)
        except ValueError:
            return await self.error(None, "invalid_input", "a message is a JSON object")
        if not isinstance(msg, dict):
            return await self.error(None, "invalid_input", "a message is a JSON object")
        rid = msg.get("id")
        if rid is not None and (not isinstance(rid, str) or not 0 < len(rid) <= ID_MAX):
            return await self.error(None, "invalid_input", "an id is a short string")
        kind = msg.get("type")
        if kind == "listen":
            await self._listen(rid, msg)
        elif kind == "end":
            await self._end(rid)
        elif kind == "speak":
            await self._speak(rid, msg)
        elif kind == "cancel":
            await self._cancel(rid)
        elif kind == "live":
            await self._live(rid, msg)
        elif kind == "live_end":
            await self._live_end(rid)
        elif kind == "warm":
            await self._warm(msg)
        elif kind == "ping":
            await self.send({"type": "pong"})
        else:
            await self.error(rid, "invalid_input", f"unknown message type {kind!r}")

    # --- listening ----------------------------------------------------------------------------

    async def _listen(self, rid: str | None, msg: dict[str, Any]) -> None:
        rate, language = msg.get("rate", 16000), msg.get("language", "auto")
        if rid is None:
            return await self.error(None, "invalid_input", "listen needs an id")
        if not isinstance(rate, int) or not MIN_RATE <= rate <= MAX_RATE:
            return await self.error(rid, "invalid_input", "the sample rate is out of range")
        if not isinstance(language, str) or not LANGUAGE.match(language):
            return await self.error(rid, "invalid_input", "the language is auto or a code")
        # a new recording replaces one that was never ended (the key was let go elsewhere)
        # an incognito recording is read like any other: its audit row never holds what was said
        self.utterance = _Utterance(rid, rate, language)

    async def _end(self, rid: str | None) -> None:
        u = self.utterance
        if u is None or u.id != rid:
            return await self.error(rid, "not_listening", "there is no recording with this id")
        self.utterance = None
        if u.too_long:
            return await self.error(rid, "too_long", "the recording is too long")
        if len(self.transcribing) >= MAX_TRANSCRIBING:
            u.pcm.clear()
            return await self.error(rid, "busy", "earlier recordings are still being read")
        task = asyncio.create_task(self._answered(u.id, partial(self._transcribe, u)))
        self.transcribing[u.id] = task

        def forget(_task: asyncio.Task[None], key: str = u.id) -> None:
            self.transcribing.pop(key, None)

        task.add_done_callback(forget)

    async def _answered(self, rid: str, work: Callable[[], Awaitable[None]]) -> None:
        """One item of a client's, done or refused in words: an unexpected error (the database, a
        node's odd answer) ends this item only, and the client hears of it."""
        try:
            await work()
        except WebSocketDisconnect:
            pass  # nobody is left to hear it
        except VoiceError as exc:
            with contextlib.suppress(Exception):
                await self.error(rid, exc.code, exc.message)
        except Exception:
            log.exception("voice socket: %s of user %s failed", rid, self.user.id)
            with contextlib.suppress(Exception):
                await self.error(rid, "error", "this did not work, please try again")

    async def _transcribe(self, u: _Utterance) -> None:
        try:
            out = await self.service.transcribe(self.caller, bytes(u.pcm), u.rate, u.language)
        finally:
            u.pcm.clear()  # the recording is gone once it is read
        await self.send({"type": "transcript", "id": u.id, **out})

    # --- speaking -----------------------------------------------------------------------------

    async def _speak(self, rid: str | None, msg: dict[str, Any]) -> None:
        text, conv = msg.get("text"), msg.get("conversation_id")
        if rid is None:
            return await self.error(None, "invalid_input", "speak needs an id")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_SPEAK_CHARS:
            return await self.error(
                rid, "invalid_input", f"speak needs a text of 1 to {MAX_SPEAK_CHARS} characters"
            )
        conversation_id = None
        if conv is not None:
            try:
                conversation_id = uuid.UUID(str(conv))
            except ValueError:
                return await self.error(rid, "invalid_input", "conversation_id is not an id")
        voice = msg.get("voice")
        if voice is not None and not (
            isinstance(voice, str) and (not voice or VOICE_NAME.fullmatch(voice))
        ):
            return await self.error(rid, "invalid_input", "voice is not the name of a voice")
        if len(self.queue) >= MAX_QUEUED:
            return await self.error(rid, "busy", "too much is waiting to be spoken")
        self.queue.append(_Speech(rid, text, conversation_id, voice))
        self.wake.set()

    async def _cancel(self, rid: str | None) -> None:
        """Stop what ``rid`` names, or everything (barge-in: the person speaks again)."""
        cancelled: list[str] = []
        if self.live_id is not None and rid == self.live_id:
            await self._stop_live(at_once=True)
            return  # its live_ended says it
        if self.utterance is not None and rid in (None, self.utterance.id):
            cancelled.append(self.utterance.id)
            self.utterance = None
        for key, task in list(self.transcribing.items()):
            if rid in (None, key):
                task.cancel()
                cancelled.append(key)
        kept = []
        for s in self.queue:
            (cancelled.append(s.id) if rid in (None, s.id) else kept.append(s))
        self.queue = kept
        if self.current is not None and rid in (None, self.current.id) and self.current_task:
            self.current_task.cancel()
            cancelled.append(self.current.id)
        for key in dict.fromkeys(cancelled):
            await self.send({"type": "cancelled", "id": key})

    # --- the live dialogue (#251) ---------------------------------------------------------------

    async def _live(self, rid: str | None, msg: dict[str, Any]) -> None:
        rate, language = msg.get("rate", 16000), msg.get("language", "de")
        if rid is None:
            return await self.error(None, "invalid_input", "live needs an id")
        if self.live_id is not None:
            return await self.error(rid, "busy", "a live dialogue is already going on")
        if not isinstance(rate, int) or not MIN_RATE <= rate <= MAX_RATE:
            return await self.error(rid, "invalid_input", "the sample rate is out of range")
        if not isinstance(language, str) or not LANGUAGE.match(language):
            return await self.error(rid, "invalid_input", "the language is auto or a code")
        conversation_id = None
        if msg.get("conversation_id") is not None:
            try:
                conversation_id = uuid.UUID(str(msg["conversation_id"]))
            except ValueError:
                return await self.error(rid, "invalid_input", "conversation_id is not an id")
        self.live_id = rid
        self.live_task = asyncio.create_task(
            self._run_live(rid, rate, language, conversation_id, msg.get("incognito") is True)
        )

    async def _run_live(
        self,
        rid: str,
        rate: int,
        language: str,
        conversation_id: uuid.UUID | None,
        incognito: bool,
    ) -> None:
        async def frame(seq: int, pcm: bytes, text: str, model_rate: int) -> None:
            audio = wav(pcm, model_rate) if pcm else b""
            message = {"type": "live_audio", "id": rid, "seq": seq, "format": "wav"}
            await self.send({**message, "text": text, "bytes": len(audio)}, audio)

        async def said(who: str, text: str) -> None:
            await self.send({"type": "said", "id": rid, "who": who, "text": text})

        async def agent_audio(audio: bytes, text: str, seq: int) -> None:
            message = {"type": "agent_audio", "id": rid, "seq": seq, "format": "wav"}
            await self.send({**message, "text": text, "bytes": len(audio)}, audio)

        async def agent_answer(out: dict[str, Any]) -> None:
            await self.send({"type": "agent_answer", "id": rid, **out})

        async def diag(event: dict[str, Any]) -> None:
            await self.send({"type": "diag", "id": rid, **event})

        async def playback(action: str) -> None:
            await self.send({"type": "playback", "id": rid, "action": action})

        # the diagnostics of the dialogue (#438) go to an admin's client only
        admin = self.caller.admin or getattr(self.user, "role", None) == "admin"

        frames, error = 0, None
        try:
            self.dialogue = await self.service.start_live(
                self.caller,
                rate=rate,
                language=language,
                conversation_id=conversation_id,
                incognito=incognito,
                on_frame=frame,
                on_said=said,
                person=self.user.name,
                user=self.user,
                on_agent_audio=agent_audio,
                on_agent_answer=agent_answer,
                on_diag=diag if admin else None,
                on_playback=playback,
            )
            await self.send({"type": "live_ready", "id": rid, "rate": rate})
            await self.dialogue.begin()
            await self.dialogue.ended.wait()
            frames = self.dialogue.frames
            error = self.dialogue.error
        except DialogueError as exc:
            error = exc
        except VoiceError as exc:
            error = DialogueError(exc.code, exc.message)
        except WebSocketDisconnect:
            pass  # nobody is left to hear it
        except Exception:
            log.exception("voice socket: the live dialogue of user %s failed", self.user.id)
            error = DialogueError("error", "the live dialogue failed")
        finally:
            if self.dialogue is not None:
                await self.dialogue.abandon()
            self.dialogue, self.live_id = None, None
        ended: dict[str, Any] = {"type": "live_ended", "id": rid, "frames": frames}
        if error is not None:
            ended["error"] = {"code": error.code, "message": error.message}
        with contextlib.suppress(Exception):
            await self.send(ended)

    async def _warm(self, msg: dict[str, Any]) -> None:
        """The Voice page opened: load the dialogue model ahead of the conversation (D127 speed
        plan). No answer; a node without voice.dialogue, or a warm-up a moment ago, does nothing."""
        language = msg.get("language", "de")
        if not isinstance(language, str) or not LANGUAGE.match(language):
            return await self.error(None, "invalid_input", "the language is auto or a code")
        conversation_id = None
        if msg.get("conversation_id") is not None:
            try:
                conversation_id = uuid.UUID(str(msg["conversation_id"]))
            except ValueError:
                return await self.error(None, "invalid_input", "conversation_id is not an id")
        await self.service.warm(self.caller, conversation_id, language, person=self.user.name)

    async def _live_end(self, rid: str | None) -> None:
        if self.live_id is None or rid != self.live_id:
            return await self.error(rid, "not_live", "there is no live dialogue with this id")
        await self._stop_live(at_once=False)

    async def _stop_live(self, *, at_once: bool) -> None:
        """Hang up (the model still answers what it heard) or end at once (cancel, a lost
        client); a dialogue that is still starting is called off."""
        dialogue = self.dialogue
        if dialogue is not None:
            await (dialogue.cancel() if at_once else dialogue.hang_up())
        elif self.live_task is not None and not self.live_task.done():
            rid = self.live_id
            self.live_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.live_task
            self.live_id = None
            if rid is not None:  # the cancelled task never says it: the client would wait forever
                with contextlib.suppress(Exception):
                    await self.send({"type": "live_ended", "id": rid, "frames": 0})

    async def _speaker(self) -> None:
        while True:
            await self.wake.wait()
            while self.queue:
                speech = self.queue.pop(0)
                self.current = speech
                self.current_task = asyncio.create_task(
                    self._answered(speech.id, partial(self._say, speech))
                )
                try:
                    await self.current_task
                except asyncio.CancelledError:
                    me = asyncio.current_task()
                    if me is not None and me.cancelling():
                        raise  # the client left: what still waits is not spoken to nobody
                self.current, self.current_task = None, None
            self.wake.clear()

    async def _say(self, speech: _Speech) -> None:
        # read per answer, not once per socket: a persona or voice changed while the chat is open
        # speaks from the next answer on, without a reconnect (#619); one small query per answer
        voice = speech.voice
        if voice is None:
            voice = await self.service.voice_of(self.caller.user_id, speech.conversation_id)
        parts = pieces(speech.text)
        for seq, part in enumerate(parts):
            audio = await self.service.speak(self.caller, part, voice)
            await self.send(
                {
                    "type": "audio",
                    "id": speech.id,
                    "seq": seq,
                    "format": "wav",
                    "text": part,
                    "bytes": len(audio),
                },
                audio,
            )
        await self.send({"type": "spoken", "id": speech.id, "pieces": len(parts)})


@router.get("/api/voice")
async def status(
    request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, bool | str | None]:
    """Whether push to talk can work for this person now: the client shows its key only then.
    ``asleep`` names the sleeping node a live talk would wake: the client asks before it does."""
    service: VoiceService = services(request).voice
    can = await service.available(Caller.of(user))
    return {**can.view(), "asleep": can.asleep}


@router.get("/api/voice/names")
async def names(request: Request, _user: CurrentUser = Depends(api_user)) -> list[str]:
    """The names of the voices the nodes speak with, to pick one from: for everybody, and nothing
    else of a node (the list of nodes is an admin's)."""
    service: VoiceService = services(request).voice
    return await service.names()


async def _sign_in_token(ws: WebSocket) -> tuple[str | None, int]:
    """The token of the first frame, or ``None`` with the close code the socket gets: a frame
    that is not a short text frame, or none within :data:`AUTH_TIMEOUT`, signs nobody in."""
    try:
        frame = await asyncio.wait_for(ws.receive(), AUTH_TIMEOUT)
    except (TimeoutError, WebSocketDisconnect, RuntimeError):
        return None, CLOSE_UNAUTHORIZED
    text = frame.get("text") if frame.get("type") == "websocket.receive" else None
    if not isinstance(text, str):
        return None, CLOSE_UNAUTHORIZED
    # characters first (cheap on a huge frame), then the UTF-8 bytes the limit is stated in
    if len(text) > MAX_AUTH_FRAME or len(text.encode()) > MAX_AUTH_FRAME:
        return None, CLOSE_TOO_BIG
    try:
        msg = json.loads(text)
    except ValueError:
        return None, CLOSE_UNAUTHORIZED
    token = msg.get("token") if isinstance(msg, dict) and msg.get("type") == "auth" else None
    return (token if isinstance(token, str) and token else None), CLOSE_UNAUTHORIZED


@router.websocket("/api/voice/ws")
async def voice_ws(ws: WebSocket) -> None:
    await ws.accept()
    state = services(ws)
    user = None
    close_code = CLOSE_UNAUTHORIZED
    # a browser's sign-in session (D130): its cookie comes with the upgrade, from our own page only;
    # then the client sends no sign-in frame
    cookie = ws.cookies.get(SESSION_COOKIE)
    if cookie and state.settings.oidc_issuer and origin_ok(ws.headers, state.settings):
        async with state.sessionmaker() as db:
            user = await user_of_session(db, cookie, state.settings)
    # failed sign-ins count here as on every other endpoint (auth.py)
    limiter = getattr(state, "sign_ins", None)
    address = client_address(ws.client)
    throttled = limiter is not None and limiter.blocked(address)
    token: str | None = None
    if user is None:
        token, close_code = await _sign_in_token(ws)
        if token and not throttled:
            async with state.sessionmaker() as db:
                user = await user_of_token(
                    db,
                    token,
                    state.settings.dev_admin_token,
                    oidc=bool(state.settings.oidc_issuer),
                )
            if user is None and limiter is not None:
                limiter.record(address)
    if user is None:
        with contextlib.suppress(Exception):
            if close_code == CLOSE_TOO_BIG:
                await ws.close(CLOSE_TOO_BIG, "the sign-in frame is too large")
            elif throttled:
                await ws.close(CLOSE_UNAUTHORIZED, "too many failed sign-ins, try again later")
            else:
                await ws.close(CLOSE_UNAUTHORIZED, "missing or invalid token")
        return
    set_job_context(user_id=user.uuid)  # D156: the nodes the person may use
    caller = Caller.of(user)
    service: VoiceService = state.voice
    session = VoiceSession(
        ws,
        service,
        caller,
        user,
        signed_in=sign_in_check(state.sessionmaker, user, token),
        recheck_seconds=RECHECK_SECONDS,
    )
    await session.send({"type": "ready", **(await service.available(caller)).view()})
    with contextlib.suppress(WebSocketDisconnect):
        await session.run()
