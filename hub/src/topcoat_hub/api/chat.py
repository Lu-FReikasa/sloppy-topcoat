"""Chat API for the GUI (E2-01): conversations, streamed answers, settings.

All personal data goes through :class:`topcoat_hub.chat_store.ChatStore`, created for the
calling user (D20). Callers are the dev admin (GUI) or any user with an API key.
"""

import asyncio
import contextlib
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import (
    akten,
    app_scope,
    chat,
    chat_images,
    conversation_context,
    screen_reads,
    secretary,
    tool_groups,
)
from topcoat_hub.api.answers import EventStream
from topcoat_hub.api.chat_answers import (
    AktenBoard,
    ChatModel,
    ChatSettings,
    ConversationDetail,
    ConversationOut,
    DirectTalk,
    ListedConversation,
    MessageOut,
    Paused,
    PromptSnapshot,
    SectionStarted,
    SegmentBreak,
    Segments,
    Steered,
    Stopped,
    Thread,
    ToolsOverview,
    TurnFilingOut,
    TurnFilings,
    WorkCard,
)
from topcoat_hub.api.research import may_research
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.blocks.service import BlockError
from topcoat_hub.chat_engine import pipeline
from topcoat_hub.chat_engine import turn as turn_prep
from topcoat_hub.chat_engine.answer import _launch, start_research_job
from topcoat_hub.chat_engine.common import (
    _chain_ids,
    _defaults,
    _error,
    _http,
    _iso,
    hub_language,
    message_view,
)
from topcoat_hub.chat_runs import AnswerRun, _delta_of
from topcoat_hub.chat_store import (
    ChatStore,
)
from topcoat_hub.digest_store import DigestStore
from topcoat_hub.github_access import GITHUB_NODE
from topcoat_hub.identity import IDENTITY_NODE
from topcoat_hub.inventory import INVENTORY_NODE
from topcoat_hub.knowledge import KNOWLEDGE_NODE
from topcoat_hub.message_service import MessageService
from topcoat_hub.model_downloads import MODELS_NODE
from topcoat_hub.models import (
    Conversation,
    Message,
    Node,
    User,
)
from topcoat_hub.personas import PersonaError, PersonaStore, clean_components
from topcoat_hub.project_base import ProjectError
from topcoat_hub.project_events import SYSTEM
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.segments import SegmentStore, parse_breaks, split
from topcoat_hub.services import services, services_of
from topcoat_hub.steering import SteeringError
from topcoat_hub.tools import Caller, ToolError
from topcoat_hub.topcoat_self import TOPCOAT_NODE

log = logging.getLogger(__name__)

SEGMENT_BREAKS_KEPT = 50  # newest "new section" moments stored per conversation

# the workspace a conversation belongs to when a browser session names none (app_scope.py)
DEFAULT_APPLICATION = "chat"

router = APIRouter(prefix="/api")

ModelName = Annotated[str, Field(min_length=1, max_length=255)]
Quality = Literal["fast", "balanced", "thorough"]
GroupKey = Literal[
    "docker",
    "journal",
    "host",
    "network",
    "monitors",
    "reach",
    "notes",
    "identity",
    "topcoat",
    "github",
    "shell",
    "workshop",
    "trace",
    "project",
    "wiki",
    "sheets",
    "infra",
    "screen",
]


class ToolScope(BaseModel):
    """Which nodes and tool groups the assistant may use in a conversation, and whether it may use
    the internet (E3-04). ``null`` for nodes or groups means all of them, for ``internet`` the
    user's default; the scope only narrows what the user's grants allow. The internet (web search
    and reading pages) is its own switch: it does not depend on the servers chosen."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[Annotated[str, Field(min_length=1, max_length=63)]] | None = Field(
        None, max_length=100
    )
    groups: list[GroupKey] | None = None
    internet: bool | None = None
    # false = incognito: the assistant neither uses nor keeps notes about the user in this
    # conversation; null = the user's setting. It can only switch notes off, never on.
    memory: bool | None = None


NodeName = Annotated[str, Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]*$")]


class ConversationContext(BaseModel):
    """A desktop window's view, ids and title; cleaned again by conversation_context.clean."""

    model_config = ConfigDict(extra="forbid")

    module: str = Field(min_length=1, max_length=60)
    props: dict[str, str | int | bool] = Field(default_factory=dict, max_length=8)
    title: str = Field("", max_length=200)


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field("", max_length=200)
    model: ModelName | None = None
    node: NodeName | None = None
    quality: Quality | None = None
    tool_scope: ToolScope | None = None  # null = the user's last choice
    persona_ref: uuid.UUID | None = None  # null = the persona the user has chosen as default
    # the workspace (application) the conversation is started in, e.g. ``dev``
    application: str | None = Field(None, max_length=40, pattern="^[a-z0-9][a-z0-9-]*$")
    # where it was started: the desktop window Clipper is attached to (conversation_context.py)
    context: ConversationContext | None = None
    # D127 V5: a voice conversation is its own kind, listed on the Voice page
    channel: Literal["text", "voice"] = "text"


