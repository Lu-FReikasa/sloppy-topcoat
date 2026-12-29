"""Model gateway (E1-05, ARCHITECTURE D18): routes OpenAI-style requests to a node that has
the model and streams the answer back through the node session. The hub never connects to a
node; ``llama-server`` stays on the node's loopback interface.
"""

import asyncio
import base64
import codecs
import contextlib
import contextvars
import functools
import json
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import (
    legacy_policy,
    model_profiles,
    node_rename,
    policy_history,
    prompt_filter,
)
from topcoat_hub.config import Settings
from topcoat_hub.job_log import NO_RECORD_WORK, JobLog, job_context, utcnow
from topcoat_hub.job_queue import (
    PRIORITY_ANSWER,
    PRIORITY_CHAT,
    PRIORITY_IDLE,
    JobQueue,
    can_start,
    clamp_place,
)
from topcoat_hub.live import STREAM_LOST, ActionTimeout, NodeOffline, NodeReadOnly, NodeSessions
from topcoat_hub.model_facts import PROOF_KEY, proven_kinds
from topcoat_hub.models import (
    HubSetting,
    Node,
    NodeBenchmark,
    NodeEvent,
    NodeInventory,
    NodeShare,
    NodeSpeed,
    User,
)
from topcoat_hub.node_policy import (
    ALL_NODES,
    EMBED,
    FAMILY,
    POLICY_KEY,
    SAME_AS_ANSWER,
    NodePolicy,
)
from topcoat_hub.pool_queue import PoolQueue, QueueFull
from topcoat_hub.protocol import envelope
from topcoat_hub.views import node_summary, voice_holds_gpu

log = logging.getLogger(__name__)

# States in which a node must not get inference work: the GPU belongs to a game or to
# another program (E1-06), or the runner does not work.
BLOCKED_STATES = {"busy_gaming", "yielded", "paused"}

RANK_LOADED, RANK_LOADING, RANK_ON_DISK = 0, 1, 2
# hub_settings: "alt" (the old order, default) or "neu" (the profile picks the first node,
# choice.py)
CHOICE_KEY = "gateway_choice"
# a measurement counts only from this size (shorter ones are mostly overhead)
MIN_SPEED_TOKENS = 30
MIN_SPEED_SECONDS = 0.5
MIN_LOAD_SECONDS = 2.0
_SAMPLES = {"tg_tps": "tg_samples", "load_mb_s": "load_samples"}


# What llama-server says when the context window is used up: mid-answer ("Context size has been
# exceeded", the KV window is shared by the requests on the model) or before the answer (the
# request alone is longer than a slot, type exceed_context_size_error).
_CONTEXT_FULL_MARKERS = (
    "context size has been exceeded",
    "exceeds the available context size",
    "exceed_context_size_error",
)

CONTEXT_FULL_MESSAGE = (
    "The model's context is full: other requests on this model occupy it, or this conversation "
    "no longer fits into one slot. Try again in a moment; if it keeps happening, use a shorter "
    "conversation, raise the model's context (runner.model_context_lengths) or give it fewer "
    "parallel slots (runner.n_parallel) on its node."
)


_IN_BACKGROUND_WORK: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "topcoat_background_work", default=False
)
# set while work runs that the person asked for (a project run they started): it may wake a
# sleeping node although it runs as background work (Lu, 2026-12-16: "work I asked for may wake
# nodes"; the chat answers on node-amd and wakes node-nvidia for the task). Timers and the hub's own
# chores never set it, so they still never wake a node at night (2026-12-10). One chore does: the
# end of the person's turn may wake the node that files it (akten_sorter.py, D138, 2026-12-22).
_PERSON_ASKED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "topcoat_person_asked", default=False
)


@contextlib.contextmanager
def asked_by_person() -> Iterator[None]:
    """Mark the work started inside the block (and every task it spawns) as asked for by the
    person: its requests may wake a sleeping node (:meth:`Gateway.candidates`)."""
    token = _PERSON_ASKED.set(True)
    try:
        yield
    finally:
        _PERSON_ASKED.reset(token)


def may_wake() -> bool:
    """Whether the work running now may wake a sleeping node: anything but a timer's or the hub's
    own background work, unless the person asked for it (:func:`asked_by_person`)."""
    return not (_IN_BACKGROUND_WORK.get() and not _PERSON_ASKED.get())


# set while an embedding request is routed: it follows the ``embed`` row, not the row of the work
# that asked (#944: a chat's row without the embedding node left recall without vectors)
# (the hub's own embeddings only; a /v1 client's request keeps the ``api`` row)
_EMBEDDING: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "topcoat_embedding", default=False
)


@contextlib.contextmanager
def embedding_work() -> Iterator[None]:
    """Route the gateway requests inside the block as the hub's embeddings (the ``embed`` row)."""
    token = _EMBEDDING.set(True)
    try:
        yield
    finally:
        _EMBEDDING.reset(token)


# A node says that it goes to sleep, then its connection ends: the models are unloaded first, and a
# frozen machine is noticed by the missing pong (up to 40 s). A connection that ends later than this
# after the word ended for another reason.
ASLEEP_WITHIN = timedelta(minutes=3)
WAKE_FAILED_SECONDS = 600.0  # after a wake that timed out, work goes on without that node
# how long a model loaded for a request stays for that request before its first use (_kept_for)
PLACED_SECONDS = 30.0
CLAIM_SECONDS = 120.0  # how long a part's claim on a node counts before its first turn runs
_CONTEXT_KEYS = ("application", "conversation_id", "message_id", "task_id", "program_id")


def _context_facts() -> dict[str, Any]:
    """What the caller said about the request (person and place), as text, for the live view.
    Only what is set; the person is not part of it (the view decides what an admin may see)."""
    ctx = job_context()
    return {k: str(v) for k in _CONTEXT_KEYS if (v := getattr(ctx, k)) is not None}


def caller_chain(depth: int = 6) -> str:
    """The functions that asked for a gateway request, innermost first, for the log only: which
    part of the hub loaded or used a model (``check<-summarise<-tick``)."""
    names: list[str] = []
    frame = sys._getframe(1)
    while frame is not None and len(names) < depth:
        if frame.f_globals.get("__name__") != __name__:
            names.append(frame.f_code.co_name)
        frame = frame.f_back
    return "<-".join(names)


_WORK_LABEL: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "topcoat_work_label", default=None
)

# The hub's own chores: the answer is a short text or one JSON object, and a model that thinks first
# spends its token limit on thoughts (the hand-over note came back empty, 300 tokens out of 300, for
# weeks, and was tried again every five minutes). The thinking switch is sent for these unless the
# caller set one itself; a model without the switch ignores it.
CHORE_LABELS = frozenset(
    {
        "memory",
        "review",
        "digest_summary",
        "digest_check",
        "core_review",
        "care",
        "handover",
        "quality",  # the verdict on an answer (400 tokens, one JSON object)
        "precheck",  # the second model's look at an agent's draft (400 tokens, one JSON object)
        "screen_look",  # a vision model's look at one window (desktop.capture, #323)
        "theme_workshop",  # a patch to a theme the person shapes live (api/theme_workshop.py)
        "order",  # the draft of a build order from the chat (clipper_orders.py, one JSON object)
    }
)


# work that keeps a node for longer than a short question of the hub (Gateway.only_side_work): an
# answer, a run, a block program, a benchmark, the writing of a report, a load, a wake
LONG_WORK = frozenset(
    {
        "agent",
        "bench",
        "block",
        "chat",
        "edit",
        "incognito",
        "load",
        "overview",
        "revise",
        "waking",
    }
)


def chore_payload(payload: dict[str, Any], label: str, path: str) -> dict[str, Any]:
    """``payload`` with thinking switched off when ``label`` names a chore of the hub."""
    if (
        label in CHORE_LABELS
        and path.endswith("/chat/completions")
        and "chat_template_kwargs" not in payload
        and "reasoning_effort" not in payload
    ):
        return {**payload, "chat_template_kwargs": {"enable_thinking": False}}
    return payload


@contextlib.contextmanager
def work(label: str) -> Iterator[None]:
    """Name what the gateway requests inside the block are for (``digest_summary``, ``care``,
    ...), so the nodes overview can say what a node is doing. Nothing else depends on it."""
    token = _WORK_LABEL.set(label)
    try:
        yield
    finally:
        _WORK_LABEL.reset(token)


@dataclass(frozen=True)
class ContextNeed:
    """What the work running in this task needs of a load (D135): ``min_context`` is the floor of
    one slot, ``fill`` asks the node to grow the context as far as the card holds it (heavy work:
    research, Development and large tasks, block programs), with one slot. Everyday work (a chat
    answer, voice, the hub's chores) sets nothing and gets loads of its floor."""

    min_context: int = 0
    fill: bool = False


_CONTEXT_NEED: contextvars.ContextVar[ContextNeed | None] = contextvars.ContextVar(
    "topcoat_context_need", default=None
)


def set_context_need(min_context: int, fill: bool) -> contextvars.Token[ContextNeed | None]:
    """Name what the gateway requests made from here on (in this task) need of a load: an agent
    run sets it once at its start (agent_loop), like the job context."""
    return _CONTEXT_NEED.set(ContextNeed(max(0, int(min_context)), bool(fill)))


def context_need() -> ContextNeed:
    return _CONTEXT_NEED.get() or ContextNeed()


# The places in a node's queue (lower goes first, see job_queue.py): a chat request, work that
# belongs to an answer that has just been given (summary, second look), and all other
# background work.

_PRIORITY: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "topcoat_queue_priority", default=None
)


def current_priority() -> int:
    """The queue place of a request made now: the one a block asked for, else a chat request
    (0) or, inside :func:`background_work`, the last place (2)."""
    chosen = _PRIORITY.get()
    if chosen is not None:
        return chosen
    return PRIORITY_IDLE if _IN_BACKGROUND_WORK.get() else PRIORITY_CHAT


@contextlib.contextmanager
def interactive_work(priority: int = PRIORITY_ANSWER) -> Iterator[None]:
    """Count the gateway requests inside the block as interactive (node policy ``no_chat``,
    normal model order) even when the surrounding task is background work. For a step that runs
    on the node that has just served a chat, so the node is evidently free and has the model.
    It queues behind chat requests (``priority``) but before other background work."""
    token = _IN_BACKGROUND_WORK.set(False)
    ptoken = _PRIORITY.set(priority)
    try:
        yield
    finally:
        _PRIORITY.reset(ptoken)
        _IN_BACKGROUND_WORK.reset(token)


