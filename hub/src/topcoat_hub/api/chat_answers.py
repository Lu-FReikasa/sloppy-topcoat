"""The typed answers of the chat routes in ``api/chat.py``: conversations, messages, sections, work
cards, the model picker, the tool overview and the chat settings.

A message carries ``images`` only when pictures were sent with it, and a conversation carries
``message_count`` only where the route counted them: both are optional and those routes answer with
``response_model_exclude_unset``. Stored JSON (a conversation's tool scope and context, a message's
verification, memory references, report and activity) stays loose. The routes that stream an
answer (send, regenerate, continue, attach) answer server-sent events, not JSON."""

from typing import Any, Literal

from topcoat_hub.api.answers import Answer


class ConversationOut(Answer):
    id: str
    title: str
    model: str | None
    node: str | None
    quality: str | None
    tool_scope: dict[str, Any] | None
    persona_ref: str | None
    application: str | None
    channel: str
    context: dict[str, Any] | None
    continues_id: str | None
    created_at: str | None
    updated_at: str | None
    pinned: bool
    done_at: str | None
    open: bool
    message_count: int | None = None


class ListedConversation(ConversationOut):
    running: bool


class ImageRef(Answer):
    id: str
    width: int
    height: int


class MessageOut(Answer):
    """A stored message (``chat_engine.common.message_view``)."""

    id: int
    role: str
    content: str
    model: str | None
    node: str | None
    fallback_from: str | None
    status: str
    error: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    first_token_ms: int | None
    duration_ms: int | None
    context_trimmed: int
    verification: dict[str, Any] | None
    memory_refs: list[Any]
    agent_task_id: str | None
    prompt_hash: str | None
    persona_ref: str | None
    kind: str
    screen_read: bool
    origin: str | None
    report: dict[str, Any] | None
    activity: list[Any]
    feedback: str | None
    created_at: str | None
    day: str | None
    day_number: int | None
    images: list[ImageRef] | None = None


class PersonaShown(Answer):
    id: str
    name: str
    key: str | None
    version: int
    status: str


class PromptChange(Answer):
    message_id: int
    prompt_hash: str
    persona_ref: str | None
    first: bool
    at: str | None


class ConversationDetail(ConversationOut):
    running: bool
    persona: PersonaShown | None
    prompt_hash: str | None
    prompt_changes: list[PromptChange]
    messages: list[MessageOut]


class WorkStep(Answer):
    """What an order at work is doing right now (``order_steps.py``)."""

    code: Literal["queued", "waking", "loading", "reading", "writing", "working"]
    node: str | None


class WorkCard(Answer):
    """A task the secretary handed on in this conversation (``secretary._card``)."""

    id: str
    employee: str
    employee_title: str
    topic: str
    status: str
    report_when_done: bool
    created_at: str | None
    chat_message_id: int | None
    summary: str | None
    withheld: list[str]
    direct_conversation_id: str | None
    # the task whose folder release card stands on the work card (D137), or none
    release_for: str | None = None
    # one of that task's cards still waits for the person's click
    awaits_click: bool = False
    # the step of an order at work, or none
    step: WorkStep | None = None


class DirectTalk(Answer):
    conversation_id: str
    application: str


class Segment(Answer):
    first_message_id: int
    last_message_id: int
    started_at: str
    ended_at: str
    messages: int
    current: bool
    summary: str | None


class Segments(Answer):
    enabled: bool
    idle_seconds: float
    segments: list[Segment]


class SectionStarted(Answer):
    created: bool
    conversation: ConversationOut


class Section(Answer):
    id: str
    title: str
    messages: int
    started_at: str | None
    ended_at: str | None
    summary: str | None
    current: bool


class Thread(Answer):
    enabled: bool
    idle_seconds: float
    sections: list[Section]
    more: bool


class SegmentBreak(Answer):
    created: bool
    enabled: bool | None = None


class SnapshotPersona(Answer):
    id: str
    name: str | None


class PromptSnapshot(Answer):
    hash: str
    text: str
    persona_ref: str | None
    persona: SnapshotPersona | None
    core_version: str | None
    created_at: str | None


class ModelNode(Answer):
    node: str
    loaded: bool
    state: str


class ModelPlaces(Answer):
    nodes: list[ModelNode]


class ChatModel(Answer):
    """A model of the picker, OpenAI ``/v1/models`` style plus where it runs."""

    id: str
    object: str
    created: int
    owned_by: str
    topcoat: ModelPlaces


class ToolGroup(Answer):
    key: str
    label: str
    via: str


class ToolNode(Answer):
    name: str
    groups: list[str]
    state: str | None
    capabilities: dict[str, list[str]]


class InternetNode(Answer):
    node: str | None


class ToolsOverview(Answer):
    groups: list[ToolGroup]
    nodes: list[ToolNode]
    internet: InternetNode


class UserChatSettings(Answer):
    system_prompt: str | None
    temperature: float | None
    address: str
    memory_enabled: bool
    quality: str
    internet: bool
    persona_id: str | None


class HubChatSettings(Answer):
    effort_families: list[str]


class ChatSettings(Answer):
    user: UserChatSettings
    hub: HubChatSettings
    effective_model: str


class Steered(Answer):
    queued: bool
    text: str


class Paused(Answer):
    paused: bool


class Stopped(Answer):
    stopped: bool


class TurnFilingOut(Answer):
    """Which Akte one turn of the conversation with Clipper belongs to (D138 step 5)."""

    message_id: int
    state: str  # filed | suggested | proposed | none
    by: str  # routing | person
    project_id: str | None
    title: str | None
    ablage: str | None
    change_set_id: str | None


class NotedIn(Answer):
    """A message that an Akte refers to; one message may stand in several."""

    message_id: int
    project_id: str
    title: str
    ablage: str | None


class TurnFilings(Answer):
    filings: list[TurnFilingOut]
    noted: list[NotedIn]


class BoardCard(Answer):
    id: str | None  # None: a new Akte whose create card waits
    title: str
    ablage: str | None
    change_set_id: str | None


class AktenBoard(Answer):
    """The Akten beside the conversation (D138): new, in progress, waiting for you, done; and the
    Ablagen (``areas``), which a turn can be filed in as well."""

    areas: list[BoardCard]
    new: list[BoardCard]
    working: list[BoardCard]
    waiting: list[BoardCard]
    done: list[BoardCard]