class ConversationUpdate(BaseModel):
    """Only the fields that are present change; ``null`` resets model / node to automatic."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(None, max_length=200)
    model: ModelName | None = None
    node: NodeName | None = None
    quality: Quality | None = None  # null = the user's default
    tool_scope: ToolScope | None = None  # null = everything the user may use
    persona_ref: uuid.UUID | None = None  # null = no persona (E3-06)
    pinned: bool | None = None  # kept open in Start (2026-11-13)
    done: bool | None = None  # marked done; false opens it again


class MessageFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["helped", "unfit"] | None = None  # null takes it back


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field("", max_length=100_000)
    # E3-01d: a check of the user's servers before the answer. auto = when the question is about
    # them, on = always ("check the servers"), off = never.
    tools: Literal["auto", "on", "off"] = "auto"
    # D125: images (base64, a data URL is fine), re-encoded by the hub before anything keeps them
    images: list[Annotated[str, Field(max_length=chat_images.MAX_UPLOAD_CHARS)]] = Field(
        default_factory=list, max_length=chat_images.MAX_PER_MESSAGE
    )

    @model_validator(mode="after")
    def _says_something(self) -> "MessageCreate":
        if not self.content and not self.images:
            raise ValueError("a message needs text or an image")
        return self


class ChatSettingsUpdate(BaseModel):
    """The user's three settings; a missing or null value resets it to the default."""

    model_config = ConfigDict(extra="forbid")

    system_prompt: str | None = Field(None, max_length=4000)
    temperature: float | None = Field(None, ge=0, le=2)
    address: Literal["du", "sie"] | None = None
    memory_enabled: bool = True  # E2-02: the assistant keeps notes about the user
    # E3-04: the default quality level of the user's conversations (null = unchanged)
    quality: Quality | None = None
    # E3-04: the default of the per-conversation "Internet" switch (null = unchanged)
    internet: bool | None = None


def prompt_history(messages: list[Message]) -> list[dict[str, Any]]:
    """Where the prompt of a conversation changed: the first answer's hash, and every answer whose
    hash differs from the one before (a persona switch, a changed core entry, a different
    context size). Empty when no answer was stored with a hash."""
    out: list[dict[str, Any]] = []
    last: str | None = None
    for m in messages:
        if m.role != "assistant" or not m.prompt_hash or m.prompt_hash == last:
            continue
        out.append(
            {
                "message_id": m.id,
                "prompt_hash": m.prompt_hash,
                "persona_ref": m.persona_ref,
                "first": last is None,
                "at": _iso(m.created_at),
            }
        )
        last = m.prompt_hash
    return out


OPEN_FOR = timedelta(days=1)  # a conversation without activity this long counts as done


def is_open(c: Conversation, now: datetime | None = None) -> bool:
    """Open in Start: pinned, or active within the last day and not marked done since."""
    if c.pinned_at is not None:
        return True
    if c.updated_at is None:
        return False
    last = c.updated_at if c.updated_at.tzinfo else c.updated_at.replace(tzinfo=UTC)
    if last < (now or datetime.now(UTC)) - OPEN_FOR:
        return False
    return c.done_at is None or last > c.done_at


def conversation_view(c: Conversation, message_count: int | None = None) -> dict[str, Any]:
    view = {
        "id": str(c.id),
        "title": c.title,
        "model": c.model,
        "node": c.node,
        "quality": c.quality,
        "tool_scope": c.tool_scope,
        "persona_ref": c.persona_ref,
        "application": c.application,
        "channel": c.channel or "text",
        "context": c.context,
        "continues_id": str(c.continues_id) if c.continues_id else None,
        "created_at": _iso(c.created_at),
        "updated_at": _iso(c.updated_at),
        "pinned": c.pinned_at is not None,
        "done_at": _iso(c.done_at),
        "open": is_open(c),
    }
    if message_count is not None:
        view["message_count"] = message_count
    return view


# --- conversations ----------------------------------------------------------------------------


@router.get(
    "/conversations", response_model=list[ListedConversation], response_model_exclude_unset=True
)
async def list_conversations(
    request: Request,
    q: str | None = Query(None, max_length=200),
    channel: Literal["text", "voice"] | None = None,
    user: CurrentUser = Depends(api_user),
) -> list[dict[str, Any]]:
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        rows = await store.list_conversations(q, channel=channel)
        running = await store.running_conversations()
    return [{**conversation_view(c, n), "running": c.id in running} for c, n in rows]