def background_work(
    fn: Callable[..., Awaitable[Any]] | None = None, *, priority: int = PRIORITY_IDLE
) -> Any:
    """Mark a coroutine (and everything it awaits or spawns) as background work: its gateway
    requests prefer ``gateway_background_nodes`` (e.g. the laptop) over the gaming PC. Used bare
    it takes the last place in the node's queue (``PRIORITY_IDLE``, it waits until nothing more
    important is there); ``@background_work(priority=PRIORITY_ANSWER)`` is for work that belongs
    to an answer that was just given, such as the second look."""

    def decorate(inner: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(inner)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            token = _IN_BACKGROUND_WORK.set(True)
            ptoken = _PRIORITY.set(priority)
            try:
                return await inner(*args, **kwargs)
            finally:
                _PRIORITY.reset(ptoken)
                _IN_BACKGROUND_WORK.reset(token)

        return wrapper

    return decorate if fn is None else decorate(fn)


def _pin_nodes(pin: str) -> str:
    """The nodes of a pin in words: ``the node 'a'`` or ``the nodes 'a', 'b'``."""
    names = [n for n in pin.split(",") if n]
    if len(names) == 1:
        return f"the node {names[0]!r}"
    return "the nodes " + ", ".join(repr(n) for n in names)


def _pin_kept_free(pin: str, row: str) -> str:
    """The refusal of a pinned request whose nodes the row ``row`` keeps free: it names the pin."""
    return (
        f"pinned to {pin!r}: the row {row!r} of the table of applications keeps "
        f"{_pin_nodes(pin)} free of this work, and the row wins over a pin (node policy)"
    )


def pin_target(model: str, node: str | None) -> str:
    """``model@node`` for the node that wrote an answer, else the plain model name. A flow's answer
    carries the node ``"hub"``, which is no node a request can be pinned to."""
    return f"{model}@{node}" if node and node != "hub" and "@" not in model else model


def is_context_full(text: str) -> bool:
    """True if a model's error text means that its context window is full."""
    low = text.lower()
    return any(m in low for m in _CONTEXT_FULL_MARKERS)


def is_context_full_error(text: str) -> bool:
    """True if a task's error text is the context-full refusal: the hub's own message for it
    (:data:`CONTEXT_FULL_MESSAGE`, what a run that failed on it keeps) or the server's raw words."""
    return CONTEXT_FULL_MESSAGE in text or is_context_full(text)


CUT = "cut"  # GatewayError.reason: the answer broke off on the node's side (see call_streamed)


# how often a request that woke a node looks whether it has connected
WAKE_POLL_SECONDS = 1.0


class GatewayError(Exception):
    """An error answered to the client in OpenAI format."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        retry_after: int | None = None,
        reason: str = "",
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after
        # the node's own reason when no node could serve ("insufficient_memory"), else ""
        self.reason = reason


# refusals that mean "no room right now", which a wait can end (#263); a pinned request waits on
# them (Gateway.forward), the rest is answered at once
ROOM_CODES = frozenset(
    {"model_unavailable", "node_memory_full", "node_holds_other_model", "queue_full"}
)
# the labels of the hub's own runs (agent turns, block steps) whose pinned requests wait for room;
# the other users of call/call_streamed (a chat answer's revision, incognito, the theme workshop,
# reviews) run inside a person's request and hear 503 at once (#263)
WAIT_PINNED_LABELS = frozenset({"agent", "block"})

# the context a load gets when neither the request nor the node's config says (the runner's)
DEFAULT_NODE_CONTEXT = 8192
# a loaded model that has less context than a request needs is reloaded with more at most this
# often per node and model (a reload that could not give more must not be tried on every request)
UPSIZE_RETRY_SECONDS = 600.0


@dataclass
class Candidate:
    node_id: uuid.UUID
    name: str
    rank: int
    can_load: bool
    context_length: int | None = None
    # Estimated seconds to a typical reply (load time + generation), None without a measured
    # speed for this node and model.
    est_seconds: float | None = None
    size_mb: float | None = None
    # requests the node serves at once: the sum of n_parallel of its loaded models (absent
    # counts 1); None when the node has no loaded model to report from
    slots: int | None = None
    # the loaded model is a fill load (D135): heavy work needs no reload for more context
    fill: bool = False


def newest_benchmarks() -> Select[uuid.UUID, str, float]:
    """(node, model, tokens per second) of the newest benchmark with a speed, per node and model:
    what the gateway estimates with. Retention keeps exactly these rows (retention.py)."""
    return (
        select(NodeBenchmark.node_id, NodeBenchmark.model, NodeBenchmark.tg_tps)
        .where(NodeBenchmark.tg_tps > 0)
        .ext(distinct_on(NodeBenchmark.node_id, NodeBenchmark.model))
        .order_by(
            NodeBenchmark.node_id,
            NodeBenchmark.model,
            NodeBenchmark.ts.desc(),
            NodeBenchmark.id.desc(),
        )
    )


@dataclass(frozen=True)
class LoadDone:
    """A load of a model this hub saw the node answer ``ok`` (#589)."""

    mono: float  # monotonic end of the load
    wall: datetime  # the same moment on the clock the node's heartbeats are stored with
    # the context it has at least: the floor or the fixed context the load asked for (None: the
    # node's own config, unknown to the hub)
    context: int | None = None
    fill: bool = False  # asked as a fill load (D135)


def load_done(
    args: Mapping[str, Any], min_context: int = 0, answer: Mapping[str, Any] | None = None
) -> LoadDone:
    """What a ``models.load`` with ``args`` for a use that needs ``min_context`` left on the node
    once it answered ``ok``. The node's answer names the load it runs (``result.loaded``: the
    context it sized, whether it is a fill load); without one, the floor the load asked for. An
    older node asked without a floor got none because its own config gives at least that much
    (``Gateway._load_args``)."""
    result = (answer or {}).get("result")
    loaded = result.get("loaded") if isinstance(result, Mapping) else None
    have = loaded.get("context_length") if isinstance(loaded, Mapping) else None
    if isinstance(loaded, Mapping) and isinstance(have, int) and have > 0:
        return LoadDone(time.monotonic(), utcnow(), have, bool(loaded.get("fill")))
    floor = max(
        int(args.get("context_length") or 0), int(args.get("min_context_length") or 0), min_context
    )
    return LoadDone(time.monotonic(), utcnow(), floor or None, bool(args.get("fill")))


@dataclass
class Route:
    """Where a request for a model can go, best first, and which node the user would
    normally expect (the first in the configured order that has the model, whatever its
    state): answering elsewhere is a fallback the GUI shows."""

    candidates: list[Candidate]
    preferred: str | None
    preferred_state: str | None

    @property
    def context_length(self) -> int | None:
        return self.candidates[0].context_length if self.candidates else None


@dataclass
class Placement:
    """The node chosen for a chat request before its prompt is built (SCH-03 step 2): the model is
    loaded there and the context length is the one that node really has, so the prompt is sized
    for the node that runs the answer. No place in the queue is held: other model calls of the same
    answer (the memory search, a check) may need the node meanwhile, and a held place could block
    them. :meth:`Gateway.forward` tries this node first and waits for its place as always."""

    cand: Candidate
    route: Route
    model: str

    @property
    def context_length(self) -> int | None:
        return self.cand.context_length


@dataclass(frozen=True)
class StreamStatus:
    """The node says the answer stands still (``paused``: the person at that machine came first,
    E2-05 B) or goes on (``running``)."""

    state: str
    reasons: tuple[str, ...] = ()


@dataclass
class Upstream:
    """A started proxy stream: status and first data are known. ``close`` ends it early
    (cancels it on the node) and is safe to call more than once and from any context.

    ``body`` yields the bytes of the answer. A consumer that wants to show that the node
    paused takes ``status_body()`` instead (once, never both): it yields the same bytes plus
    :class:`StreamStatus` items. ``ended`` holds the error of the node's ``proxy_end`` (if any)
    once the body is exhausted."""

    status: int
    content_type: str
    body: AsyncIterator[bytes]
    node: str
    close: Callable[[], None]
    fallback_from: str | None = None
    fallback_state: str | None = None
    status_body: Callable[[], AsyncIterator[bytes | StreamStatus]] | None = None
    ended: dict[str, Any] = field(default_factory=dict)
    # set when the body ended because the node stayed silent for the idle limit (not because
    # the answer was complete): the part read so far is cut off
    stalled: list[bool] = field(default_factory=list)


def _stream_status(msg: dict[str, Any]) -> StreamStatus:
    body = msg["body"]
    return StreamStatus(body["state"], tuple(body.get("reasons") or ()))


TAIL_BYTES = 8192
_STAT_PATTERNS = {
    "tokens": re.compile(rb'"completion_tokens":\s*(\d+)'),
    "prompt_tokens": re.compile(rb'"prompt_tokens":\s*(\d+)'),
    "cached_tokens": re.compile(rb'"(?:cached_tokens|cache_n)":\s*(\d+)'),
    "prompt_ms": re.compile(rb'"prompt_ms":\s*([\d.]+)'),
    "predicted_ms": re.compile(rb'"predicted_ms":\s*([\d.]+)'),
}
_FINISH = re.compile(rb'"finish_reason":\s*"([a-z_]+)"')
_REASONING_TOKENS = re.compile(rb'"reasoning_tokens":\s*(\d+)')
# one streamed piece of a reasoning model's thinking; llama.cpp sends one token per piece
_REASONING_PIECE = b'"reasoning_content":"'


class StatsTail:
    """The last bytes of an answer as it passes through, and what the model said about itself there
    (llama.cpp ends an answer with ``usage`` and ``timings``). It reads nothing while the answer
    runs and costs one small copy per chunk; the numbers are looked up once, when the request is
    over. This is what fills the tokens and times of the record of a request."""

    __slots__ = ("buf", "carry", "events", "pieces")

    def __init__(self) -> None:
        self.buf = b""
        self.carry = b""  # the end of the last chunk, for a piece marker split across two
        self.pieces = 0  # streamed pieces of thinking (llama.cpp: one per token)
        # an event stream (``data:`` lines) or one JSON body; None until the first bytes. A whole
        # answer holds its thinking in ONE "reasoning_content", so a piece is no token there
        self.events: bool | None = None

    def feed(self, data: bytes) -> None:
        self.buf = (self.buf + data)[-TAIL_BYTES:]
        if self.events is None and data.strip():
            self.events = data.lstrip().startswith((b"data:", b":", b"event:"))
        if not self.events:
            return
        joined = self.carry + data  # the carry is too short to hold a whole marker itself
        self.pieces += joined.count(_REASONING_PIECE)
        self.carry = joined[-(len(_REASONING_PIECE) - 1) :]

    def stats(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, pattern in _STAT_PATTERNS.items():
            found = pattern.findall(self.buf)
            if found:
                out[key] = int(float(found[-1]))
        finish = _FINISH.findall(self.buf)
        if finish:
            out["finish_reason"] = finish[-1].decode("ascii")[:16]
        # the thinking of a reasoning model counts against the answer's max_tokens: what the
        # server reports, else the streamed pieces (live U2/U5: 4 of 7 requests ended at the
        # limit with no answer, all of it thinking)
        reported = _REASONING_TOKENS.findall(self.buf)
        if reported:
            out["reasoning_tokens"] = int(reported[-1])
        elif self.pieces:
            out["reasoning_tokens"] = self.pieces
        return out


class StreamAssembler:
    """Puts the ``data:`` events of a streamed chat completion back together into the JSON a
    non-streaming request returns (content, tool calls by index, finish reason, usage)."""

    def __init__(self) -> None:
        self._buffer = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.text: list[str] = []
        self.reasoning: list[str] = []  # what a reasoning model thought (reasoning_content)
        self.calls: dict[int, dict[str, Any]] = {}
        self.finish_reason = ""
        self.usage: dict[str, Any] = {}
        self.done = False
        self.error = ""

    def feed(self, data: bytes) -> None:
        self._buffer += self._decoder.decode(data).replace("\r\n", "\n")
        while "\n\n" in self._buffer:
            block, self._buffer = self._buffer.split("\n\n", 1)
            self._event(block)

    def _event(self, block: str) -> None:
        payload = "\n".join(
            line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")
        )
        if not payload:
            return
        if payload == "[DONE]":
            self.done = True
            return
        try:
            obj = json.loads(payload)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        if "error" in obj:
            err = obj["error"]
            self.error = str(err.get("message") if isinstance(err, dict) else err)[:300]
            return
        usage = obj.get("usage")
        if isinstance(usage, dict) and usage:
            self.usage = usage
        timings = obj.get("timings")
        if isinstance(timings, dict) and not self.usage:  # llama.cpp without usage
            self.usage = {
                "prompt_tokens": timings.get("prompt_n"),
                "completion_tokens": timings.get("predicted_n"),
            }
        choices = obj.get("choices")
        if not (isinstance(choices, list) and choices and isinstance(choices[0], dict)):
            return  # a progress event (prompt_progress) carries no choice: it only shows life
        choice = choices[0]
        delta = choice.get("delta")
        if isinstance(delta, dict):
            if isinstance(delta.get("content"), str):
                self.text.append(delta["content"])
            if isinstance(delta.get("reasoning_content"), str):
                self.reasoning.append(delta["reasoning_content"])
            raw = delta.get("tool_calls")
            for call in raw if isinstance(raw, list) else []:
                if isinstance(call, dict):
                    self._call(call)
        if isinstance(choice.get("finish_reason"), str) and choice["finish_reason"]:
            self.finish_reason = choice["finish_reason"]

    def _call(self, piece: dict[str, Any]) -> None:
        index = piece.get("index")
        index = index if isinstance(index, int) else len(self.calls)
        call = self.calls.setdefault(
            index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        )
        if isinstance(piece.get("id"), str) and piece["id"]:
            call["id"] = piece["id"]
        fn = piece.get("function")
        if isinstance(fn, dict):
            if isinstance(fn.get("name"), str):
                call["function"]["name"] += fn["name"]
            if isinstance(fn.get("arguments"), str):
                call["function"]["arguments"] += fn["arguments"]

    def result(self) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": "".join(self.text)}
        if self.reasoning:
            message["reasoning_content"] = "".join(self.reasoning)
        if self.calls:
            message["tool_calls"] = [self.calls[i] for i in sorted(self.calls)]
        return {
            "choices": [
                {"index": 0, "message": message, "finish_reason": self.finish_reason or "stop"}
            ],
            "usage": self.usage,
        }


_background: set[asyncio.Task[Any]] = set()


def spawn[T](coro: Awaitable[T]) -> "asyncio.Future[T]":
    """Run cleanup that must not be cut short by a cancelled request (a client that went
    away cancels the response task; awaiting in a ``finally`` there would be cancelled too), or
    work that outlives its request (an answer, E3-07). Returns the task."""
    task = asyncio.ensure_future(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


async def drain_background(grace: float = 3.0) -> int:
    """End the fire-and-forget tasks of **this** event loop before the hub goes down: they get
    ``grace`` seconds to finish, what is left is cancelled and awaited, so no task is dropped
    in the middle of a query with its database connection checked out (an abandoned
    connection stays "idle in transaction" and blocks everything that needs a lock on its
    tables). Returns how many had to be cancelled. A task of another loop (the set is
    module-wide) is not ours to await and is left alone."""
    loop = asyncio.get_running_loop()
    mine = [t for t in _background if t.get_loop() is loop and not t.done()]
    if not mine:
        return 0
    _, pending = await asyncio.wait(mine, timeout=grace)
    for task in pending:
        task.cancel()
    await asyncio.gather(*mine, return_exceptions=True)
    return len(pending)


@dataclass
class _NodeView:
    id: uuid.UUID
    name: str
    state: str
    connected: bool
    allowed: set[str]
    models: dict[str, bool] = field(default_factory=dict)  # name -> loaded
    loading: set[str] = field(default_factory=set)
    contexts: dict[str, int] = field(default_factory=dict)  # loaded model -> context length
    # loaded models the node sized as fill loads (heartbeat ``loaded[].fill``, D135)
    fills: set[str] = field(default_factory=set)
    sizes_mb: dict[str, float] = field(default_factory=dict)  # model -> size on disk
    speeds: dict[str, float] = field(default_factory=dict)  # model -> measured tokens per second
    load_speeds: dict[str, float] = field(default_factory=dict)  # model -> measured MB per second
    parallel: dict[str, int] = field(default_factory=dict)  # loaded model -> n_parallel (absent: 1)
    # model -> the slots the node's config asks for when it loads it (runner.model_n_parallel,
    # else runner.n_parallel); absent: the runner's default, one
    configured_parallel: dict[str, int] = field(default_factory=dict)
    # model -> what the header of its file states (the node reports it; absent: not read)
    gguf: dict[str, dict[str, Any]] = field(default_factory=dict)
    # memory a model may still take (MB): RAM free, and VRAM free too when the node reports it
    # (the smaller of the two); None when the node says nothing about its memory
    memory_free_mb: float | None = None
    ram_free_mb: float | None = None  # free RAM alone (the floor of a node is kept on this)
    # the node's live dialogue holds its graphics card (warm, loading or talking on a GPU,
    # inventory ``voice.dialogue``, D127): it loads no model there until the voice lets go
    voice_holds_gpu: bool = False
    # when the hub last stored the node's heartbeat or inventory (None: never)
    seen_at: datetime | None = None
    # D156: who may have this node answer for them
    owner_id: uuid.UUID | None = None
    users: frozenset[uuid.UUID] = frozenset()  # owner (or the admins) and the shares
    admins: frozenset[uuid.UUID] = frozenset()

    @property
    def house(self) -> bool:
        """The admins\' own machine: what works for no person in particular may run there."""
        return self.owner_id is None or self.owner_id in self.admins

    def slots(self) -> int | None:
        """Requests this node serves at once: the sum of ``n_parallel`` over its loaded models."""
        return sum(self.parallel.values()) or None


NodeView = _NodeView


def configured_slots(
    config: Mapping[str, Any] | None, models: list[dict[str, Any]]
) -> dict[str, int]:
    """The slots a node will start each of its models with: ``runner.model_n_parallel[model]``,
    else ``runner.n_parallel`` (the node's own rule, protocol/config.go ``ParallelFor``)."""
    runner = (config or {}).get("runner") or {}
    per_model = runner.get("model_n_parallel") or {}
    default = runner.get("n_parallel") or 0
    out: dict[str, int] = {}
    for m in models:
        name = m.get("name")
        n = per_model.get(name) or default
        if name and isinstance(n, int) and n > 1:
            out[name] = n
    return out


def memory_budgets(summary: dict[str, Any]) -> tuple[float | None, float | None]:
    """Free RAM and free VRAM of a node (MB), each ``None`` when the node does not report it.
    VRAM is summed over the GPUs."""
    ram: float | None = None
    total, used = summary.get("ram_total_mb"), summary.get("ram_used_mb")
    if isinstance(total, int | float) and isinstance(used, int | float):
        ram = float(total) - float(used)
    vram: float | None = None
    for gpu in summary.get("gpus") or []:
        total, used = gpu.get("vram_total_mb"), gpu.get("vram_used_mb")
        if isinstance(total, int | float) and isinstance(used, int | float):
            vram = (vram or 0.0) + float(total) - float(used)
    return ram, vram


def free_memory(summary: dict[str, Any]) -> float | None:
    """What a model may take on a node in total (MB): free RAM plus free VRAM. This is the summed
    rule, used while the node does not say how a model is split between GPU and RAM.
    ``None``: nothing reported."""
    parts = [part for part in memory_budgets(summary) if part is not None]
    return sum(parts) if parts else None


def plan_room(free_mb: float, need_mb: float, idle: list[tuple[str, float]]) -> list[str] | None:
    """The idle models to unload, in the order given (the least recently used first), so that
    ``need_mb`` fits into what is free; ``[]`` when it fits already, ``None`` when even all of
    the idle models would not make room (the load waits)."""
    if free_mb >= need_mb:
        return []
    victims: list[str] = []
    available = free_mb
    for name, size in idle:
        victims.append(name)
        available += size
        if available >= need_mb:
            return victims
    return None


def plan_load(
    ram_free_mb: float | None,
    total_free_mb: float,
    need_mb: float | None,
    buffer_percent: float,
    min_free_ram_mb: float,
    idle: list[tuple[str, float]],
) -> list[str] | None:
    """The idle models to unload before a model of ``need_mb`` loads, or ``None`` when it waits.
    Two rules: a node with less than ``min_free_ram_mb`` free RAM loads nothing (idle models go
    until the floor is reached), and the model with ``buffer_percent`` of its size must fit into
    the free memory (RAM plus VRAM). ``need_mb`` ``None``: the size is unknown, only the floor
    applies. Unloaded sizes count as freed in both rules, an approximation: a model in VRAM frees
    VRAM, not RAM."""
    sizes = dict(idle)
    victims: list[str] = []
    freed = 0.0
    if ram_free_mb is not None and ram_free_mb < min_free_ram_mb:
        floor_plan = plan_room(ram_free_mb, min_free_ram_mb, idle)
        if floor_plan is None:
            return None
        victims = list(floor_plan)
        freed = sum(sizes[m] for m in victims)
    if need_mb is not None:
        rest = [(m, s) for m, s in idle if m not in victims]
        memory_plan = plan_room(total_free_mb + freed, need_mb * (1 + buffer_percent / 100), rest)
        if memory_plan is None:
            return None
        victims.extend(memory_plan)
    return victims


def split_model(requested: str) -> tuple[str, str | None]:
    """``model@node`` pins a node, ``model@a,b`` lets the request go to either; the model name
    itself never contains ``@``."""
    model, sep, node = requested.rpartition("@")
    if not sep:
        return requested, None
    # a node that was renamed is still reached by its earlier name (node_rename.py)
    return model, ",".join(node_rename.current_name(n) for n in node.split(","))


class Gateway:
    # told when a machine takes up or ends work, for the open pages (work_signal.py); nobody
    # listens until the app sets it
    on_work: Callable[[], None] = staticmethod(lambda: None)

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        sessions: NodeSessions,
        settings: Settings,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.sessions = sessions
        self.settings = settings
        self._loads: dict[tuple[uuid.UUID, str], asyncio.Future[None]] = {}
        # node -> held while room is made there for a load, until that load is in ``_loads``: two
        # requests never decide on the same free place
        self._room_locks: dict[uuid.UUID, asyncio.Lock] = {}
        # (node, model) -> the memory (MB) its last load was expected to leave free. Counts while
        # that load runs and until the node's heartbeat shows it (``_make_room``)
        self._room_left: dict[tuple[uuid.UUID, str], float] = {}
        # (node, model) -> when a request got it loaded, and whose request (conversation, run):
        # until its first use it does not make room for another one's model (``_kept_for``)
        self._placed: dict[tuple[str, str], tuple[float, tuple[Any, Any]]] = {}
        # (node, model) -> monotonic end of the last load this hub saw succeed. The node's
        # heartbeat that shows the model loaded comes a moment after the action's answer: a
        # request that waited for its place meanwhile must not load it a second time.
        self._load_done: dict[tuple[uuid.UUID, str], LoadDone] = {}
        self._last_used: dict[
            tuple[str, str], float
        ] = {}  # (node, model) -> monotonic end of the last request
        # a running agent run's lease on the place it works on (A2-06, R2 step 1): task id ->
        # (node, model, monotonic time of its last request). ``_make_room`` does not unload a
        # leased model between two turns of the run (a tool call, a workshop test); the run's
        # next request prefers that node (A2-04). Released when the run ends (release_lease),
        # and it lapses after gateway_lease_seconds without a request (a run that was lost).
        self._leases: dict[uuid.UUID, tuple[str, str, float]] = {}
        # the work models block runs hold between their steps (hold/release_hold, 2026-12-16):
        # owner -> {(node, model): last use}; they lapse like leases (gateway_lease_seconds)
        self._holds: dict[uuid.UUID, dict[tuple[str, str], float]] = {}
        # a part of a research team that was given a node but has not started its first turn yet
        # (#354 step 5): counted for that node, so parts started at the same moment spread out
        self._claims: dict[uuid.UUID, tuple[str, float]] = {}
        # (node name, model) -> pinned requests of the hub's own runs that wait for room for that
        # model there right now (#263); no other resident is reloaded into that room (D129)
        self._pinned_waits: dict[tuple[str, str], int] = {}
        # the hub's word on residents of nodes in hub mode (resident_keeper.py, D129); None = no
        # keeper (tests, tools): a lease that ends then loads nothing
        self.residents: Any = None
        # nodes that refused ``min_context_length`` (older than consolidation step 2): they get
        # the explicit ``context_length`` the hub always sent
        self._legacy_nodes: set[uuid.UUID] = set()
        # nodes that refused ``fill`` (older than D135): they get the floor alone
        self._no_fill_nodes: set[uuid.UUID] = set()
        self._resolver: Any = None
        self._upsize_locks: dict[tuple[uuid.UUID, str], asyncio.Lock] = {}
        # (node, model) -> (floor, monotonic time, fill) of the last reload for more context
        self._upsize_tried: dict[tuple[uuid.UUID, str], tuple[int, float, bool]] = {}
        # (node, model) -> (floor, monotonic time) of the last reload that failed: until
        # UPSIZE_RETRY_SECONDS later as much or more is not tried again, less still may fit
        self._upsize_failed: dict[tuple[uuid.UUID, str], tuple[int, float]] = {}
        # (node, model) -> monotonic time a fill reload last gave up on a busy node: until
        # UPSIZE_RETRY_SECONDS later the next heavy request reloads only if the node is idle at
        # once, so the turns of a run on a busy node do not each wait the whole bound (D135)
        self._fill_gave_up: dict[tuple[uuid.UUID, str], float] = {}
        self._slots: dict[uuid.UUID, JobQueue] = {}
        # is a live voice dialogue running anywhere right now (main wires VoiceService.talking)
        self.voice_talking: Callable[[], bool] = lambda: False
        # the record of requests (SCH-03 step 3); None = not kept (tests, tools)
        self.job_log: JobLog | None = None
        self._busy: dict[int, dict[str, Any]] = {}  # what the nodes do for the hub right now
        self._busy_seq = 0
        # what an admin set in the GUI (hub_settings) replaces the environment values
        self._policy = NodePolicy()
        self._apply_policy()
        # what the probes proved (model_probes.py): {model: {probe: {"ok", "node", "at"}}}
        self.proofs: dict[str, dict[str, Any]] = {}
        # the best setting per model and kind of work (model_profiles.py), taken by the admin
        self.profiles: dict[str, dict[str, str]] = {}
        # "alt" (the old order, default) or "neu" (the profile of the work picks the first node,
        # choice.py); an admin switches it, see api/scheduling.py
        self.choice_mode: str = "alt"
        # wakes a sleeping node (Wake-on-LAN; wake.demand_waker): (node id, model) -> packets
        # sent. None = the hub never wakes a node on demand (tests, tools)
        self.waker: Callable[[uuid.UUID, str], Awaitable[int]] | None = None
        self._waking: dict[uuid.UUID, float] = {}  # node -> monotonic end of its wake wait
        # node name -> monotonic time its last wake timed out: work does not wait for it again at
        # once (D149: a run would otherwise wait the whole timeout in every step)
        self._wake_failed: dict[str, float] = {}
        # newest current score of the "answer" suite per model, from the bench (refreshed with
        # the proofs, so a new rating is used after the next load_proofs)
        self.answer_quality: dict[str, float] = {}
        # one queue for the nodes that can serve a request: the node is chosen late (pool_queue.py)
        self.free_listeners: list[Callable[[], object]] = []  # what they return is ignored
        self._pool = PoolQueue(
            lambda offer: self._slot(offer.node_id),
            max_waiting=settings.gateway_queue_max_waiting,
            max_per_source=settings.gateway_queue_max_waiting_per_source,
            aging_seconds=settings.gateway_queue_aging_seconds,
        )

    @property
    def resolver(self) -> Any:
        """Which node and model a piece of work uses (model_resolver.py)."""
        if self._resolver is None:
            from topcoat_hub.model_resolver import ModelResolver

            self._resolver = ModelResolver(self)
        return self._resolver

    async def _usable(self) -> list[_NodeView]:
        """The nodes that may answer for the person the work is for (D156): their own and those
        shared with them; work for no person in particular stays on the admins' machines."""
        person = job_context().user_id
        nodes = await self._nodes()
        if person is None:
            return [n for n in nodes if n.house]
        return [n for n in nodes if person in n.users]

    async def node_views(self, all_models: bool = False) -> list[NodeView]:
        """What the hub knows about every node: state, models, sizes, measured speeds. Only the
        models of the node's pool (``NodePolicy.pools``) are in it, unless ``all_models``."""
        if all_models:  # the hub's and the admin's view of every machine
            return await self._nodes(all_models=True)
        return await self._usable()

    def _apply_policy(self) -> None:
        # the order of the nodes for requests that name no application: the row ``api``
        self._order = {name: i for i, name in enumerate(self._policy.row_nodes("api"))}
        # the nodes background work tries first: those of the row ``background``
        self._background_nodes = set(self._policy.row_nodes("background"))
        # background chat work asks for the one model of its row (the first that is named), so that
        # the node it prefers keeps one model loaded and never loads a second one next to it. A
        # family names no file: the request keeps the one the row's choice found
        background = self._policy.applications.get("background")
        first = next(
            (m for m in (background.models if background else ()) if m != SAME_AS_ANSWER), ""
        )
        self._background_model = "" if first.startswith(FAMILY) else first

    @property
    def policy(self) -> NodePolicy:
        return self._policy

    def set_policy(self, policy: NodePolicy) -> None:
        """Use the admin's scheduling choices from now on (the next request sees them)."""
        self._policy = policy
        self._apply_policy()

    async def load_policy(self, env: Mapping[str, str] | None = None) -> None:
        """Read the stored scheduling choices (at startup); a missing or broken value is unset.

        The older lists (a default model per node, the model roles, lists per application, the
        order of nodes, nodes kept free, the node list per task) and the old environment variables
        (``legacy_policy.LEGACY_ENV``) become rows of the table here, once: the result is written
        back, so the next start reads the table only."""
        async with self.sessionmaker() as db:
            row = await db.get(HubSetting, POLICY_KEY)
            stored = row.value if row else None
            names = list((await db.scalars(select(Node.name))).all())
            policy, changed, used = legacy_policy.convert(
                stored, os.environ if env is None else env, names
            )
            if changed:
                log.warning(
                    "node policy: the older lists%s became the table of applications; "
                    "the stored policy is rewritten%s",
                    " and the environment" if used else "",
                    f" (variables read once, remove them from the environment: {', '.join(used)})"
                    if used
                    else "",
                )
                value = policy.to_json() or None
                if row is None:
                    db.add(HubSetting(key=POLICY_KEY, value=value))
                else:
                    row.value = value
                policy_history.record(
                    db,
                    stored,
                    value,
                    actor=None,
                    kind="convert",
                    reason="hub start: the older lists became the table of applications",
                )
                await db.commit()
        self.set_policy(policy)
        await self.load_proofs()

    async def load_proofs(self) -> None:
        """The probe results and the profiles stored in hub_settings; broken = none."""
        async with self.sessionmaker() as db:
            row = await db.get(HubSetting, PROOF_KEY)
            stored = row.value if row else None
        self.proofs = stored if isinstance(stored, dict) else {}
        async with self.sessionmaker() as db:
            row = await db.get(HubSetting, model_profiles.PROFILE_KEY)
        try:
            self.profiles = model_profiles.check(row.value if row else None)
        except model_profiles.ProfileError:
            self.profiles = {}
        async with self.sessionmaker() as db:
            mode = await db.get(HubSetting, CHOICE_KEY)
        self.choice_mode = mode.value if mode and mode.value in ("alt", "neu") else "alt"
        from topcoat_hub.bench.service import latest_ratings

        quality: dict[str, float] = {}
        for r in await latest_ratings(self.sessionmaker):
            if r["suite"] == "answer" and r["current"] and not r["variant"]:
                quality[r["model"]] = max(quality.get(r["model"], 0.0), float(r["score"]))
        self.answer_quality = quality

    @property
    def proven_kinds(self) -> dict[str, tuple[str, ...]]:
        return proven_kinds(self.proofs)

    @property
    def order(self) -> list[str]:
        """The node order in use (the admin's, else the environment's)."""
        return sorted(self._order, key=lambda n: self._order[n])

    @property
    def background_nodes(self) -> list[str]:
        """Nodes that background work prefers (the admin's choice, else the environment's)."""
        return sorted(self._background_nodes)

    def pin_refusal(self, pin: str | None, application: str) -> str | None:
        """Why a run pinned to ``pin`` for ``application`` would be refused by the row of that
        application, or ``None`` when the row leaves one of the pinned nodes (or there is no pin).
        The same rule as the gateway applies to the run itself (``_allowed_by_policy``), asked
        before a run is started for another program (a secretary hand-over), so the person hears
        the reason at once instead of a run that fails later."""
        if not pin:
            return None
        row = self._policy.applications.get(application)
        named = self._policy.row_nodes(application)
        if not named or row is None or ALL_NODES in row.nodes:
            return None
        if any(n in named for n in pin.split(",")):
            return None
        return _pin_kept_free(pin, application)

    def background_allowed(self) -> set[str] | None:
        """The nodes background work may use by the node policy, or ``None`` for all of them.
        The same rule as the gateway applies to a background request (``_allowed_by_policy``):
        a checker that is chosen outside this set would be refused, so the choice uses it too."""
        key = "background"
        row = self._policy.applications.get(key)
        named = self._policy.row_nodes(key)
        if named and row is not None and ALL_NODES not in row.nodes:
            return set(named)
        return None

    # --- what the nodes are doing ---------------------------------------------------------

    def _track(self, node: str, model: str, kind: str | None = None) -> int:
        """Note that ``node`` works for the hub (a request, or a model load as ``load``)."""
        self._busy_seq += 1
        named = _WORK_LABEL.get()
        label = kind or named or ("background" if _IN_BACKGROUND_WORK.get() else "chat")
        self._busy[self._busy_seq] = {
            "node": node,
            "model": model,
            "kind": label,
            "since": time.time(),
            # what a load or a wake is for
            **({"work": named} if kind and named else {}),
            **_context_facts(),
        }
        self.on_work()
        return self._busy_seq

    def _untrack(self, key: int) -> None:
        entry = self._busy.pop(key, None)
        self.on_work()
        if entry is not None and entry.get("kind") != "load":
            now = time.monotonic()
            self._last_used[(entry["node"], entry["model"])] = now
            task = entry.get("task_id")
            # only the agent loop's own turns lease: an embedding, memory or other side request
            # made inside the run must not move the lease off its model, and work spawned from a
            # run's context (a block program a freed place kicked off) carries a task id that is
            # not its own and must not bring back a released lease
            if task and entry.get("kind") == "agent":
                with contextlib.suppress(ValueError):
                    self._leases[uuid.UUID(task)] = (entry["node"], entry["model"], now)

    # --- leases of running agent runs (A2-06) ------------------------------------------------

    def release_lease(self, task_id: uuid.UUID) -> None:
        """The run ended: its model may be unloaded again like any idle one, and the node's
        resident may come back if the node said it fits (D129)."""
        getattr(self, "_claims", {}).pop(task_id, None)  # a part that never started its turn
        lease = self._leases.pop(task_id, None)
        if lease is not None and getattr(self, "residents", None) is not None:
            spawn(self._after_lease(lease[0]))

    async def _after_lease(self, node: str) -> None:
        try:
            await self.residents.on_lease_end(node)
        except Exception:  # a failed reload must not reach the run that ended
            log.exception("resident reload after the lease on %s", node)

    def resident_blocked(self, node: str, model: str) -> str:
        """Why a resident ``model`` may not be loaded on ``node`` now (D129), or "": a live lease
        holds another model there, the hub is loading another model there, or a pinned run waits
        for room for another model there. A run that waits for ``model`` itself blocks nothing:
        the reload is what it waits for (live 2026-12-23: two orders and the reload of their
        model waited for each other until the node fell asleep)."""
        if any(n == node and m != model for _t, n, m in self._live_leases()):
            return "a running agent run holds the node"
        if any(
            b["node"] == node and b.get("kind") == "load" and b["model"] != model
            for b in self._busy.values()
        ):
            # the hub is placing another model there (a run's first load comes before its lease)
            return "another model is being loaded there"
        if any(n == node and m != model for n, m in self._pinned_waits):
            return "a pinned run waits for room"
        return ""

    async def load_resident(self, node_id: uuid.UUID, node: str, model: str) -> bool:
        """Load a resident the node said fits (D129): no room is made for it, the node sizes the
        context from its own config. One load per node and model, like :meth:`ensure_loaded`.
        Returns True when the node loaded it."""
        key = (node_id, model)
        if key in self._loads:
            return False  # somebody is loading it already
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._loads[key] = future
        self._room_left.pop(key, None)  # of an earlier load: no room was planned for this one
        tracked = self._track(node, model, "load")
        try:
            result = await self.sessions.dispatch(
                node_id,
                "models.load",
                {"model": model},
                self.settings.gateway_load_timeout_seconds,
            )
        except (NodeOffline, NodeReadOnly, ActionTimeout) as exc:
            log.info("resident %s on %s not loaded: %s", model, node, type(exc).__name__)
            self._end_load(key, future, tracked, "load_failed", type(exc).__name__)
            return False
        except BaseException:
            self._end_load(key, future, tracked, "load_failed", "the load was cut off")
            raise
        if not result.get("ok"):
            err = result.get("error") or {}
            log.info("resident %s on %s not loaded: %s", model, node, err)
            self._end_load(
                key, future, tracked, err.get("code", "load_failed"), err.get("message", "")
            )
            return False
        self._load_done[key] = load_done({"model": model}, answer=result)
        self._end_load(key, future, tracked)
        log.info("resident %s loaded on %s (the node said it fits)", model, node)
        return True

    def _end_load(
        self,
        key: tuple[uuid.UUID, str],
        future: asyncio.Future[None],
        tracked: int,
        code: str = "",
        message: str = "",
    ) -> None:
        """End a resident load: a request that waited for it in :meth:`ensure_loaded` hears the
        failure instead of going on as if the model were there."""
        self._untrack(tracked)
        self._loads.pop(key, None)
        if not code:
            future.set_result(None)
            return
        future.set_exception(GatewayError(503, code, message or "load failed"))
        future.exception()  # consumed: nobody may be waiting

    def _live_leases(self) -> list[tuple[uuid.UUID, str, str]]:
        """``(task, node, model)`` of the leases that have not lapsed."""
        ttl = float(getattr(self.settings, "gateway_lease_seconds", 0) or 0)
        now = time.monotonic()
        for task, (_n, _m, at) in list(self._leases.items()):
            if now - at > ttl:
                self._leases.pop(task, None)
        return [(t, n, m) for t, (n, m, _at) in self._leases.items()]

    def only_side_work(self, node: str) -> bool:
        """``node`` works, but only on the hub's own short questions (where a turn belongs, a title,
        a summary): no answer, no run, no model load. It is free again in seconds. The current
        run's own lease does not count: between two of its turns the node works for nobody else."""
        kinds = {b.get("kind") for b in self._busy.values() if b["node"] == node}
        if not kinds or kinds & LONG_WORK:
            return False
        own = job_context().task_id
        return not any(n == node and t != own for t, n, _m in self._live_leases())

    def agent_runs(self, node: str) -> int:
        """How many agent runs work on ``node`` now: those holding a lease there (between their
        turns too), those whose turn runs there (a first turn has no lease yet), and those that
        were just given the node (:meth:`claim_run`) and have not started.

        The current run (job context) is not counted: a part that asks again for its next turn
        must not see its own place as taken."""
        now = time.monotonic()
        for task, (_n, at) in list(self._claims.items()):
            if now - at > CLAIM_SECONDS:
                self._claims.pop(task, None)
        tasks = {str(t) for t, n, _m in self._live_leases() if n == node}
        tasks |= {
            str(b["task_id"])
            for b in self._busy.values()
            if b.get("node") == node and b.get("kind") == "agent" and b.get("task_id")
        }
        tasks |= {str(t) for t, (n, _at) in self._claims.items() if n == node}
        own = job_context().task_id
        tasks.discard(str(own) if own is not None else "")
        return len(tasks)

    def run_node(self) -> str | None:
        """The node the current agent run (job context) was given or works on: its claim, else
        its lease. A part asks the resolver again before every turn and stays there (#354)."""
        task = job_context().task_id
        if task is None:
            return None
        claim = self._claims.get(task)
        if claim is not None and time.monotonic() - claim[1] <= CLAIM_SECONDS:
            return claim[0]
        live = {t: n for t, n, _m in self._live_leases()}
        return live.get(task)

    def claim_run(self, node: str) -> None:
        """The current agent run (job context) was given ``node`` for its first turn: count it there
        until its turn runs (a lease follows) or :data:`CLAIM_SECONDS` pass."""
        task = job_context().task_id
        if task is not None:
            self._claims[task] = (node, time.monotonic())

    def free_places(self, cand: Candidate) -> int:
        """How many more requests the node of ``cand`` could start right now (its reported slots
        minus those running); a node without a queue yet counts its one place."""
        queue = self._slots.get(cand.node_id)
        if queue is None:
            return 1
        return max(0, int(queue.capacity) - sum(queue.running()))

    def hold(self, owner: uuid.UUID, node: str, model: str) -> None:
        """A block run used ``model`` on ``node`` for a step that needs a large model and will
        ask again: the model is not unloaded to make room for another between its steps (live
        2026-12-16: a 9B reader of the same run evicted Qwen4 on node-nvidia, and the plan step
        then waited half an hour for room). Ends with :meth:`release_hold` or after
        ``gateway_lease_seconds`` without a new step."""
        holds = self.__dict__.setdefault("_holds", {})  # a gateway built without __init__ (tests)
        holds.setdefault(owner, {})[(node, model)] = time.monotonic()

    def release_hold(self, owner: uuid.UUID) -> None:
        self.__dict__.get("_holds", {}).pop(owner, None)

    def held(self, node: str, model: str) -> bool:
        """``model`` on ``node`` is held by a running block run (:meth:`hold`)."""
        holds: dict[uuid.UUID, dict[tuple[str, str], float]] = self.__dict__.get("_holds", {})
        ttl = float(getattr(self.settings, "gateway_lease_seconds", 0) or 0)
        now = time.monotonic()
        for owner, places in list(holds.items()):
            for key, at in list(places.items()):
                if now - at > ttl:
                    places.pop(key, None)
            if not places:
                holds.pop(owner, None)
        return any((node, model) in places for places in holds.values())

    def leased(self, node: str, model: str) -> bool:
        """``model`` on ``node`` is held by a running agent run other than the current one (a
        run that itself needs another model there may let its own go)."""
        own = job_context().task_id
        return any(t != own and n == node and m == model for t, n, m in self._live_leases())

    def lease_node(self, model: str) -> str | None:
        """The node the current agent run (job context) last used for ``model``, if leased."""
        task = job_context().task_id
        if task is None:
            return None
        live = {t: (n, m) for t, n, m in self._live_leases()}
        node, leased_model = live.get(task, (None, None))
        return node if leased_model == model else None

    def waiting(self, node_id: uuid.UUID) -> dict[str, int]:
        """The requests that wait for a free place on this node, by place in its queue."""
        slot = self._slots.get(node_id)
        places = slot.waiting() if slot is not None else []
        return {
            "chat": places.count(PRIORITY_CHAT),
            "answer": places.count(PRIORITY_ANSWER),
            "idle": places.count(PRIORITY_IDLE),
        }

    def activity(self) -> list[dict[str, Any]]:
        """The requests and loads running now, oldest first: node, model, kind, seconds, and for a
        load or a wake the ``work`` it is for, when that has a name."""
        now = time.time()
        return [
            {
                "node": b["node"],
                "model": b["model"],
                "kind": b["kind"],
                "seconds": max(0, int(now - b["since"])),
                **{k: b[k] for k in ("work", *_CONTEXT_KEYS) if k in b},
            }
            for b in sorted(self._busy.values(), key=lambda b: b["since"])
        ]

    def waiting_jobs(self, node_id: uuid.UUID) -> list[dict[str, Any]]:
        """The requests that wait for a place on this node, with what they are and for how long."""
        slot = self._slots.get(node_id)
        return slot.waiting_jobs() if slot is not None else []

    # --- node view ------------------------------------------------------------------------

    async def _nodes(self, all_models: bool = False) -> list[_NodeView]:
        async with self.sessionmaker() as db:
            rows = await db.execute(
                select(Node, NodeInventory).outerjoin(
                    NodeInventory, NodeInventory.node_id == Node.id
                )
            )
            out = []
            admins = frozenset(
                (await db.scalars(select(User.id).where(User.role == "admin"))).all()
            )
            shares: dict[uuid.UUID, set[uuid.UUID]] = {}
            for share in (await db.scalars(select(NodeShare))).all():
                shares.setdefault(share.node_id, set()).add(share.user_id)
            speeds: dict[uuid.UUID, dict[str, float]] = {}
            # the newest measurement with a speed per node and model, not the whole history (#607)
            bench = await db.execute(newest_benchmarks())
            for bnode, bmodel, tg in bench.all():
                speeds.setdefault(bnode, {})[bmodel] = float(tg)
            load_speeds: dict[uuid.UUID, dict[str, float]] = {}
            for sp in (await db.scalars(select(NodeSpeed))).all():
                if sp.tg_tps and sp.tg_tps > 0:  # measured in real answers: before the benchmark
                    speeds.setdefault(sp.node_id, {})[sp.model] = float(sp.tg_tps)
                if sp.load_mb_s and sp.load_mb_s > 0:
                    load_speeds.setdefault(sp.node_id, {})[sp.model] = float(sp.load_mb_s)
            for node, inv in rows.all():
                connected = self.sessions.is_connected(node.id)
                summary = node_summary(node, inv, connected)
                session = self.sessions.get(node.id)
                out.append(
                    _NodeView(
                        id=node.id,
                        name=node.name,
                        state=summary["state"],
                        connected=connected and session is not None and not session.read_only,
                        allowed=set(node.config.get("allowed_actions", [])),
                        models={
                            m["name"]: bool(m.get("loaded"))
                            for m in summary["models"]
                            if all_models or self._policy.in_pool(node.name, m["name"])
                        },
                        loading={
                            m
                            for m in summary.get("loading", [])
                            if all_models or self._policy.in_pool(node.name, m)
                        },
                        sizes_mb={
                            m["name"]: m["size_bytes"] / 1048576
                            for m in summary["models"]
                            if isinstance(m.get("size_bytes"), int | float)
                        },
                        memory_free_mb=free_memory(summary),
                        ram_free_mb=memory_budgets(summary)[0],
                        speeds=speeds.get(node.id, {}),
                        load_speeds=load_speeds.get(node.id, {}),
                        contexts={
                            m["name"]: m["context_length"]
                            for m in summary["models"]
                            if m.get("loaded") and m.get("context_length")
                        },
                        fills={
                            m["name"]
                            for m in summary["models"]
                            if m.get("loaded") and m.get("fill") is True
                        },
                        # the header facts, plus the projector the node loads with the model
                        # (D125): model_facts reads "can see" from it
                        gguf={
                            m["name"]: {
                                **(m.get("gguf") if isinstance(m.get("gguf"), dict) else {}),
                                **({"projector": m["projector"]} if m.get("projector") else {}),
                            }
                            for m in summary["models"]
                            if isinstance(m.get("gguf"), dict) or m.get("projector")
                        },
                        parallel={
                            m["name"]: max(1, int(m.get("n_parallel") or 1))
                            for m in summary["models"]
                            if m.get("loaded")
                        },
                        configured_parallel=configured_slots(node.config, summary["models"]),
                        voice_holds_gpu=voice_holds_gpu(summary.get("voice")),
                        seen_at=inv.updated_at if inv is not None else None,
                        owner_id=node.owner_id,
                        users=frozenset(
                            ({node.owner_id} if node.owner_id else admins)
                            | shares.get(node.id, set())
                        ),
                        admins=admins,
                    )
                )
            return out

    def _place(self, base: int) -> int:
        """The queue place of a request after the priority of its row in the table of applications
        (SCH-04): ``high`` is one place better, ``low`` one worse, ``normal`` and no priority leave
        it. The row is the one of the application the work is for (the job context), else, for
        background work, the row ``background``; an embedding takes the priority of the ``embed``
        row when that row sets one (#944)."""
        rows = self._policy.applications
        row = rows.get(EMBED) if _EMBEDDING.get() else None
        if row is None or row.priority is None:
            row = rows.get(job_context().application or "")
        if (row is None or row.priority is None) and _IN_BACKGROUND_WORK.get():
            row = rows.get("background")
        if row is None or row.priority is None:
            return base
        return clamp_place(base + {"high": -1, "normal": 0, "low": 1}[row.priority])

    def _order_key(self, name: str) -> tuple[int, str]:
        return (self._order.get(name, len(self._order)), name)

    def _lane(self, name: str) -> int:
        """0 for a node background work tries first (only inside :func:`background_work`); for an
        embedding, the node's place in :meth:`NodePolicy.embed_order` (the rest after it)."""
        if _EMBEDDING.get():
            order = self._policy.embed_order()
            return order.index(name) if name in order else len(order)
        return 0 if not _IN_BACKGROUND_WORK.get() or name in self._background_nodes else 1

    async def list_models(self) -> list[dict[str, Any]]:
        """Models on connected nodes that allow gateway requests, OpenAI ``/v1/models`` style."""
        by_model: dict[str, list[dict[str, Any]]] = {}
        for n in await self._usable():
            if not n.connected or "models.proxy" not in n.allowed:
                continue
            for model, loaded in n.models.items():
                by_model.setdefault(model, []).append(
                    {"node": n.name, "loaded": loaded, "state": n.state}
                )
        return [
            {
                "id": model,
                "object": "model",
                "created": 0,
                "owned_by": "topcoat",
                "topcoat": {"nodes": sorted(nodes, key=lambda x: self._order_key(x["node"]))},
            }
            for model, nodes in sorted(by_model.items())
        ]

    def background_model(self, model: str, pin: str | None) -> str:
        """The model a background chat request is answered by: the configured background model
        (``gateway_background_model``) instead of the one asked for; a pinned request
        (``model@node``) is left alone."""
        wanted = self._background_model
        if wanted and pin is None and _IN_BACKGROUND_WORK.get():
            return wanted
        return model

    async def route(self, requested: str) -> Route:
        """Plan a request for ``requested`` (``model`` or ``model@node``); raises GatewayError
        if no node can serve it."""
        model, pin = split_model(requested)
        return await self.candidates(self.background_model(model, pin), pin)

    async def route_now(self, requested: str) -> Route:
        """Like :meth:`route`, but only the nodes that can answer now: an asleep node is not
        woken and nothing waits. For checks that ask "who could take it" (node_chain.pick, the
        activity view): a wake there held a DB connection for the whole wake timeout, and the
        polled activity view used up the pool with it (2026-11-27)."""
        model, pin = split_model(requested)
        return await self._candidates(self.background_model(model, pin), pin)

    async def preview(self, requested: str, background: bool) -> Route:
        """The route a request would take now, for the scheduling view; nothing is started."""
        token = _IN_BACKGROUND_WORK.set(background)
        try:
            return await self.route(requested)
        finally:
            _IN_BACKGROUND_WORK.reset(token)

    async def candidates(self, model: str, pin: str | None) -> Route:
        """Nodes that can answer for ``model``, best first. Raises GatewayError if none.

        When no connected node can serve and the model is the house model of a node that is
        offline (asleep), that node is woken and the request waits for it (plan step 1.7, E2):
        it shows as ``waking`` in the activity, and ends with ``wake_timeout`` when the node does
        not come within ``wake_timeout_seconds``.

        Background work (summaries, notes, memory care) never wakes a node: a machine that sleeps
        to save power must not be pulled out of it at night by a timer. Work the person asked for
        (:func:`asked_by_person`, a project run they started) may wake it. It runs on the nodes that
        are up, or waits (2026-12-10, standby of node-nvidia).
        """
        try:
            return await self._candidates(model, pin)
        except GatewayError as exc:
            if exc.code != "model_unavailable" or self.waker is None or not may_wake():
                raise
            asleep = await self._sleeping_house_nodes(model, pin)
            if not asleep:
                raise
            return await self._wake_and_wait(asleep, model, pin, exc)

    def wake_failed_lately(self, name: str) -> bool:
        """Whether a wake of ``name`` timed out within ``WAKE_FAILED_SECONDS``."""
        at = self._wake_failed.get(name)
        return at is not None and time.monotonic() - at < WAKE_FAILED_SECONDS

    async def fell_asleep_by_itself(self, name: str) -> bool:
        """Whether the offline node ``name`` went to sleep by its own idle rule
        (``power.sleep_after_idle_seconds``): the last thing it said before its connection ended
        was ``sleeping`` with the reason ``idle``. ``False`` when a person put it to sleep, and when
        the hub does not know why it is gone (shut down, no network, the hub was off)."""
        async with self.sessionmaker() as db:
            rows = await db.execute(
                select(NodeEvent.kind, NodeEvent.data, NodeEvent.ts, NodeEvent.received_at)
                .join(Node, Node.id == NodeEvent.node_id)
                # ``error``: the machine refused to sleep, the node says so. ``model_loaded``: it
                # is awake again after a sleep so short that the connection outlived it
                .where(
                    Node.name == name,
                    NodeEvent.kind.in_(
                        ("connected", "disconnected", "sleeping", "error", "model_loaded")
                    ),
                )
                .order_by(NodeEvent.id.desc())
                .limit(3)
            )
            last = rows.all()
        if [r.kind for r in last[:2]] != ["disconnected", "sleeping"]:
            return False
        gone, said = last[:2]
        # the idle rule may speak up while the machine already goes to sleep by hand
        words = [said, *(r for r in last[2:] if r.kind == "sleeping")]
        return (
            all(r.data.get("reason") == "idle" for r in words)
            and gone.received_at - said.received_at <= ASLEEP_WITHIN
            # a word the node kept while it had no connection tells of an earlier sleep
            and said.received_at - said.ts <= ASLEEP_WITHIN
        )

    async def _sleeping_house_nodes(self, model: str, pin: str | None) -> list[_NodeView]:
        """Offline nodes whose house model is ``model`` (and that the pin allows)."""
        wanted = set(pin.split(",")) if pin else None
        return [
            n
            for n in await self._usable()
            if not self.sessions.is_connected(n.id)
            and self._policy.house.get(n.name) == model
            and (wanted is None or n.name in wanted)
        ]

    async def offline_nodes(self, requested: str) -> list[str]:
        """The names of the nodes that have the model of ``requested`` when every one of them (that
        the pin and the node policy leave for the work running now) is offline, asleep or gone;
        empty when one of them is there, whatever keeps it from answering."""
        model, pin = split_model(requested)
        model = self.background_model(model, pin)
        wanted = set(pin.split(",")) if pin else None
        having = [
            n
            for n in await self._usable()
            if (model in n.models or model in n.loading) and (wanted is None or n.name in wanted)
        ]
        left = self._allowed_by_policy(model, having, pin)
        return [] if any(n.connected for n in left) else [n.name for n in left]

    async def _wake_and_wait(
        self, nodes: list[_NodeView], model: str, pin: str | None, first: GatewayError
    ) -> Route:
        timeout = self.settings.wake_timeout_seconds
        if timeout <= 0 or self.waker is None:
            raise first
        now = time.monotonic()
        woken: list[str] = []
        for n in nodes:
            if self._waking.get(n.id, 0.0) > now:
                woken.append(n.name)  # another request woke it already: wait with it
                continue
            try:
                sent = await self.waker(n.id, model)
            except OSError as exc:
                log.warning("waking %s failed: %s", n.name, exc)
                continue
            if sent:
                self._waking[n.id] = now + timeout
                woken.append(n.name)
                log.info("woke %s for %s (%d packets)", n.name, model, sent)
        if not woken:
            raise first
        keys = [self._track(name, model, "waking") for name in woken]
        deadline = max(self._waking.get(n.id, now) for n in nodes)
        try:
            while True:
                try:
                    return await self._candidates(model, pin)
                except GatewayError as exc:
                    if exc.code != "model_unavailable" or time.monotonic() >= deadline:
                        break
                await asyncio.sleep(WAKE_POLL_SECONDS)
        finally:
            for key in keys:
                self._busy.pop(key, None)
            self.on_work()
        names = ", ".join(woken)
        for name in woken:
            self._wake_failed[name] = time.monotonic()
        raise GatewayError(
            503,
            "wake_timeout",
            f"{names} did not wake within {int(timeout)} s to serve {model!r} "
            "(Wake-on-LAN sent; is the machine on standby with Wake-on-LAN enabled, and does the "
            "packet reach its LAN?)",
            retry_after=self.settings.gateway_retry_after_seconds,
        )

    async def _candidates(self, model: str, pin: str | None) -> Route:
        nodes = await self._usable()
        if pin is not None:
            # ``a,b``: the request may go to any of these nodes (a row of the table that names
            # several), the pool's queue then takes the first of them that is free
            wanted = pin.split(",")
            nodes = [n for n in nodes if n.name in wanted]
            if not nodes:
                raise GatewayError(404, "node_not_found", f"pinned to {pin!r}: unknown node")
        having = [n for n in nodes if model in n.models or model in n.loading]
        having = self._allowed_by_policy(model, having, pin)
        # the nodes of a several-node pin come in the order the row names them: that order, not the
        # alphabet, says which node the person would expect
        listed = pin.split(",") if pin else []

        def row_order(name: str) -> int:
            return listed.index(name) if name in listed else len(listed)

        first = min(
            having, key=lambda n: (row_order(n.name), *self._order_key(n.name)), default=None
        )
        out: list[Candidate] = []
        blocked = False
        skipped: list[str] = []  # why each node that has the model was not taken (for the refusal)
        for n in having:
            if not n.connected or "models.proxy" not in n.allowed:
                skipped.append(f"{n.name}: not connected or no proxy right")
                continue
            if n.state in BLOCKED_STATES:
                blocked = True
                skipped.append(f"{n.name}: {n.state}")
                continue
            if n.state != "available":
                skipped.append(f"{n.name}: {n.state}")
                continue
            fresh = self._fresh_load(n, model)
            if n.models.get(model) or fresh is not None:
                rank = RANK_LOADED  # a load this hub saw end counts before the heartbeat shows it
            elif model in n.loading:
                rank = RANK_LOADING
            else:
                rank = RANK_ON_DISK
            can_load = "models.load" in n.allowed
            if rank != RANK_LOADED and not can_load:
                skipped.append(f"{n.name}: not loaded and no load right")
                continue
            if rank != RANK_LOADED and n.voice_holds_gpu:
                # the node gave its card to the live voice: a load there would wait for it or
                # push the voice out (D127, speed and residency); another node takes the work
                skipped.append(f"{n.name}: the live voice holds its graphics card")
                continue
            out.append(
                Candidate(
                    n.id,
                    n.name,
                    rank,
                    can_load,
                    fresh.context if fresh is not None else n.contexts.get(model),
                    self._estimate(n, model, rank),
                    n.sizes_mb.get(model),
                    n.slots(),
                    fresh.fill if fresh is not None else model in n.fills,
                )
            )
        if len(out) > 1 and all(c.est_seconds is not None for c in out):
            # Measured speeds on every candidate: the shortest time to a reply wins, a slow
            # loaded node no longer beats a fast one that only has to load.
            out.sort(
                key=lambda c: (
                    self._lane(c.name),
                    row_order(c.name),
                    c.est_seconds or 0.0,
                    *self._order_key(c.name),
                )
            )
        else:
            out.sort(
                key=lambda c: (
                    self._lane(c.name),
                    row_order(c.name),
                    c.rank,
                    *self._order_key(c.name),
                )
            )
        if out and self.choice_mode == "neu" and len(out) > 1:
            # the profile of the work decides the first node (choice.py); the others stay behind
            # it in the old order as the fallbacks. "alt" (the default) keeps the old order.
            from topcoat_hub import choice as choice_rules

            options = [
                choice_rules.Option(
                    name=c.name,
                    model=model,
                    loaded=c.rank == RANK_LOADED,
                    quality=self.answer_quality.get(model),
                    seconds=c.est_seconds,
                )
                for c in out
            ]
            pick = choice_rules.first_choice(
                options, choice_rules.profile_for(_WORK_LABEL.get() or "chat")
            )
            names = choice_rules.move_first([c.name for c in out], pick)
            by_name = {c.name: c for c in out}
            out = [by_name[n] for n in names]
        if out:
            return Route(out, first.name if first else None, first.state if first else None)
        pinned = f"pinned to {pin!r}: " if pin else ""  # a refusal names the pin as its reason
        if blocked:
            raise GatewayError(
                503,
                "model_unavailable",
                f"{pinned}model {model!r} is on a node that is busy (game or other programs); "
                "try again later",
                retry_after=self.settings.gateway_retry_after_seconds,
            )
        if having:
            detail = "; ".join(skipped) or "no node answers"
            raise GatewayError(
                503,
                "model_unavailable",
                f"{pinned}no connected node can serve {model!r} right now ({detail})",
                retry_after=self.settings.gateway_retry_after_seconds,
            )
        if pin:
            raise GatewayError(
                404, "model_not_found", f"{pinned}model {model!r} is not on {_pin_nodes(pin)}"
            )
        raise GatewayError(404, "model_not_found", f"model {model!r} is not on any node")

    def _allowed_by_policy(
        self, model: str, having: list[_NodeView], pin: str | None = None
    ) -> list[_NodeView]:
        """The nodes the admin's scheduling choices leave for this kind of work (interactive or
        background). Raises 503 when they leave none of the nodes that have ``model``. The row
        wins over a person's pin (``pin``: the row protects a person's own machine); the refusal
        then names the pin as the reason, so the person knows why their pick was not served."""
        policy = self._policy
        background = _IN_BACKGROUND_WORK.get()
        if background and policy.paused() and having:
            until = policy.paused_until
            wait = max(1, int((until - datetime.now(UTC)).total_seconds())) if until else 60
            raise GatewayError(
                503,
                "background_paused",
                "background work is paused by an admin",
                retry_after=min(wait, 3600),
            )
        # a node that is not in the node list of the row of the work is kept free of it: the row
        # ``embed`` for an embedding (whoever asks), ``background`` for background work, the row
        # of the application for the rest
        embedding = _EMBEDDING.get()
        if embedding:
            key = EMBED
        else:
            key = "background" if background else (job_context().application or "")
        row = policy.applications.get(key)
        named = policy.row_nodes(key)
        if background and named and not embedding:
            named = [*named, *(w for w in policy.workers if w not in named)]  # a worker's job
        if named and row is not None and ALL_NODES not in row.nodes:
            left = [n for n in having if n.name in named]
        else:
            left = list(having)
        person = job_context().user_id
        if person is not None and having and person not in having[0].admins:
            # the table is about the admins' machines: it never keeps a guest off their own, and
            # where it names none the guest may use, every one of those is left
            left += [n for n in having if n.owner_id == person and n not in left]
            left = left or list(having)
        if having and not left:
            if pin:
                message = _pin_kept_free(pin, key)
            else:
                message = (
                    f"the nodes that have {model!r} are not in the row {key!r} of the table of "
                    "applications (node policy)"
                )
            raise GatewayError(
                503,
                "node_kept_free",
                message,
                retry_after=self.settings.gateway_retry_after_seconds,
            )
        return left

    def _estimate(self, n: _NodeView, model: str, rank: int) -> float | None:
        """Seconds to a typical reply on ``n``: the load (none if loaded; a model that is still
        loading counts as a full load) plus the generation at the measured speed."""
        tps = n.speeds.get(model)
        if not tps:
            return None
        load = 0.0
        if rank != RANK_LOADED:
            size = n.sizes_mb.get(model)
            if size is None:
                return None
            load = size / (n.load_speeds.get(model) or self.settings.gateway_load_mb_per_second)
        return load + self.settings.gateway_typical_reply_tokens / tps

    # --- measured speeds ------------------------------------------------------------------

    async def _note(self, node_id: uuid.UUID, model: str, **fields: float) -> None:
        """Fold a measurement into the moving average (weight 0.3 for the new one) of the node
        and model; never raises (a measurement must not break an answer)."""
        try:
            async with self.sessionmaker() as db:
                row = await db.scalar(
                    select(NodeSpeed).where(NodeSpeed.node_id == node_id, NodeSpeed.model == model)
                )
                if row is None:
                    row = NodeSpeed(node_id=node_id, model=model, tg_samples=0, load_samples=0)
                    db.add(row)
                for key, value in fields.items():
                    old, count = getattr(row, key), getattr(row, _SAMPLES[key]) or 0
                    setattr(
                        row, key, value if old is None or count == 0 else 0.7 * old + 0.3 * value
                    )
                    setattr(row, _SAMPLES[key], count + 1)
                await db.commit()
        except Exception:
            log.exception("gateway: could not note a speed")

    async def note_speed(self, node_name: str, model: str, tokens: int, seconds: float) -> None:
        """A real answer: ``tokens`` generated in ``seconds`` (without the wait for the first
        token). Short or very quick answers say little about the speed and are left out."""
        if tokens < MIN_SPEED_TOKENS or seconds < MIN_SPEED_SECONDS:
            return
        for n in await self._nodes():
            if n.name == node_name:
                await self._note(n.id, split_model(model)[0], tg_tps=tokens / seconds)
                return

    async def note_load(
        self, node_id: uuid.UUID, model: str, size_mb: float, seconds: float
    ) -> None:
        """A real load of ``size_mb`` that took ``seconds`` (a load that returned at once, because
        the model was already there, says nothing)."""
        if seconds >= MIN_LOAD_SECONDS and size_mb > 0:
            await self._note(node_id, model, load_mb_s=size_mb / seconds)

    # --- loading --------------------------------------------------------------------------

    async def configured_context(self, node_id: uuid.UUID, model: str) -> int:
        """The context length the node's own config gives a load of ``model`` (a resident entry,
        else ``runner.model_context_lengths``, else ``runner.default_context_length``); 0 =
        nothing configured, the node's runner default (8192) applies."""
        async with self.sessionmaker() as db:
            node = await db.get(Node, node_id)
        cfg = node.config if node is not None else {}
        for r in cfg.get("residents") or []:
            if isinstance(r, dict) and r.get("model") == model and r.get("context_length"):
                return int(r["context_length"])
        runner = cfg.get("runner") or {}
        per_model = (runner.get("model_context_lengths") or {}).get(model)
        return int(per_model or runner.get("default_context_length") or 0)

    async def _load_args(
        self, cand: Candidate, model: str, min_context: int, fill: bool = False
    ) -> dict[str, Any]:
        """The arguments of ``models.load``. ``min_context`` is a floor: the node sizes the context
        itself, at least this, at least what its own config would have used (docs/PROTOCOL.md,
        "Context sized by the node"). ``fill`` (heavy work, D135) lets the node grow it as far as
        the card holds, with one slot. A node from before that gets the old explicit value, and
        only when its own config gives less."""
        args: dict[str, Any] = {"model": model}
        if min_context <= 0:
            return args
        if cand.node_id not in self._legacy_nodes:
            args["min_context_length"] = min_context
            if fill and cand.node_id not in self._no_fill_nodes:
                args["fill"] = True
            return args
        configured = await self.configured_context(cand.node_id, model)
        if (configured or DEFAULT_NODE_CONTEXT) < min_context:
            args["context_length"] = min_context
        return args

    def needs_upsize(self, cand: Candidate, min_context: int, fill: bool) -> bool:
        """Does a loaded model on ``cand`` fall short of what the work needs: less context than its
        floor, or an everyday load where heavy work asks for a fill load (D135)?"""
        if cand.rank != RANK_LOADED or not cand.context_length or not min_context:
            return False
        if cand.context_length < min_context:
            return True
        if fill and self.voice_talking():
            # no fill reload while someone talks: the voice row's model may be the one that
            # would be unloaded under a running hand-over (D127, speed and residency)
            return False
        return fill and not cand.fill and cand.node_id not in self._no_fill_nodes

    async def _wait_idle(self, node: str, bound: float) -> bool:
        """Wait (at most ``bound`` seconds) until the node answers nobody else for the hub: a
        reload never cuts a running request, it queues behind it (D135)."""
        until = time.monotonic() + bound
        while any(b["node"] == node for b in self._busy.values()):
            if time.monotonic() >= until:
                return False
            await asyncio.sleep(0.5)
        return True

    async def upsize(
        self, cand: Candidate, model: str, min_context: int, fill: bool = False
    ) -> bool:
        """Reload a loaded model that has less context than ``min_context``, or that heavy work
        wants as a fill load (``fill``, D135) while it runs as an everyday load: unload it and load
        it with the floor, so that the node sizes it again. Only while the node does nothing else
        for the hub (a fill reload waits for running requests to end, up to
        ``gateway_fill_wait_seconds``), at most once per ``UPSIZE_RETRY_SECONDS`` for the same
        need, and if the load fails the model is brought back as it was; a smaller need may then
        still be tried. Returns True when it was reloaded."""
        key = (cand.node_id, model)
        last = self._upsize_tried.get(key)
        if (
            last
            and last[0] >= min_context
            and (last[2] or not fill)
            and time.monotonic() - last[1] < UPSIZE_RETRY_SECONDS
        ):
            return False
        failed = self._upsize_failed.get(key)
        if (
            failed
            and min_context >= failed[0]
            and time.monotonic() - failed[1] < UPSIZE_RETRY_SECONDS
        ):
            return False
        lock = self._upsize_locks.setdefault(key, asyncio.Lock())
        async with lock:
            gave_up = self._fill_gave_up.get(key)
            bound = float(getattr(self.settings, "gateway_fill_wait_seconds", 0) or 0)
            if gave_up is not None and time.monotonic() - gave_up < UPSIZE_RETRY_SECONDS:
                bound = 0.0  # it stayed busy a moment ago: only an idle node is reloaded now
            if fill and not await self._wait_idle(cand.name, bound):
                self._fill_gave_up[key] = time.monotonic()
                log.info("gateway: %s on %s stays as it is: the node stayed busy", model, cand.name)
                return False
            view = next((n for n in await self._nodes() if n.id == cand.node_id), None)
            if view is None or not view.connected or view.state != "available":
                return False
            fresh = self._fresh_load(view, model)
            have = fresh.context if fresh is not None else view.contexts.get(model)
            if not have:
                return False  # unknown
            filled = fresh.fill if fresh is not None else model in view.fills
            unfilled = fill and not filled and cand.node_id not in self._no_fill_nodes
            if have >= min_context and not unfilled:
                return False  # somebody was quicker
            if not {"models.load", "models.unload"} <= view.allowed:
                return False
            if any(b["node"] == cand.name for b in self._busy.values()):
                return False  # not while it answers somebody
            self._upsize_tried[key] = (min_context, time.monotonic(), fill)
            self._load_done.pop((cand.node_id, model), None)
            try:
                gone = await self.sessions.dispatch(
                    cand.node_id,
                    "models.unload",
                    {"model": model},
                    self.settings.gateway_load_timeout_seconds,
                )
            except (NodeOffline, NodeReadOnly, ActionTimeout):
                return False
            if not gone.get("ok"):
                return False
            log.info(
                "gateway: %s on %s had %d tokens of context, loading it for %d%s",
                model,
                cand.name,
                have,
                min_context,
                " as a fill load" if fill else "",
            )
            failures = (GatewayError, NodeOffline, NodeReadOnly, ActionTimeout)
            try:
                await self.ensure_loaded(cand, model, min_context, fill)
            except failures:
                self._upsize_tried.pop(key, None)
                self._upsize_failed[key] = (min_context, time.monotonic())
                with contextlib.suppress(*failures):
                    await self.ensure_loaded(cand, model, 0)  # the way it was
                return False
            return True

    async def unload_others(self, node: str, keep: str) -> list[str]:
        """Unload every model of ``node`` except ``keep`` (a small card holds one at a time).
        Skipped while the node answers somebody else; returns what was unloaded."""
        view = next((n for n in await self._nodes(all_models=True) if n.name == node), None)
        if view is None or not view.connected or not {"models.unload"} <= view.allowed:
            return []
        if any(b["node"] == node for b in self._busy.values()):
            return []
        gone: list[str] = []
        for model, loaded in view.models.items():
            if not loaded or model == keep:
                continue
            self._load_done.pop((view.id, model), None)
            with contextlib.suppress(NodeOffline, NodeReadOnly, ActionTimeout):
                result = await self.sessions.dispatch(
                    view.id,
                    "models.unload",
                    {"model": model},
                    self.settings.gateway_load_timeout_seconds,
                )
                if result.get("ok"):
                    gone.append(model)
        return gone

    async def _make_room(self, cand: Candidate, model: str) -> float | None:
        """Keep to the node's limit of loaded models (``NodePolicy.max_loaded``): before ``model``
        is loaded, unload the others that are idle. A model with a request in flight stays; a model
        used a moment ago stays too when the load is background work (nobody waits for that), so
        a research run is not thrown out between two of its steps. When nothing can go, the
        request is told to try again: a node that holds two big models at once crashes. A model
        that is still loading counts as loaded and never goes. Returns the memory (MB) the node
        should have free once ``model`` is loaded, None when that is unknown. The caller holds the
        node's room lock (:meth:`_begin_load`)."""
        limit = self._policy.max_loaded.get(cand.name)
        view = next((n for n in await self._nodes(all_models=True) if n.id == cand.node_id), None)
        if view is None or (not limit and view.memory_free_mb is None):
            return None  # nothing to keep to: no count limit, and the node reports no memory
        # what this hub knows before the node's next heartbeat: loads it saw end, loads it runs
        fresh = {m for n, m in self._load_done if n == view.id and self._fresh_load(view, m)}
        running = {m for n, m in self._loads if n == view.id}
        loading = running | (view.loading - fresh)
        loaded_now = {m for m, loaded in view.models.items() if loaded} | fresh
        others = sorted((loaded_now | loading) - {model})
        now = time.monotonic()
        keep_for = self.settings.gateway_keep_loaded_seconds if _IN_BACKGROUND_WORK.get() else 0.0

        def idle(m: str) -> bool:
            if m in loading:
                return False
            if any(
                b["node"] == cand.name and b["model"] == m and b["kind"] != "load"
                for b in self._busy.values()
            ):
                return False
            if self.leased(cand.name, m):  # a running agent run's model, between its turns
                return False
            if self.held(cand.name, m):  # a running block run's work model, between its steps
                return False
            if self._kept_for(cand.name, m):  # just loaded for a request that is about to use it
                return False
            return now - self._last_used.get((cand.name, m), -1e9) >= keep_for

        victims: list[str] = []
        need = view.sizes_mb.get(model)
        left: float | None = None
        memory_free = view.memory_free_mb
        if memory_free is not None:
            # the memory rule: the model and its buffer must fit, and a node below the RAM floor
            # loads nothing; idle models go, least recently used first, and when they would not
            # make room the load waits (nothing is loaded into memory that is not there)
            # the reported free memory does not show (all of) a load that runs or just ended
            promised = [
                self._room_left[(view.id, m)]
                for m in (running | fresh) - {model}
                if (view.id, m) in self._room_left
            ]
            memory_free = min([memory_free, *promised])
            by_age = sorted(
                (m for m in others if idle(m)),
                key=lambda m: self._last_used.get((cand.name, m), -1e9),
            )
            plan = plan_load(
                view.ram_free_mb,
                memory_free,
                need,
                self.settings.gateway_load_buffer_percent,
                self.settings.gateway_min_free_ram_mb,
                [(m, view.sizes_mb.get(m, 0.0)) for m in by_age],
            )
            if plan is None:
                raise GatewayError(
                    503,
                    "node_memory_full",
                    f"{cand.name} has no room for {model!r} with its buffer: "
                    f"{model!r} waits until memory is free",
                    retry_after=self.settings.gateway_retry_after_seconds,
                )
            victims.extend(plan)
        if limit:  # the count limit of the node, where the policy sets one
            remaining = [m for m in others if m not in victims]
            while len(remaining) + 1 > limit:
                free = [m for m in remaining if idle(m)]
                if not free:
                    raise GatewayError(
                        503,
                        "node_holds_other_model",
                        f"{cand.name} may hold {limit} model(s) loaded and the other one is in "
                        f"use or still loading: {model!r} waits until it is free",
                        retry_after=self.settings.gateway_retry_after_seconds,
                    )
                victims.append(free[0])
                remaining.remove(free[0])
        if memory_free is not None and need is not None:
            left = memory_free + sum(view.sizes_mb.get(m, 0.0) for m in victims) - need
        await self._unload_for(cand, model, victims)
        return left

    async def _unload_for(self, cand: Candidate, model: str, victims: list[str]) -> None:
        """Unload ``victims`` to make room for ``model`` (:meth:`_make_room`)."""
        for victim in victims:
            log.info("gateway: unloading %s on %s to make room for %s", victim, cand.name, model)
            self._load_done.pop((cand.node_id, victim), None)
            try:
                gone = await self.sessions.dispatch(
                    cand.node_id,
                    "models.unload",
                    {"model": victim},
                    self.settings.gateway_load_timeout_seconds,
                )
            except (NodeOffline, NodeReadOnly, ActionTimeout) as exc:
                raise GatewayError(
                    503, "unload_failed", f"could not unload {victim!r}: {exc}"
                ) from exc
            if not gone.get("ok"):
                reason = str((gone.get("error") or {}).get("message") or "")
                # the node's own idle unload may have been faster: the room is there all the same
                if "not loaded" not in reason:
                    raise GatewayError(
                        503, "unload_failed", f"could not unload {victim!r}: {reason or 'refused'}"
                    )

    async def ensure_loaded(
        self, cand: Candidate, model: str, min_context: int = 0, fill: bool = False
    ) -> None:
        """Load ``model`` on the node once, however many requests wait for it. The node
        itself also returns the running load if one is in progress (resident reload).
        ``min_context`` (an agent run, a chat with tools): the node is asked for at least this
        much context per slot and sizes the rest itself (see :meth:`_load_args`); ``fill``
        (heavy work, D135) lets it grow that as far as the card holds."""
        pending = self._loads.get((cand.node_id, model))
        if pending is None:
            pending = await self._begin_load(cand, model, min_context, fill)
        if pending is not None:
            # shielded: a request that is given up leaves the load to the others that wait for it
            await asyncio.shield(pending)
        self._placed[(cand.name, model)] = (time.monotonic(), self._asker())

    @staticmethod
    def _asker() -> tuple[Any, Any]:
        ctx = job_context()
        return ctx.conversation_id, ctx.task_id

    def _kept_for(self, node: str, model: str) -> bool:
        """Was ``model`` just loaded on ``node`` for another request that has not used it yet? A
        chat loads its model first and builds its prompt then (:meth:`reserve`): without this the
        next request would unload it in between, and the chat would find its place taken. The
        same conversation or run may let its own go (its memory search needs a model too)."""
        at, asker = self._placed.get((node, model), (-1e9, (None, None)))
        if time.monotonic() - at >= PLACED_SECONDS:
            return False
        return asker == (None, None) or asker != self._asker()

    async def _begin_load(
        self, cand: Candidate, model: str, min_context: int, fill: bool
    ) -> "asyncio.Future[None] | None":
        """Make room for ``model`` and start its load as a task of its own, one request at a time
        per node: the next one sees this load and counts it. Room is made for each request by
        itself, since what may go depends on who asks (background work, a run's own model).
        Returns the load to wait for, or None when another request's load of the model ended
        while this one waited for its turn."""
        key = (cand.node_id, model)
        asked = time.monotonic()
        # noted from here on, so that no resident is loaded into the room being made (D129)
        tracked = self._track(cand.name, model, "load")
        started = False
        try:
            async with self._room_locks.setdefault(cand.node_id, asyncio.Lock()):
                pending = self._loads.get(key)
                if pending is not None:
                    return pending
                done = self._load_done.get(key)
                if done is not None and done.mono >= asked:
                    return None
                left = await self._make_room(cand, model)
                pending = self._loads.get(key)
                if pending is not None:  # its resident load began meanwhile (load_resident)
                    return pending
                if left is None:
                    self._room_left.pop(key, None)
                else:
                    self._room_left[key] = left
                future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
                self._loads[key] = future
                spawn(self._load(cand, model, min_context, fill, future, tracked))
                started = True
                return future
        finally:
            if not started:
                self._untrack(tracked)

    async def _load(
        self,
        cand: Candidate,
        model: str,
        min_context: int,
        fill: bool,
        future: "asyncio.Future[None]",
        tracked: int,
    ) -> None:
        """Run the load ``future`` stands for; how it ends is told to everyone who waits for it."""
        key = (cand.node_id, model)
        failure: Exception | None = None
        try:
            started = time.monotonic()
            args, result = await self._ask_load(cand, model, min_context, fill)
            if result.get("ok") and cand.size_mb:
                await self.note_load(cand.node_id, model, cand.size_mb, time.monotonic() - started)
            if not result.get("ok"):
                err = result.get("error") or {}
                raise GatewayError(
                    503, err.get("code", "load_failed"), err.get("message", "load failed")
                )
            self._load_done[key] = load_done(args, min_context, result)
        except asyncio.CancelledError:  # the hub goes down
            failure = GatewayError(503, "load_failed", "the load was cut off")
            raise
        except Exception as exc:  # raised in every request that waits for the load
            failure = exc
        finally:
            self._untrack(tracked)
            self._loads.pop(key, None)
            if failure is None:
                future.set_result(None)
            else:
                future.set_exception(failure)
                future.exception()  # consumed: nobody may be waiting any more

    async def _ask_load(
        self, cand: Candidate, model: str, min_context: int, fill: bool
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Send ``models.load`` and return the arguments that counted with the node's answer. An
        older node that refuses a newer argument is remembered and asked again without it."""

        async def ask() -> tuple[dict[str, Any], dict[str, Any]]:
            args = await self._load_args(cand, model, min_context, fill)
            return args, await self.sessions.dispatch(
                cand.node_id, "models.load", args, self.settings.gateway_load_timeout_seconds
            )

        def invalid(result: dict[str, Any]) -> bool:
            error = result.get("error") or {}
            return not result.get("ok") and error.get("code") == "invalid_args"

        args, result = await ask()
        if (
            invalid(result)
            and "fill" in args
            and "fill" in str((result.get("error") or {}).get("message") or "")
        ):
            # a node from before D135: it sizes by the floor alone
            self._no_fill_nodes.add(cand.node_id)
            args, result = await ask()
        if invalid(result) and "min_context_length" in args:
            # a node from before the argument existed: remember it, ask the old way
            self._legacy_nodes.add(cand.node_id)
            args, result = await ask()
        return args, result

    # --- proxying -------------------------------------------------------------------------

    def _record(
        self,
        record: dict[str, Any],
        asked_mono: float,
        *,
        started: float | None,
        outcome: str,
        code: str | None,
    ) -> None:
        """Write the record of one request (SCH-03 step 3): never content, never raises."""
        if self.job_log is None or record.get("work") in NO_RECORD_WORK:
            return
        now = time.monotonic()
        ctx = job_context()
        values = {
            **record,
            "user_id": ctx.user_id,
            "conversation_id": ctx.conversation_id,
            "message_id": ctx.message_id,
            "task_id": ctx.task_id,
            "application": ctx.application,
            "outcome": outcome,
            "error_code": code,
            "waited_ms": int(((started if started is not None else now) - asked_mono) * 1000),
            "duration_ms": int((now - started) * 1000) if started is not None else 0,
            "finished_at": utcnow(),
        }
        spawn(self.job_log.write(**values))

    def _slot_freed(self) -> None:
        """A place of a node was given back: the queue serves the next request, then the free
        listeners run (the chat digester starts the chats it had waiting). Each runs in an empty
        context: what it starts is not the work of whoever gave the place back, so it must not
        inherit their person, program, label or place in the queue."""
        self._pool.poke()
        for listener in list(self.free_listeners):
            contextvars.Context().run(listener)

    def _slot(self, node_id: uuid.UUID, capacity: int | None = None) -> JobQueue:
        """The queue of a node. Its size is what the node reports (``n_parallel`` of its loaded
        models); while that is not known the queue keeps the size it has (1 at first).

        Only a request that joins the queue passes ``capacity``: its candidates are the newest
        view of the node. Everything later (a grant, the end of the request) only looks the queue
        up, because a candidate keeps the count it was made with: two waiting requests with
        different counts would else change the size back and forth, each change asking for another
        grant, without end."""
        slot = self._slots.get(node_id)
        if slot is None:
            slot = JobQueue(capacity or 1, aging_seconds=self.settings.gateway_queue_aging_seconds)
            slot.on_change = self._slot_freed  # a freed place serves the next request in line
            self._slots[node_id] = slot
        elif capacity:
            slot.set_capacity(capacity)
        return slot

    async def _start(
        self,
        cand: Candidate,
        model: str,
        method: str,
        path: str,
        body: bytes,
        accept: str,
        held_place: int,
        asked_mono: float,
        requested: str = "",
    ) -> Upstream | tuple[int, dict[str, Any]]:
        """Send proxy_request; return the running Upstream, or (status, error) when the node
        answered with proxy_end and no data. The caller holds a place on the node (``held_place``,
        taken from the pool's queue); it is given back here on every way out except a returned
        Upstream, which gives it back when it is closed. ``asked_mono`` is when the request was
        made, so the record counts the time in the queue."""
        slot = self._slot(cand.node_id)
        session = self.sessions.get(cand.node_id)
        if session is None or session.read_only:
            slot.release(held_place)
            raise NodeOffline()
        first_byte = (
            self.settings.gateway_background_first_byte_timeout_seconds
            if _IN_BACKGROUND_WORK.get()
            else self.settings.gateway_first_byte_timeout_seconds
        )
        priority = held_place
        asked_at = utcnow() - timedelta(seconds=max(0.0, time.monotonic() - asked_mono))
        record = {
            "work": (_WORK_LABEL.get() or ("background" if _IN_BACKGROUND_WORK.get() else "chat"))[
                :40
            ],
            "caller": caller_chain()[:200],
            # what was asked for (``model@node`` when the node was named) and whether the node was
            # named: a measurement reads from these whether a lane ran where it was pinned
            "requested": (requested or model)[:255],
            "chosen_model": model[:255],
            "chosen_node": cand.name,
            "source": "pinned" if split_model(requested)[1] else "picked",
            "place": priority,
            "model_loaded": cand.rank == RANK_LOADED,
            "created_at": asked_at,
        }
        started_mono = time.monotonic()
        record["started_at"] = utcnow()
        stream_id = str(uuid.uuid4())
        queue = session.open_stream(stream_id)
        tracked = self._track(cand.name, model)
        self._placed.pop((cand.name, model), None)  # used: from here on it is in flight
        early: list[StreamStatus] = []  # proxy_status seen before the first data
        pause_limit = self.settings.gateway_pause_timeout_seconds
        closed = False
        finished = False  # the node ended the stream (or is gone): nothing to cancel

        async def send_cancel() -> None:
            with contextlib.suppress(RuntimeError, OSError):
                await session.send(envelope("proxy_cancel", {"stream_id": stream_id}))

        end: dict[str, str] = {}  # how it went, for the record: "code" of a failure
        tail = StatsTail()  # what the model says about itself at the end of the answer

        def close() -> None:
            """End the stream: cancel it on the node unless it ended, free the slot."""
            nonlocal closed
            if closed:
                return
            closed = True
            self._untrack(tracked)
            session.close_stream(stream_id)
            slot.release(priority)
            if not finished:
                spawn(send_cancel())
            outcome = "failed" if end.get("code") else ("done" if finished else "cancelled")
            record.update(tail.stats())
            self._record(
                record, asked_mono, started=started_mono, outcome=outcome, code=end.get("code")
            )

        headers = {"content-type": "application/json"}
        if accept:
            headers["accept"] = accept[:1024]
        try:
            await session.send(
                envelope(
                    "proxy_request",
                    {
                        "stream_id": stream_id,
                        "model": model,
                        "method": method,
                        "path": path,
                        "headers": headers,
                        "body": base64.b64encode(body).decode(),
                    },
                )
            )
            first = await asyncio.wait_for(queue.get(), first_byte)
            # The node may pause (its user came back) while it still reads the prompt.
            while first is not STREAM_LOST and first["type"] == "proxy_status":
                status = _stream_status(first)
                early.append(status)
                limit = pause_limit if status.state == "paused" else first_byte
                first = await asyncio.wait_for(queue.get(), limit)
        except TimeoutError as exc:
            end["code"] = "timeout"
            close()
            raise GatewayError(504, "timeout", f"node {cand.name} did not answer in time") from exc
        except BaseException:
            close()
            raise
        if first is STREAM_LOST:
            finished = True
            end["code"] = "node_offline"
            close()
            raise NodeOffline()
        if first["type"] == "proxy_end":
            finished = True
            if first["body"]["status"] >= 400:
                end["code"] = f"http_{first['body']['status']}"
            close()
            return first["body"]["status"], first["body"].get("error") or {}

        chunk = first["body"]
        idle = self.settings.gateway_idle_timeout_seconds
        ended: dict[str, Any] = {}
        stalled: list[bool] = []

        def make_body(with_status: bool) -> AsyncIterator[bytes | StreamStatus]:
            async def body_iter() -> AsyncIterator[bytes | StreamStatus]:
                nonlocal finished
                paused = bool(early) and early[-1].state == "paused"
                try:
                    if with_status:
                        for st in early:
                            yield st
                    first_data = base64.b64decode(chunk["data"])
                    tail.feed(first_data)
                    yield first_data
                    while True:
                        # A paused node is silent on purpose; it says when it goes on.
                        limit = pause_limit if paused else idle
                        try:
                            msg = await asyncio.wait_for(queue.get(), limit)
                        except TimeoutError:
                            log.warning("gateway: node %s stalled, ending stream", cand.name)
                            stalled.append(True)
                            return
                        if msg is STREAM_LOST:
                            finished = True  # the node is gone; nothing to cancel
                            end["code"] = "node_offline"
                            return
                        if msg["type"] == "proxy_status":
                            status = _stream_status(msg)
                            paused = status.state == "paused"
                            if with_status:
                                yield status
                            continue
                        if msg["type"] == "proxy_end":
                            finished = True
                            if err := msg["body"].get("error"):
                                ended.update(err)
                                end["code"] = str(err.get("code") or "stream_error")[:40]
                                log.warning("gateway: stream from %s ended with %s", cand.name, err)
                            return
                        data = base64.b64decode(msg["body"]["data"])
                        tail.feed(data)
                        yield data
                finally:
                    close()  # cancels on the node if the client went away or the stream stalled

            return body_iter()

        return Upstream(
            status=chunk.get("status", 200),
            content_type=chunk.get("content_type") or "application/octet-stream",
            body=make_body(False),  # type: ignore[arg-type]  # no StreamStatus items without status
            node=cand.name,
            close=close,
            status_body=lambda: make_body(True),
            ended=ended,
            stalled=stalled,
        )

    async def reserve(self, requested: str, min_context: int = 0) -> Placement:
        """Choose the node a chat request runs on and have the model loaded there (SCH-03 step 2),
        so the prompt can be built with the context length of that node. Raises the errors
        :meth:`forward` raises when no node can serve. Pass the result to :meth:`forward`."""
        model, pin = split_model(requested)
        model = self.background_model(model, pin)
        route = await self.candidates(model, pin)
        errors: list[str] = []
        reasons: list[str] = []
        busy = False
        # a node with a free place first (the order inside each group stays): the request does not
        # wait behind a busy node while another suitable node is idle
        for cand in sorted(route.candidates, key=lambda c: not self._has_room(c)):
            session = self.sessions.get(cand.node_id)
            if session is None or session.read_only:
                errors.append(f"{cand.name}: offline")
                continue
            if cand.rank == RANK_LOADED:
                return Placement(cand, route, model)
            try:
                await self.ensure_loaded(cand, model, min_context)
            except (NodeOffline, NodeReadOnly):
                errors.append(f"{cand.name}: offline")
                continue
            except ActionTimeout:
                errors.append(f"{cand.name}: load timed out")
                continue
            except GatewayError as exc:
                errors.append(f"{cand.name}: {exc.message}")
                if exc.code in ("insufficient_memory", "insufficient_disk"):
                    reasons.append(exc.code)
                busy = busy or exc.code in ("busy", "model_unavailable")
                continue
            # the node reports the real context length and slots once the model is loaded
            fresh = await self.candidates(model, pin)
            loaded = next((c for c in fresh.candidates if c.node_id == cand.node_id), cand)
            return Placement(loaded, route, model)
        raise GatewayError(
            503,
            "model_unavailable",
            f"no node could serve {model!r}: " + "; ".join(errors),
            retry_after=self.settings.gateway_retry_after_seconds if busy or errors else None,
            reason=reasons[0] if reasons else "",
        )

    async def forward(
        self,
        requested: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        accept: str = "",
        min_context: int = 0,
        placement: Placement | None = None,
        wait_pinned: bool = False,
        shapes: bool = True,
    ) -> Upstream:
        """Route a request for ``requested`` (``model`` or ``model@node``) and start it. With a
        ``placement`` (:meth:`reserve`) the node it names is tried first.

        With ``wait_pinned`` (the hub's own runs through :meth:`call`: agent turns and block steps,
        ``WAIT_PINNED_LABELS``; not a chat answer, the other calls made inside a person's request or
        a /v1 client, which hear 503 at once and retry themselves), a request
        pinned to a node (``model@node``) that finds no room there right now
        (``ROOM_CODES``: the node is busy, yielded or paused, holds another model, its memory or
        queue is full) waits on ``retry_after`` and asks again, up to
        ``gateway_pinned_wait_seconds`` (#263: a pinned run failed within 30 s). A refusal no
        waiting ends (the model is not there, the node policy keeps the node free) is answered at
        once."""
        # no secret reaches a model: the one place every request passes (prompt_filter). In a
        # thread: a long prompt takes some tenths of a second, and the hub goes on meanwhile
        if payload is not None:
            payload = await asyncio.to_thread(prompt_filter.mask_payload, payload, shapes)
        wanted, pin = split_model(requested)
        bound = float(getattr(self.settings, "gateway_pinned_wait_seconds", 0) or 0)
        until = time.monotonic() + (bound if pin and wait_pinned else 0)
        # what the run this request belongs to needs (D135): its own floor (a research run asks
        # more than an agent's) and whether it may fill the card
        # only requests that name a floor themselves (the run's own model turns): a chore inside
        # the run (a precheck on a small model, an embedding) keeps its everyday load
        need = context_need()
        fill = False
        if min_context and path == "/v1/chat/completions":
            min_context = max(min_context, need.min_context)
            fill = need.fill and (_WORK_LABEL.get() or "") not in CHORE_LABELS
        while True:
            try:
                return await self._forward_once(
                    requested, method, path, payload, accept, min_context, placement, fill
                )
            except GatewayError as exc:
                left = until - time.monotonic()
                if exc.code not in ROOM_CODES or exc.status != 503 or left <= 0:
                    raise
                pause = min(
                    float(exc.retry_after or self.settings.gateway_retry_after_seconds), left
                )
                log.info("pinned %s: no room (%s), waiting %.0f s", requested, exc.message, pause)
                waits = [(name, wanted) for name in (pin or "").split(",")]
                for key in waits:
                    self._pinned_waits[key] = self._pinned_waits.get(key, 0) + 1
                try:
                    await asyncio.sleep(max(pause, 0.0))
                finally:
                    for key in waits:
                        left_waits = self._pinned_waits.get(key, 0) - 1
                        if left_waits > 0:
                            self._pinned_waits[key] = left_waits
                        else:
                            self._pinned_waits.pop(key, None)

    async def _forward_once(
        self,
        requested: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        accept: str,
        min_context: int,
        placement: Placement | None,
        fill: bool = False,
    ) -> Upstream:
        model, pin = split_model(requested)
        if path == "/v1/chat/completions":  # embeddings and the like keep their own model
            model = self.background_model(model, pin)
        body = b""
        if payload is not None:
            if path == "/v1/chat/completions":  # the setting the bench showed best for this kind
                payload = model_profiles.apply(
                    payload,
                    self.profiles.get(model),
                    model_profiles.function_of(payload, _WORK_LABEL.get() or ""),
                )
                payload = model_profiles.thinking(model, payload)  # the switch per family (2.23)
            body = json.dumps({**payload, "model": model}).encode()
        errors: list[str] = []
        reasons: list[str] = []
        busy = False
        timed_out: GatewayError | None = None
        listed_at = time.monotonic()  # what the candidates say is true from here on
        route = await self.candidates(model, pin)
        order = route.candidates
        stay = self.lease_node(model) if placement is None else None
        if stay is not None:
            # an agent run stays on the node it works on: its prompt cache lies there and its
            # prompt was fitted to that node's context (A2-04); others only when it has no place
            order = sorted(order, key=lambda c: c.name != stay)
        if placement is not None:
            first = next((c for c in order if c.node_id == placement.cand.node_id), None)
            if first is not None:
                # the prompt was built for the context of the placed node: another node may take
                # the request only if it cannot give less context than that
                need = placement.cand.context_length
                rest = [
                    c
                    for c in order
                    if c is not first
                    and (need is None or c.context_length is None or c.context_length >= need)
                ]
                order = [first, *rest]
        asked_mono = time.monotonic()
        pending = list(order)
        for cand in pending:  # once per request, not at every try: the view only gets older
            self._slot(cand.node_id, cand.slots)
        tries: dict[uuid.UUID, int] = {}
        while pending:
            # wait here, not on a node: whichever node of the pool has a free place takes the
            # request (no timer; a full queue refuses at once)
            cand, place = await self._take_room(pending, model)
            attempt = tries.get(cand.node_id, 0)
            tries[cand.node_id] = attempt + 1
            handed = False  # the place is given to _start, which gives it back
            try:
                if attempt == 0 and self.needs_upsize(cand, min_context, fill):
                    await self.upsize(cand, model, min_context, fill)
                if cand.rank != RANK_LOADED or attempt > 0:
                    meanwhile = (
                        await self._loaded_meanwhile(cand, model, listed_at)
                        if attempt == 0
                        else None
                    )
                    if meanwhile is None:
                        await self.ensure_loaded(cand, model, min_context, fill)
                    elif self.needs_upsize(meanwhile, min_context, fill):
                        # loaded meanwhile for a use that needed less context (#589)
                        await self.upsize(meanwhile, model, min_context, fill)
                handed = True
                started = await self._start(
                    cand, model, method, path, body, accept, place, asked_mono, requested
                )
            except (NodeOffline, NodeReadOnly):
                errors.append(f"{cand.name}: offline")
                pending.remove(cand)
                continue
            except ActionTimeout:
                errors.append(f"{cand.name}: load timed out")
                pending.remove(cand)
                continue
            except GatewayError as exc:
                errors.append(f"{cand.name}: {exc.message}")
                pending.remove(cand)
                if exc.status == 504:
                    timed_out = exc  # a node that did not answer in time: try the next one
                    continue
                if exc.code in ("insufficient_memory", "insufficient_disk"):
                    reasons.append(exc.code)
                busy = busy or exc.code in ("busy", "model_unavailable")
                continue
            finally:
                if not handed:
                    self._slot(cand.node_id).release(place)
            if isinstance(started, Upstream):
                log.info(
                    "gateway: %s %s -> %s (from %s, pin=%s, preferred=%s)",
                    path,
                    model,
                    cand.name,
                    caller_chain(),
                    pin,
                    route.preferred,
                )
                if route.preferred and route.preferred != cand.name and (pin is None or "," in pin):
                    started.fallback_from = route.preferred
                    started.fallback_state = route.preferred_state
                return started
            status, err = started
            code = err.get("code", "")
            if code == "not_loaded" and attempt == 0:
                continue  # unloaded meanwhile (idle, pressure): load and retry once
            if code == "busy":
                busy = True
                errors.append(f"{cand.name}: busy")
                pending.remove(cand)
                continue
            raise GatewayError(status, code or "upstream_error", err.get("message", ""))
        if timed_out is not None and len(errors) == 1:
            raise timed_out  # the only node asked did not answer in time
        raise GatewayError(
            503,
            "model_unavailable",
            f"no node could serve {model!r}: " + "; ".join(errors),
            retry_after=self.settings.gateway_retry_after_seconds if busy or errors else None,
            reason=reasons[0] if reasons else "",
        )

    async def _loaded_meanwhile(
        self, cand: Candidate, model: str, since: float
    ) -> Candidate | None:
        """Did another request load the model on this node while this one waited for its place?
        (The candidates were made before the wait, at ``since``; the load is then done, not to be
        asked again.) A load this hub saw end after ``since`` counts even before the node's
        heartbeat shows it. Returns ``cand`` as a loaded candidate with the context that load
        has, for the caller's upsize check (#589: that load may have been for less context), or
        None when it is not loaded."""
        view = next((v for v in await self._nodes() if v.id == cand.node_id), None)
        done = self._load_done.get((cand.node_id, model))
        fresh = self._fresh_load(view, model) if view is not None else None
        if done is not None and done.mono >= since and (view is None or fresh is not None):
            return replace(cand, rank=RANK_LOADED, context_length=done.context, fill=done.fill)
        if view is not None and view.models.get(model):
            return replace(
                cand,
                rank=RANK_LOADED,
                context_length=view.contexts.get(model),
                fill=model in view.fills,
            )
        return None

    def _fresh_load(self, view: _NodeView, model: str) -> LoadDone | None:
        """A load of ``model`` this hub saw end on the node after the node's last stored
        heartbeat: the node runs it, but the node view does not show it yet (#589). A heartbeat
        stored after the load is the truth again (it may show the model unloaded since)."""
        done = self._load_done.get((view.id, model))
        if done is None or (view.seen_at is not None and view.seen_at >= done.wall):
            return None
        return done

    def _has_room(self, cand: Candidate) -> bool:
        """Would a request of the current place start on this node right now?"""
        queue = self._slots.get(cand.node_id)
        if queue is None:
            return True
        place = clamp_place(self._place(current_priority()))
        return can_start(place, queue.running(), queue.capacity)

    def _source(self) -> tuple[str, str]:
        """Who asks, for the caps of the queue: the kind of work (chat, agent, background, bench)
        and the person it is for."""
        ctx = job_context()
        label = _WORK_LABEL.get() or ""
        if label == "bench":
            source = "bench"
        elif ctx.task_id is not None:
            source = "agent"
        elif _IN_BACKGROUND_WORK.get():
            source = "background"
        else:
            source = "chat"
        return source, str(ctx.user_id) if ctx.user_id is not None else ""

    async def _take_room(self, offers: list[Candidate], model: str) -> tuple[Candidate, int]:
        """Wait in the pool's queue for a free place on any of ``offers`` and return the node whose
        place is now held, with the place. A full queue refuses at once."""
        source, owner = self._source()
        place = self._place(current_priority())
        label = _WORK_LABEL.get() or ("background" if _IN_BACKGROUND_WORK.get() else "chat")
        try:
            offer, taken = await self._pool.take(
                offers,
                place,
                source=source,
                owner=owner,
                info={"kind": label, "model": model, **_context_facts()},
            )
        except QueueFull as exc:
            raise GatewayError(
                503,
                "queue_full",
                f"the queue is full ({exc.depth} of {exc.limit} waiting"
                f"{' for this source' if exc.scope == 'source' else ''}); try again later",
                retry_after=self.settings.gateway_retry_after_seconds,
            ) from exc
        assert isinstance(offer, Candidate)  # noqa: S101 - the queue hands back what it was given
        return offer, taken

    def pool_waiting_jobs(self) -> list[dict[str, Any]]:
        """The requests that wait for a node of the pool, in the order they will be served."""
        return self._pool.waiting_jobs()

    async def call(
        self,
        requested: str,
        path: str,
        payload: dict[str, Any],
        accept: str = "",
        min_context: int = 0,
        label: str = "",
    ) -> dict[str, Any]:
        """A whole non-streaming request for the hub's own use (embeddings, memory
        extraction): routed like any client request, the JSON answer returned. ``label`` names
        the work for the nodes overview unless an outer ``work()`` block already did."""
        payload = chore_payload(payload, label, path)
        with work(label) if label and _WORK_LABEL.get() is None else contextlib.nullcontext():
            upstream = await self.forward(
                requested,
                "POST",
                path,
                payload,
                accept=accept,
                min_context=min_context,
                wait_pinned=label in WAIT_PINNED_LABELS,
            )
        try:
            raw = b"".join([chunk async for chunk in upstream.body])
        finally:
            upstream.close()
        if upstream.status != 200:
            if is_context_full(raw.decode("utf-8", "replace")):
                raise GatewayError(
                    503,
                    "context_full",
                    CONTEXT_FULL_MESSAGE,
                    retry_after=self.settings.gateway_retry_after_seconds,
                )
            raise GatewayError(
                502, "model_error", f"the model answered {upstream.status}: {raw[:200]!r}"
            )
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise GatewayError(502, "model_error", "the model did not answer with JSON") from exc
        if not isinstance(data, dict):
            raise GatewayError(502, "model_error", "the model answered with an unexpected shape")
        return data

    async def call_streamed(
        self,
        requested: str,
        path: str,
        payload: dict[str, Any],
        min_context: int = 0,
        label: str = "",
        placement: Placement | None = None,
    ) -> dict[str, Any]:
        """Like :meth:`call`, but the request is a stream and the pieces are put together again
        into the answer a non-streaming request would have returned.

        The point is the clock: a whole answer from a slow node can take minutes, and nothing
        reaches the hub meanwhile. Every piece (llama.cpp also sends the progress of reading the
        prompt, ``return_progress``) shows that the model is alive, so the only reasons to give
        up are a node that is gone and a node that stands still for ``gateway_idle_timeout_seconds``
        — not the time an answer takes."""
        body = {
            **chore_payload(payload, label, path),
            "stream": True,
            "stream_options": {"include_usage": True},
            "return_progress": True,
        }
        with work(label) if label and _WORK_LABEL.get() is None else contextlib.nullcontext():
            upstream = await self.forward(
                requested,
                "POST",
                path,
                body,
                accept="text/event-stream",
                min_context=min_context,
                placement=placement,
                wait_pinned=label in WAIT_PINNED_LABELS,
                # the questions of a measurement are the hub's own, made-up passwords included
                shapes=label != "bench",
            )
        assembler = StreamAssembler()
        raw = b""
        try:
            async for piece in upstream.body:
                if upstream.status != 200:
                    raw += piece  # the error body, not an event stream
                    continue
                assembler.feed(piece)
        finally:
            upstream.close()
        if upstream.status != 200:
            if is_context_full(raw.decode("utf-8", "replace")):
                raise GatewayError(
                    503,
                    "context_full",
                    CONTEXT_FULL_MESSAGE,
                    retry_after=self.settings.gateway_retry_after_seconds,
                )
            raise GatewayError(
                502, "model_error", f"the model answered {upstream.status}: {raw[:200]!r}"
            )
        # ``reason`` "cut": the answer broke off on the node's side (the model was unloaded, the
        # node stood still, the stream stopped early). Another try on another place may work; a
        # caller that may repeat a request reads it (blocks/service.py, issue 2.18)
        if upstream.ended:
            raise GatewayError(
                502,
                "model_error",
                "the node ended the answer: " + str(upstream.ended)[:200],
                reason=CUT,
            )
        if upstream.stalled:
            raise GatewayError(
                504, "timeout", f"node {upstream.node} stopped answering", reason=CUT
            )
        if assembler.error:
            raise GatewayError(502, "model_error", assembler.error)
        if not assembler.done and not assembler.finish_reason:
            raise GatewayError(
                502, "model_error", "the answer ended before it was complete", reason=CUT
            )
        return assembler.result()

    async def node_state(self, name: str) -> str:
        """The state a node reports (``available``, ``busy_gaming``, ``yielded``, ``paused``, ...),
        ``offline`` when it is not connected or unknown: what a parked block step waits on."""
        for n in await self._nodes():
            if n.name == name:
                return n.state if n.connected else "offline"
        return "offline"

    async def any_node_available(self) -> bool:
        """True if a connected node is ``available`` (no game, no VRAM pressure): the
        condition for background work such as the memory consolidation."""
        if self._policy.paused():
            return False
        allowed = self._policy.row_nodes("background")
        return any(
            n.connected
            and n.state == "available"
            and (not allowed or n.name in allowed)
            and n.house
            for n in await self._nodes()
        )