@router.post(
    "/conversations",
    status_code=201,
    response_model=ConversationOut,
    response_model_exclude_unset=True,
)
async def create_conversation(
    body: ConversationCreate, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    async with services(request).sessionmaker() as db:
        if body.persona_ref is not None:
            await _visible_persona(db, user, body.persona_ref)
        context = conversation_context.clean(body.context.model_dump() if body.context else None)
        if context is not None and await screen_reads.context_marked(db, user.uuid, context):
            context[screen_reads.SCOPE_KEY] = True  # kept when the document is deleted (D131)
        # a conversation from the browser belongs to Chat unless it names a workspace; a program
        # with an API key that names none keeps no ceiling beyond the person's grants (D20)
        application = body.application or (None if user.via_key else DEFAULT_APPLICATION)
        if application == DEFAULT_APPLICATION:
            # a talk at a document of the Ablage belongs to the application that made it (its
            # rights, its place among the open chats), not to Start (2026-11-13)
            made_by = await conversation_context.document_application(db, user.uuid, context)
            if made_by:
                application = made_by
        conv = await ChatStore(db, user.uuid).create_conversation(
            body.title,
            body.model,
            body.node,
            body.tool_scope.model_dump() if body.tool_scope else None,
            str(body.persona_ref) if body.persona_ref else None,
            application,
            body.quality,
            context,
            body.channel,
        )
        await db.commit()
        return conversation_view(conv, 0)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetail,
    response_model_exclude_unset=True,
)
async def get_conversation(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        conv = await store.get_conversation(conversation_id)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        messages = await store.messages(conversation_id)
        hidden = services(request).runs.hidden(conversation_id)
        messages = [m for m in messages if m.id not in hidden]
        pictures = await chat_images.ChatImageStore(db, user.uuid).of_messages(
            [m.id for m in messages if m.role == "user"]
        )
        history = prompt_history(messages)
        persona = None
        if conv.persona_ref:
            try:
                found = await PersonaStore(db, user.uuid).get(uuid.UUID(conv.persona_ref))
            except ValueError:
                found = None
            if found is not None:
                persona = {
                    "id": str(found.id),
                    "name": found.name,
                    "key": found.key,
                    "version": found.version,
                    "status": found.status,
                }
        return {
            **conversation_view(conv, len(messages)),
            "running": any(m.status == "running" for m in messages),
            "persona": persona,
            "prompt_hash": history[0]["prompt_hash"] if history else None,
            "prompt_changes": history[1:],
            "messages": [message_view(m, pictures.get(m.id)) for m in messages],
        }


async def _card_language(request: Request, user: CurrentUser, language: str | None) -> str:
    """The language of a work card: the one the GUI shows, else the person's stored one."""
    if language in ("en", "de"):
        return language
    async with services(request).sessionmaker() as db:
        row = await db.get(User, user.uuid)
        return (row.language if row else None) or "en"


@router.get("/conversations/{conversation_id}/orders", response_model=list[WorkCard])
async def conversation_orders(
    conversation_id: uuid.UUID,
    request: Request,
    language: str | None = Query(None, pattern="^(en|de)$"),
    user: CurrentUser = Depends(api_user),
) -> list[dict[str, Any]]:
    """The work cards of a conversation (D112, issue #37): each task the secretary handed on in
    it, with the employee, the task, the state and the result summary through the filter."""
    async with services(request).sessionmaker() as db:
        if await ChatStore(db, user.uuid).get_conversation(conversation_id) is None:
            raise _http(404, "not_found", "unknown conversation")
    lang = await _card_language(request, user, language)
    s = services(request)
    return await secretary.cards(s.sessionmaker, user.uuid, conversation_id, lang, s.gateway)


@router.get("/conversations/{conversation_id}/akten", response_model=TurnFilings)
async def conversation_akten(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Which Akte each turn of the conversation belongs to (D138 step 5): the chips."""
    async with services(request).sessionmaker() as db:
        if await ChatStore(db, user.uuid).get_conversation(conversation_id) is None:
            raise _http(404, "not_found", "unknown conversation")
    filings = akten.TurnFilings(services(request).sessionmaker)
    return {
        "filings": await filings.of_conversation(user.uuid, conversation_id),
        "noted": await filings.noted(user.uuid, conversation_id),
    }


class FileBody(BaseModel):
    """The person files a turn: into an open Akte, or into none (``null``)."""

    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None


@router.put(
    "/conversations/{conversation_id}/akten/{message_id}",
    response_model=TurnFilingOut,
)
async def file_turn(
    conversation_id: uuid.UUID,
    message_id: int,
    body: FileBody,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """The person's click on a chip: file the turn here, confirm a suggestion, file it elsewhere
    or into none. A line in the Akte's Verlauf names the conversation and the message."""
    filings = akten.TurnFilings(services(request).sessionmaker)
    try:
        filed = await filings.file(
            user.uuid, conversation_id, message_id, body.project_id, by="person"
        )
    except ProjectError:
        raise _http(404, "not_found", "unknown message or Akte") from None
    if filed.get("state") == akten.FILED:
        # the running summary may already hold this turn: the digest drops it (D138 amends D100)
        services(request).digester.after_answer(user.uuid, conversation_id)
    return filed


async def _note(
    request: Request,
    user: CurrentUser,
    conversation_id: uuid.UUID,
    message_id: int,
    project_id: uuid.UUID,
    on: bool,
) -> None:
    filings = akten.TurnFilings(services(request).sessionmaker)
    try:
        await filings.note(user.uuid, conversation_id, message_id, project_id, on)
    except ProjectError:
        raise _http(404, "not_found", "unknown message or Akte") from None


@router.put(
    "/conversations/{conversation_id}/messages/{message_id}/noted/{project_id}", status_code=204
)
async def note_message(
    conversation_id: uuid.UUID,
    message_id: int,
    project_id: uuid.UUID,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> None:
    """The person has an Akte refer to this message, as evidence. The message itself belongs to no
    Akte: any number of them may refer to it."""
    await _note(request, user, conversation_id, message_id, project_id, True)


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}/noted/{project_id}", status_code=204
)
async def unnote_message(
    conversation_id: uuid.UUID,
    message_id: int,
    project_id: uuid.UUID,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> None:
    """The Akte no longer refers to this message; its Verlauf keeps both lines."""
    await _note(request, user, conversation_id, message_id, project_id, False)


@router.get("/akten/board", response_model=AktenBoard)
async def akten_board(request: Request, user: CurrentUser = Depends(api_user)) -> dict[str, Any]:
    """The Akten beside the conversation with Clipper (D138): new, in progress, waiting for you,
    done."""
    async with services(request).sessionmaker() as db:
        return await akten.board(db, user.uuid)


@router.post("/orders/{order_id}/direct", response_model=DirectTalk)
async def talk_to_employee_directly(
    order_id: uuid.UUID,
    request: Request,
    language: str | None = Query(None, pattern="^(en|de)$"),
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """The button "talk to … directly" on a work card (issue #37): the employee's own
    conversation with the task and the result, made on the first click and found again on the
    next. It is the person's own click and changes nothing outside the person's conversations."""
    lang = await _card_language(request, user, language)
    found = await secretary.talk_directly(services(request).sessionmaker, user.uuid, order_id, lang)
    if found is None:
        raise _http(404, "not_found", "unknown order")
    conversation_id, application = found
    return {"conversation_id": str(conversation_id), "application": application}


@router.post("/orders/{order_id}/retry", response_model=WorkCard)
async def retry_order(
    order_id: uuid.UUID,
    request: Request,
    language: str | None = Query(None, pattern="^(en|de)$"),
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """The button "try again" on a failed work card (D138, answer 9): the order's task starts
    anew and the order follows it. The person's own click; the task is the same reading task the
    secretary handed on, nothing is widened."""
    s = services(request)
    store = ProjectStore(s.sessionmaker, SYSTEM, s.settings.hub_timezone)
    service = MessageService(store, s.agents, s.proposals)
    try:
        reason = await secretary.retry_order(service, user.uuid, user.is_admin, order_id)
    except LookupError:
        raise _http(404, "not_found", "unknown order") from None
    if reason:
        raise _http(409, "not_retried", reason)
    lang = await _card_language(request, user, language)
    async with s.sessionmaker() as db:
        order = await secretary.OrderStore(db, user.uuid).get(order_id)
        conversation_id = order.conversation_id if order else None
    if conversation_id is not None:
        for card in await secretary.cards(
            s.sessionmaker, user.uuid, conversation_id, lang, s.gateway
        ):
            if card.get("id") == str(order_id):
                return card
    raise _http(404, "not_found", "unknown order")


@router.get(
    "/chat/images/{image_id}",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}, "description": "the picture"}},
)
async def get_chat_image(
    image_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> Response:
    """An image sent with a message (D125), only for its person (D20): another person's image is
    a 404, whatever its id."""
    async with services(request).sessionmaker() as db:
        image = await chat_images.ChatImageStore(db, user.uuid).get(image_id)
    if image is None:
        raise _http(404, "not_found", "unknown image")
    return Response(
        content=image.data, media_type=image.content_type, headers=chat_images.IMAGE_HEADERS
    )


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationOut,
    response_model_exclude_unset=True,
)
async def update_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdate,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    pinned, done = fields.pop("pinned", None), fields.pop("done", None)
    if "tool_scope" in fields:
        fields["tool_scope"] = body.tool_scope.model_dump() if body.tool_scope else None
    async with services(request).sessionmaker() as db:
        if fields.get("persona_ref") is not None:
            await _visible_persona(db, user, fields["persona_ref"])
        if "persona_ref" in fields and fields["persona_ref"] is not None:
            fields["persona_ref"] = str(fields["persona_ref"])
        store = ChatStore(db, user.uuid)
        conv = await store.update_conversation(conversation_id, **fields)
        if conv is not None and (pinned is not None or done is not None):
            conv = await store.set_state(conversation_id, pinned=pinned, done=done)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        await db.commit()
        return conversation_view(conv)


async def _visible_persona(db: AsyncSession, user: CurrentUser, persona_id: uuid.UUID) -> None:
    found = await PersonaStore(db, user.uuid).get(persona_id)
    if found is None or found.status != "active":
        raise _http(404, "not_found", "unknown persona")


@router.post("/conversations/{conversation_id}/messages/{message_id}/reference")
async def message_reference(
    conversation_id: uuid.UUID,
    message_id: int,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> dict[str, str]:
    """The reference of one message of the person's own chat: handing it to the development
    assistant lets it read how that answer was handled (``trace.read``), and nothing else of the
    history. Only the person can ask for it; a model cannot make one up."""
    try:
        ref = await services(request).trace.reference(user.uuid, conversation_id, message_id)
    except ToolError as exc:
        raise _http(exc.status, exc.code, exc.message) from exc
    return {"reference": ref, "short": f"{str(conversation_id)[:8]}:{message_id}"}


@router.get("/conversations/{conversation_id}/background")
async def conversation_background(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, str]:
    """What the hub still does in the background for this chat (``running``, ``waiting`` or
    ``idle``): the running summary and the second look. Writing never waits for it; the page
    shows a note while it is not ``idle``."""
    async with services(request).sessionmaker() as db:
        if await ChatStore(db, user.uuid).get_conversation(conversation_id) is None:
            raise _http(404, "not_found", "unknown conversation")
    return {"state": services(request).digester.work_state(conversation_id)}


@router.get("/conversations/{conversation_id}/segments", response_model=Segments)
async def conversation_segments(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """The archive of one continuous conversation: its segments, newest last, with the summary
    written for each closed one before the running summary existed; the last closed one shows
    the running summary of the chat (``null`` where there is none)."""
    settings = services(request).settings
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        conv = await store.get_conversation(conversation_id)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        messages = await store.messages(conversation_id)
        breaks = parse_breaks(conv.segment_breaks)
        stored = {
            r.first_message_id: r
            for r in await SegmentStore(db, user.uuid).for_conversation(conversation_id)
        }
        digest = await DigestStore(db, user.uuid).get(conversation_id)
    segs = split(messages, settings.segment_idle_seconds, breaks)
    return {
        "enabled": settings.main_thread_enabled,
        "idle_seconds": settings.segment_idle_seconds,
        "segments": [
            {
                "first_message_id": s.first_id,
                "last_message_id": s.last_id,
                "started_at": s.started_at.isoformat(),
                "ended_at": s.ended_at.isoformat(),
                "messages": s.count,
                "current": i == len(segs) - 1,
                "summary": stored[s.first_id].summary
                if s.first_id in stored
                else (digest.summary if digest is not None and i == len(segs) - 2 else None),
            }
            for i, s in enumerate(segs)
        ],
    }


class SectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force: bool = False  # "new section" asked by the user, whatever the idle time


@router.post(
    "/conversations/{conversation_id}/section",
    response_model=SectionStarted,
    response_model_exclude_unset=True,
)
async def next_section(
    conversation_id: uuid.UUID,
    body: SectionBody,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """Before the next message of the continuous conversation: the chat to write in. The same
    chat while it was used within ``segment_idle_seconds``; after a rest, or when the user asked
    for a new section, a new chat that continues it (same model, servers and persona) and
    starts from a hand-over. Nothing is deleted. ``created`` tells which of the two it is."""
    settings = services(request).settings
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        conv = await store.get_conversation(conversation_id)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        messages = [m for m in await store.messages(conversation_id) if m.kind != "progress"]
        last_at = messages[-1].created_at if messages else None
        if last_at is not None and last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=UTC)
        rested = last_at is not None and (
            (datetime.now(UTC) - last_at).total_seconds() >= settings.segment_idle_seconds
        )
        current = conversation_view(conv, len(messages))
        if not settings.main_thread_enabled or not messages or not (body.force or rested):
            return {"created": False, "conversation": current}
    # nothing to wait for: the new section starts from the running summary of the chat just left
    # (brought up to date after every answer) and the messages that summary does not cover yet
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        conv = await store.get_conversation(conversation_id)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        nxt = await store.continue_conversation(conv)
        await db.commit()
        view = conversation_view(nxt, 0)
    return {"created": True, "conversation": view}


THREAD_SECTIONS = 8  # sections of the continuous conversation shown above the current one


@router.get("/conversations/{conversation_id}/thread", response_model=Thread)
async def conversation_thread(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """The continuous conversation as the user sees it: the chats the open one continues, oldest
    first and the open one last, each with the summary the hub wrote when it was left (``null``
    while there is none). ``more``: older sections exist beyond the ones listed."""
    settings = services(request).settings
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        conv = await store.get_conversation(conversation_id)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        ids = await _chain_ids(store, conv)
        more = len(ids) > THREAD_SECTIONS
        sections: list[dict[str, Any]] = []
        for cid in [*reversed(ids[:THREAD_SECTIONS]), conv.id]:
            c = conv if cid == conv.id else await store.get_conversation(cid)
            if c is None:
                continue
            msgs = [m for m in await store.messages(cid) if m.kind != "progress"]
            summary = None
            if cid != conv.id and msgs:
                last = split(msgs, settings.segment_idle_seconds, parse_breaks(c.segment_breaks))[
                    -1
                ]
                rows = await SegmentStore(db, user.uuid).for_conversation(cid)
                summary = next(
                    (r.summary for r in rows if r.first_message_id == last.first_id), None
                )
                if summary is None:  # the running summary of that chat
                    digest = await DigestStore(db, user.uuid).get(cid)
                    summary = digest.summary if digest is not None else None
            sections.append(
                {
                    "id": str(cid),
                    "title": c.title,
                    "messages": len(msgs),
                    "started_at": _iso(msgs[0].created_at) if msgs else _iso(c.created_at),
                    "ended_at": _iso(msgs[-1].created_at) if msgs else _iso(c.created_at),
                    "summary": summary,
                    "current": cid == conv.id,
                }
            )
    return {
        "enabled": settings.main_thread_enabled,
        "idle_seconds": settings.segment_idle_seconds,
        "sections": sections,
        "more": more,
    }


@router.post(
    "/conversations/{conversation_id}/segments/break",
    response_model=SegmentBreak,
    response_model_exclude_unset=True,
)
async def new_segment(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """ "New section": the next message starts a new segment, as if the conversation had rested.
    Nothing is deleted; the section just closed is handed over like any other.
    Asked twice without a message in between it changes nothing (``created`` false)."""
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        conv = await store.get_conversation(conversation_id)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        breaks = parse_breaks(conv.segment_breaks)
        messages = [m for m in await store.messages(conversation_id) if m.kind != "progress"]
        last_at = messages[-1].created_at if messages else None
        if last_at is not None and last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=UTC)
        pending = not messages or (breaks and last_at is not None and breaks[-1] >= last_at)
        if pending:
            return {"created": False}
        breaks.append(datetime.now(UTC))
        conv.segment_breaks = [b.isoformat() for b in breaks[-SEGMENT_BREAKS_KEPT:]]
        await db.commit()
    return {"created": True, "enabled": services(request).settings.main_thread_enabled}


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/feedback",
    response_model=MessageOut,
    response_model_exclude_unset=True,
)
async def message_feedback(
    conversation_id: uuid.UUID,
    message_id: int,
    body: MessageFeedback,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """ "Helped" / "did not fit" for one answer — the count per persona is the user's own."""
    value = {"helped": 1, "unfit": -1, None: None}[body.verdict]
    async with services(request).sessionmaker() as db:
        msg = await ChatStore(db, user.uuid).set_feedback(conversation_id, message_id, value)
        if msg is None:
            raise _http(404, "not_found", "unknown message")
        await db.commit()
        return message_view(msg)


@router.get("/chat/prompt-snapshots/{digest}", response_model=PromptSnapshot)
async def get_prompt_snapshot(
    digest: str, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """The system prompt as it was sent (read-only). Only the user's own (D20): a hash another
    user has is "not found" here."""
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise _http(404, "not_found", "unknown prompt")
    async with services(request).sessionmaker() as db:
        snap = await ChatStore(db, user.uuid).get_snapshot(digest)
        if snap is None:
            raise _http(404, "not_found", "unknown prompt")
        persona = None
        if snap.persona_ref:
            try:
                pid = uuid.UUID(snap.persona_ref.split("@")[0])
                found = await PersonaStore(db, user.uuid).get(pid)
                persona = {"id": str(pid), "name": found.name if found else None}
            except ValueError:
                persona = None
        return {
            "hash": snap.hash,
            "text": snap.text,
            "persona_ref": snap.persona_ref,
            "persona": persona,
            "core_version": snap.core_version,
            "created_at": _iso(snap.created_at),
        }


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> None:
    async with services(request).sessionmaker() as db:
        if not await ChatStore(db, user.uuid).delete_conversation(conversation_id):
            raise _http(404, "not_found", "unknown conversation")
        await db.commit()


# --- models and settings ------------------------------------------------------------------


@router.get("/chat/models", response_model=list[ChatModel])
async def chat_models(request: Request, _user: CurrentUser = Depends(api_user)) -> list[Any]:
    """Models the picker offers: those on connected nodes that allow gateway requests."""
    return await services(request).gateway.list_models()


@router.get("/chat/tools", response_model=ToolsOverview)
async def chat_tools_overview(
    request: Request,
    application: str | None = Query(None, max_length=40),
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """What the user could let the assistant use in a conversation: the nodes and tool groups of
    the capabilities they may run (their grants, D20) — the choice never goes beyond this. With
    ``application``: only what that application allows (its ceiling, app_scope.py)."""
    available = await services(request).agents.tools.available(Caller.of(user, "agent"))
    limit: dict[str, Any] | None = None
    if application is not None:
        async with services(request).sessionmaker() as db:
            limit = await app_scope.ceiling(db, user, application)
        allowed = set(app_scope.groups_within(list(tool_groups.KEYS), limit))
        available = [
            t
            for t in available
            if (tool_groups.group_of(t["capability"]) == tool_groups.WEB)
            or tool_groups.group_of(t["capability"]) in allowed
        ]
        if not app_scope.internet_allowed(limit):
            available = [
                t for t in available if tool_groups.group_of(t["capability"]) != tool_groups.WEB
            ]
    nodes: dict[str, dict[str, list[str]]] = {}
    sources: dict[str, set[str]] = {}  # group -> "node" | "hub": where its tools run
    for t in available:
        group = tool_groups.group_of(t["capability"])
        if group is None or group == tool_groups.WEB:
            continue
        own = t["node"] in (
            INVENTORY_NODE,
            TOPCOAT_NODE,
            GITHUB_NODE,
            KNOWLEDGE_NODE,
            IDENTITY_NODE,
            MODELS_NODE,
        ) or tool_groups.is_github(t)  # the GitHub plug-in node stands in for the hub's view
        sources.setdefault(group, set()).add("hub" if own else "node")
        if own:  # the hub's own view, not a server to pick
            continue
        nodes.setdefault(t["node"], {}).setdefault(group, []).append(t["capability"])
    # machines without tools (a model node) belong in the picture too: the user sees them, and the
    # panel says plainly that there is nothing the assistant could do on them. Admins only (they
    # see every machine anyway); the web node is the internet switch, not a server.
    known: dict[str, str] = {}
    if user.is_admin and limit is None:  # machines without tools: not in an application's list
        async with services(request).sessionmaker() as db:
            known = {n: s for n, s in (await db.execute(select(Node.name, Node.state))).all()}
        with_tools = {t["node"] for t in available}
        for name in known:
            if name not in with_tools:
                nodes.setdefault(name, {})
    keys = [k for k in tool_groups.present(available) if k != tool_groups.WEB]
    labels = dict(zip(tool_groups.KEYS, [lbl for _, lbl, _ in tool_groups.GROUPS], strict=True))
    return {
        "groups": [
            {"key": k, "label": labels[k], "via": "+".join(sorted(sources.get(k, {"node"})))}
            for k in keys
        ],
        "nodes": [
            {
                "name": n,
                "groups": [k for k in tool_groups.KEYS if k in g],
                "state": known.get(n),
                # what exactly the assistant can call on this server, per group
                "capabilities": {k: sorted(g[k]) for k in tool_groups.KEYS if k in g},
            }
            for n, g in sorted(nodes.items())
        ],
        # the internet: web search / page reading come from one node the hub picks, whatever
        # servers are chosen; null when no node offers them to this user
        "internet": {"node": tool_groups.pick_web_node(available)},
    }


@router.get("/chat/settings", response_model=ChatSettings)
async def get_chat_settings(request: Request, user: CurrentUser = Depends(api_user)) -> Any:
    async with services(request).sessionmaker() as db:
        return await _defaults(db, request, ChatStore(db, user.uuid))


@router.put("/chat/settings", response_model=ChatSettings)
async def put_chat_settings(
    body: ChatSettingsUpdate, request: Request, user: CurrentUser = Depends(api_user)
) -> Any:
    if prompt := (body.system_prompt or "").strip():
        try:  # a text that looks like a secret is refused before anything of it is stored
            clean_components({"free_text": prompt})
        except PersonaError as exc:
            raise _http(exc.status, exc.code, exc.message) from exc
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        await store.set_settings(
            body.system_prompt,
            body.temperature,
            body.address,
            body.memory_enabled,
            body.quality,
            body.internet,
        )
        await db.commit()
    # the notes that mirror the system prompt and the form of address follow (E3-06)
    try:
        await services(request).core.sync_settings(user.uuid, body.system_prompt, body.address)
    except PersonaError as exc:
        raise _http(exc.status, exc.code, exc.message) from exc
    async with services(request).sessionmaker() as db:
        return await _defaults(db, request, ChatStore(db, user.uuid))


async def _stream_turn(
    request: Request,
    user: CurrentUser,
    conversation_id: uuid.UUID,
    content: str | None,
    *,
    continue_last: bool = False,
    tools: str = "auto",
    images: list[chat_images.Encoded] | None = None,
) -> Any:
    turn = await turn_prep.prepare(
        request, user, conversation_id, content, continue_last=continue_last, images=images
    )
    # The answer is made by a task of the hub from here on, the preparation included (E3-07): a
    # reader that goes away — or presses stop while the model still reads the prompt — changes
    # nothing about it. Before the first byte a failure is still an HTTP error, as it always was.
    outcome: asyncio.Future[Response | None] = asyncio.get_running_loop().create_future()
    run = await _launch(request, user, turn, pipeline.pipeline(request, user, turn, tools, outcome))
    failed = await asyncio.shield(outcome)
    if failed is not None:
        await _until_settled(run)
        return failed
    return _sse_response(run.subscribe(0))


SETTLE_WAIT_SECONDS = 5.0


async def _until_settled(run: AnswerRun) -> None:
    """A run that failed before its first byte ends right after it says so; its placeholder
    message is removed only when it is settled. Wait for that, so that whoever got the error and
    reads the conversation (or tries again) finds only what was kept (#107). Waiting never
    cancels the run."""
    if run.task is not None:
        await asyncio.wait({run.task}, timeout=SETTLE_WAIT_SECONDS)


async def voice_turn(
    app: Any,
    user: CurrentUser,
    conversation_id: uuid.UUID,
    content: str,
    *,
    note: str = "",
    tools: str = "auto",
) -> AsyncIterator[tuple[str, Any]]:
    """A spoken utterance of the live voice answered by the agent of the chat (D127, #253): it is
    the person's message, answered with the tools and rules of a typed one and stored the same way.
    ``note``: what the model is told with it (voice_cascade.note); ``tools``: as in a typed message.
    Yields ``("run", message id)``, ``("delta", text)``, ``("discard", "")``,
    ``("report", message)`` for a report card,
    ``("order", "")`` for a prepared order that waits for a click,
    ``("error", why)`` and at last ``("done", the stored answer)``."""
    request: Any = SimpleNamespace(app=app)
    try:
        turn = await turn_prep.prepare(request, user, conversation_id, content, spoken=True)
    except HTTPException as exc:
        detail = exc.detail
        yield "error", str(detail.get("message") if isinstance(detail, dict) else detail)
        return
    turn.voice_note, turn.voice_quick = note, tools == "off"
    told: dict[str, Any] = {}  # an answer the hub wrote at once comes whole, without a delta
    outcome: asyncio.Future[Response | None] = asyncio.get_running_loop().create_future()
    run = await _launch(request, user, turn, pipeline.pipeline(request, user, turn, tools, outcome))
    yield "run", run.message_id
    failed = await asyncio.shield(outcome)
    if failed is not None:
        await _until_settled(run)
        yield "error", f"the answer could not start ({failed.status_code})"
        return
    services_of(app).bus.publish(
        "chat_message",
        {"conversation_id": str(conversation_id), "message_id": run.message_id, "_user": user.id},
    )
    async for chunk in run.subscribe(0):
        event = chunk.split("\n", 1)[1] if chunk.startswith("id: ") else chunk
        if event.startswith("event: delta\n") or event.startswith("event: discard\n"):
            kind, text = _delta_of(event)
            if kind:
                yield kind, text
        elif event.startswith("event: order\n"):
            yield "order", ""  # a prepared order waits for the person's click (D142)
        elif event.startswith("event: done\n"):
            with contextlib.suppress(IndexError, ValueError):
                data = json.loads(event.split("data: ", 1)[1].split("\n", 1)[0])
                told = data.get("message") or {}
        elif event.startswith("event: report\n") or event.startswith("event: error\n"):
            try:
                data = json.loads(event.split("data: ", 1)[1].split("\n", 1)[0])
            except (IndexError, ValueError):
                continue
            if event.startswith("event: report\n"):
                yield "report", data.get("message") or {}
            else:
                yield "error", str(data.get("message") or data.get("code") or "error")
    yield "done", run.final_message or told


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _sse_response(body: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(body, media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/conversations/{conversation_id}/messages", response_class=EventStream)
async def send_message(
    conversation_id: uuid.UUID,
    body: MessageCreate,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> Any:
    """Add the user's message and stream the answer (``text/event-stream``). Its images are
    re-encoded first (D125): one that is not a picture refuses the message, nothing is stored."""
    try:
        images = [
            await asyncio.to_thread(chat_images.reencode, chat_images.decode_upload(i))
            for i in body.images
        ]
    except chat_images.ImageError as exc:
        return _error(422, exc.code, exc.message)
    return await _stream_turn(
        request, user, conversation_id, body.content, tools=body.tools, images=images
    )


@router.post("/conversations/{conversation_id}/regenerate", response_class=EventStream)
async def regenerate(
    conversation_id: uuid.UUID,
    request: Request,
    tools: Literal["auto", "on", "off"] = Query("auto"),
    user: CurrentUser = Depends(api_user),
) -> Any:
    """Replace the last answer with a new one (or answer a message that got no answer)."""
    return await _stream_turn(request, user, conversation_id, None, tools=tools)


@router.post("/conversations/{conversation_id}/continue", response_class=EventStream)
async def continue_answer(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> Any:
    """Continue the last answer if it was cut off (status ``truncated``); the new text is
    appended to that message."""
    return await _stream_turn(request, user, conversation_id, None, continue_last=True)


# --- answers that outlive the connection (E3-07) -------------------------------------------


@router.get("/chat/messages/{message_id}/stream", response_class=EventStream)
async def attach_to_answer(
    message_id: int,
    request: Request,
    offset: int = Query(0, ge=0),
    user: CurrentUser = Depends(api_user),
) -> Any:
    """Follow an answer from the event ``offset`` on (the same events, numbered, that the request
    which started it got): the rest of a running answer, or — when the run is over and gone, or the
    hub restarted — one ``snapshot`` event with the stored message. Only the user's own."""
    run = services(request).runs.live(message_id)
    if run is not None and run.user_id == user.uuid:
        return _sse_response(run.subscribe(offset))
    async with services(request).sessionmaker() as db:
        row = await db.scalar(
            select(Message).where(Message.id == message_id, Message.user_id == user.uuid)
        )
        if row is None or row.role != "assistant":
            raise _http(404, "not_found", "unknown answer")
        view = message_view(row)
        conversation_id = str(row.conversation_id)

    async def snapshot() -> AsyncIterator[str]:
        yield chat.sse("snapshot", {"conversation_id": conversation_id, "message": view})

    return _sse_response(snapshot())


@router.post(
    "/chat/messages/{message_id}/stop", response_model=MessageOut, response_model_exclude_unset=True
)
async def stop_answer(
    message_id: int, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Stop a running answer for real (closing the page does not): the text so far is kept as
    the answer, status ``stopped``. ``409 not_running`` if it is over already."""
    stopped = await services(request).runs.stop(user.uuid, message_id)
    async with services(request).sessionmaker() as db:
        row = await db.scalar(
            select(Message).where(Message.id == message_id, Message.user_id == user.uuid)
        )
        if row is None or row.role != "assistant":
            raise _http(404, "not_found", "unknown answer")
        if not stopped:
            raise _http(409, "not_running", "this answer is not being generated any more")
        return message_view(row)


class SteerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)


class PauseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paused: bool


def _steerable(request: Request, user: CurrentUser, message_id: int) -> AnswerRun:
    """The running answer of this user whose check can be steered, else a clear error."""
    run = services(request).runs.live(message_id)
    if run is None or run.user_id != user.uuid or run.finished:
        raise _http(409, "not_running", "this answer is not being generated any more")
    if run.agent_task_id is None:
        raise _http(409, "no_check", "no server check is running for this answer")
    return run


@router.post("/chat/messages/{message_id}/steer", response_model=Steered)
async def steer_check(
    message_id: int, body: SteerBody, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """A note from the person to the check that runs for this answer: it reads it before its next
    turn (E7-01). The check keeps its rights, tools and limits; the note is text, nothing else."""
    run = _steerable(request, user, message_id)
    assert run.agent_task_id is not None  # noqa: S101  (checked by _steerable)
    try:
        note = services(request).steering.push(run.agent_task_id, body.text)
    except SteeringError as exc:
        raise _http(409 if exc.code == "too_many" else 422, exc.code, str(exc)) from exc
    _, chunk = run.turn.activity.add("steer", status="info", detail=note)
    if chunk:
        run.publish(chunk)
    return {"queued": True, "text": note}


@router.post("/chat/messages/{message_id}/pause", response_model=Paused)
async def pause_check(
    message_id: int, body: PauseBody, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Hold the check of this answer before its next turn, or let it go on (E7-01). A pause does
    not use up its time budget; one nobody ends is ended after a quarter of an hour."""
    run = _steerable(request, user, message_id)
    assert run.agent_task_id is not None  # noqa: S101
    board = services(request).steering
    if body.paused:
        board.pause(run.agent_task_id)
    else:
        board.resume(run.agent_task_id)
    _, chunk = run.turn.activity.add(
        "steer", status="info", data={"event": "pause" if body.paused else "resume"}
    )
    if chunk:
        run.publish(chunk)
    return {"paused": body.paused}


@router.post("/conversations/{conversation_id}/stop", response_model=Stopped)
async def stop_conversation_answer(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Stop the answer that is being generated in this conversation — for a reader that does not
    know the message yet (the model is still reading the prompt). ``409 not_running`` if there is
    none."""
    if not await services(request).runs.stop_conversation(user.uuid, conversation_id):
        raise _http(409, "not_running", "no answer is being generated in this conversation")
    return {"stopped": True}


class ResearchInChat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # what the button shows; the hub does not take it (S6): the question is the one the offer
    # stored, written from the person's own message when the chat made the offer
    question: str | None = Field(default=None, max_length=2000)
    # the message that offered it: marked as taken, so its button does not start a second one;
    # without it the newest offer of the conversation that was not taken yet
    offer_message_id: int | None = None


async def _open_offer(
    store: ChatStore, conversation_id: uuid.UUID, message_id: int | None
) -> tuple[Message | None, str]:
    """The offer a click starts, and why there is none: ``no_offer`` or ``offer_taken``."""
    rows = await store.db.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.user_id == store.user_id,
            Message.role == "assistant",
            *([Message.id == message_id] if message_id is not None else []),
        )
        .order_by(Message.id.desc())
        # two clicks at once: the second waits here until the first has claimed the offer
        .with_for_update()
    )
    taken = False
    for row in rows:
        offer = (row.report or {}).get("research_offer")
        if not isinstance(offer, dict) or not str(offer.get("question") or "").strip():
            continue
        if offer.get("started"):
            taken = True
            if message_id is None:
                continue
            return None, "offer_taken"
        return row, ""
    return None, "offer_taken" if taken else "no_offer"


@router.post(
    "/conversations/{conversation_id}/research",
    status_code=202,
    response_model=MessageOut,
    response_model_exclude_unset=True,
)
async def start_research_in_chat(
    conversation_id: uuid.UUID,
    body: ResearchInChat,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> Any:
    """The person clicked "Als Recherche starten": the research runs as a job of its own, its
    progress is written into a message of this conversation and its end brings the chat's summary
    (the same as a thorough research the chat starts itself, ``_research_start_events``)."""
    state = services(request)
    await may_research(request, user)
    async with state.sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        if await store.get_conversation(conversation_id) is None:
            return _error(404, "not_found", "no such conversation")
        offer, why = await _open_offer(store, conversation_id, body.offer_message_id)
        if offer is None:
            if why == "offer_taken":
                return _error(409, why, "this offer was started already")
            return _error(404, why, "no research offer in this conversation")
        # the question the offer stored (the person's own message), not the client's copy (S6)
        stored = (offer.report or {})["research_offer"]
        question = str(stored["question"]).strip()[:2000]
        # a question the live voice heard is not what the person wrote (D127): no URL of it is
        # fetched without a search hit
        spoken = {"spoken": True} if stored.get("spoken") else {}
        marked = await screen_reads.conversation_marked(db, user.uuid, conversation_id)
        # claimed before the run starts, so a second click gets 409 instead of a second run
        await store.update_message(
            conversation_id,
            offer.id,
            report={"research_offer": {"question": question, **spoken, "started": "starting"}},
        )
        await db.commit()

    async def store_line(text: str) -> dict[str, Any]:
        async with state.sessionmaker() as db:
            msg = await ChatStore(db, user.uuid).add_message(
                conversation_id, "assistant", text, status="running"
            )
            await db.commit()
            await db.refresh(msg)
            return message_view(msg)

    try:
        run_id, view = await start_research_job(
            request.app,
            user,
            conversation_id,
            question,
            # the person's own words, as the hub stored them
            person_text="" if spoken else question,
            screen_read=marked,
            language=hub_language("", question),
            store_line=store_line,
        )
    except BlockError as exc:
        async with state.sessionmaker() as db:  # the offer stays open for another click
            await ChatStore(db, user.uuid).update_message(
                conversation_id,
                offer.id,
                report={"research_offer": {"question": question, **spoken}},
            )
            await db.commit()
        return _error(exc.status, exc.code, exc.message)
    async with state.sessionmaker() as db:
        await ChatStore(db, user.uuid).update_message(
            conversation_id,
            offer.id,
            report={"research_offer": {"question": question, **spoken, "started": str(run_id)}},
        )
        await db.commit()
    return view
