"""One answer's turn (issue #205, step 2): :class:`Turn`, everything the answer needs, and
:func:`prepare`, which stores the person's message and reads that in one short transaction."""

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request

from topcoat_hub import (
    app_scope,
    causes,
    chat,
    chat_images,
    chat_policy,
    chat_tools,
    node_policy,
    origin_marks,
    quality,
    tool_groups,
    waiting_cards,
)
from topcoat_hub.activity import ActivityLog
from topcoat_hub.auth import CurrentUser
from topcoat_hub.chat_engine.common import (
    _chain_ids,
    _defaults,
    _http,
    history_pairs,
    message_view,
    task_pairs,
)
from topcoat_hub.chat_store import ChatStore, title_from
from topcoat_hub.models import DOSSIER_KIND, VOICE_ORIGIN, Message, User
from topcoat_hub.segments import parse_breaks
from topcoat_hub.services import services

SEGMENT_BLOCK_TOKENS = 600  # at most this much goes to hand-over and recalled segments


@dataclass
class Turn:
    """Everything one answer needs, read in one short transaction."""

    conversation_id: uuid.UUID
    requested: str  # model or model@node for the gateway
    model: str
    history: list[tuple[str, str]]  # stored messages; a continued answer is the last one
    user_prompt: str | None
    address: str
    capabilities: chat.Capabilities
    memory_enabled: bool
    temperature: float | None
    new_user_message: dict[str, Any] | None
    started: float  # monotonic time of the request, for first-token and total time
    continues: Message | None = None  # the truncated answer being continued
    # Notes the previous answer used (its ``memory_refs``): given again for a follow-up such
    # as "Wie sicher bist du dir?".
    last_refs: tuple[uuid.UUID, ...] = ()
    # an earlier answer of this conversation already asked about an outdated note (E3-05: at most
    # one such question per conversation)
    care_asked: bool = False
    # The question mentions the machine world without clearly asking about the user's own: it is
    # answered plainly and the browser offers a check (``meta.check_offer``).
    check_offer: bool = False
    # the answer of a check as the model wrote it, with the marks ("[live E1, E2]") the person does
    # not see: the hub's own checks of the answer read them (answer_guard, citation_check), and
    # what they say is listed under it (origin_marks)
    written: str = ""
    # the results of the check by their reference, as that list names them
    sources: dict[str, origin_marks.Source] = field(default_factory=dict)
    # a server check ran in this turn: its findings back what the answer says (answer_guard)
    checked: bool = False
    # what that check read, for the causes its answer names (causes.py); None without a check
    cause_sources: causes.Sources | None = None
    # the cards of this conversation (waiting_cards.py), read when the answer is there, and whether
    # the check of this turn saved a change at once under a scope (D150)
    cards: waiting_cards.Cards = waiting_cards.NONE
    saved: bool = False
    # The model is offered ``look_at_my_systems`` in this turn and decides itself (E3-04); the
    # groups of tools it would look at (labels for the function's description).
    decide: bool = False
    decide_groups: tuple[str, ...] = ()
    # the machines and group keys the fixed fields may name, and the tools the scope offers
    # (pruefauftrag T3.1/T3.2); empty when the model is offered the old one-field function
    decide_targets: tuple[str, ...] = ()
    decide_keys: tuple[str, ...] = ()
    decide_available: tuple[dict[str, Any], ...] = ()
    # the programs the model may propose a hand-over to (``hand_over``): (key, what it can do)
    handover_targets: tuple[tuple[str, str], ...] = ()
    # the conversation belongs to a program of the desktop (not one a program opened by the API)
    in_program: bool = False
    # the nodes / tool groups the user allowed in this conversation and the internet switch (E3-04),
    # settled with the user's default: always a dict, ``internet`` always set
    scope: dict[str, Any] | None = None
    internet: bool = True
    # the node the web search of this answer comes from (the hub's pick; None = no node offers it)
    internet_node: str | None = None
    # quality level of this answer (E3-04, quality.py)
    quality: str = "balanced"
    # the chat policy at this answer's effort (the setting, chat_policy.py)
    policy: chat_policy.ChatPolicy = chat_policy.DEFAULT
    second_look: bool = False
    # the persona and core stamp the system prompt of this answer was built from (E3-06, 11a)
    persona_ref: str | None = None
    core_stamp: str | None = None
    # the message the answer is written into (a placeholder with status "running", or the
    # truncated one that is continued); set when the run starts (E3-07)
    message_id: int | None = None
    # the hub is going down: a cut answer is "interrupted", not "stopped"
    interrupted: bool = False
    # E3-07 D3: the id the run is registered under (the placeholder), and the language of the user
    # (the hub's own sentences, such as the confirmation bubble, are written in it)
    run_key: int | None = None
    empty_answer: bool = False  # the model finished without a word: nothing was stored (B-A)
    language: str = "en"
    # the language the person chose, None when they never did: "en" above is then no wish of theirs
    # (their page follows the browser, which the hub cannot see)
    chosen_language: str | None = None
    # hand-over of the last closed segment and recalled older ones (continuous conversation)
    segment_block: str = ""
    # the answer list put another node first than usual (model_resolver.py): who it replaces
    chain_from: str | None = None
    chain_state: str | None = None
    # the person (or the picker's memory of their last choice) named the model or the node
    picked: bool = False
    # the node(s) the person pinned this conversation to (``conversation.node``): every run this
    # answer starts (its second look, a revision, a hand-over to the queue or to a worker) keeps
    # the pin or is refused with it as the reason; the row of the application still wins
    pin: str | None = None
    # ``model@pin`` as the person pinned it, kept when the answer itself goes to a stand-in of the
    # row (D85, ``pipeline.reserve`` swaps ``requested``): the runs this answer starts use this,
    # not the stand-in (None without a pin)
    pinned: str | None = None
    # the node chosen before the prompt is built (SCH-03 step 2)
    placement: Any = None
    # the application (workspace) of the conversation: the notes this answer may use
    application: str = "chat"
    # the row of the table of applications that chooses the model and node of this answer: the
    # application's, or ``voice`` for a spoken one when that row decides (node_policy.spoken_row);
    # empty: the application's
    row: str = ""
    # E7-01 (D56): what the hub does for this answer, in order; streamed as ``activity``
    # events and stored with the answer
    activity: ActivityLog = field(default_factory=ActivityLog)
    # the hub started this answer (a finding of the second look), the user did not ask for it
    from_hub: bool = False
    # a thorough research started as a job: its watcher writes the progress and the end, so the
    # run must not settle the message (it would show "error" in between)
    research_job: bool = False
    # a regenerate: the answer rows it replaces; they are deleted only once a message of the new
    # answer is stored (replace_old_answer), so a refusal (no node, queue full) or a stop before the
    # first word leaves the old answer (C1, #1051). Until then the conversation hides them
    # (AnswerRuns.hidden) and what this turn reads of it ends before them (``before``)
    replaces: list[int] = field(default_factory=list)
    replaced: bool = False  # they are deleted
    # the person asks for a one-off folder release card (D137): the check proposes it
    release_asked: bool = False
    # the folders the person released by a card click in this conversation that no check has read
    # yet (D137): this turn reads them again instead of answering from the history
    released: tuple[dict[str, Any], ...] = ()
    # the question a "ja bitte" accepted (the offer first, the request before it as context)
    accepted_question: str = ""
    # a "ja bitte" to an offer to explain: answered without a check, told what the yes agreed to
    accepted_hint: str = ""
    # the routing decision: the answer needs a look at what is stored here (secretary.Route.looks)
    looks: bool = False
    # where the conversation was started (a desktop window, conversation_context.py)
    context: dict[str, Any] | None = None
    # the state-changing actions this user may have proposed in this conversation's scope
    # (ToolService.proposable_tools): an offer to change something stays only if one does it (#223)
    actions: tuple[dict[str, Any], ...] = ()
    # the conversation as a check's task reads it (task_pairs): answers without report cards
    task_history: list[tuple[str, str]] = field(default_factory=list)
    # what the person wrote themselves in it (chat_tools.person_text): the URLs a check may fetch
    # without a search hit; not the answers, not a hand-over's dossier, not the hub's own note
    person_text: str = ""
    # the message answered was heard by the live voice, not typed (D127): its words are not the
    # person's written words, so an offer made of them carries that on
    spoken: bool = False
    # what the model is told with a spoken message (voice_cascade.note): it goes last, so the prompt
    # before it stays the same from turn to turn
    voice_note: str = ""
    voice_quick: bool = False  # a greeting or thanks: answered without a look at the notes
    # D125: the history with the images where they stand (only when a model that sees answers),
    # the bytes of the images that go to it by id, and what happened to them (``meta.vision``)
    vision_history: list[tuple[str, str]] | None = None
    image_data: dict[str, tuple[str, bytes]] = field(default_factory=dict)
    vision: dict[str, Any] | None = None
    vision_chunk: str = ""  # the activity note on it, sent right after ``meta``

    @property
    def before(self) -> int | None:
        """The first message this turn replaces: what it reads of its conversation ends there."""
        return min(self.replaces, default=None)

    @property
    def last_user_text(self) -> str:
        if self.accepted_question:
            return self.accepted_question
        return next((c for r, c in reversed(self.history) if r == "user"), "")


async def prepare(
    request: Request,
    user: CurrentUser,
    conversation_id: uuid.UUID,
    content: str | None,
    *,
    continue_last: bool = False,
    hidden: str | None = None,
    images: list[chat_images.Encoded] | None = None,
    spoken: bool = False,
) -> Turn:
    """Store the user's message (or drop the last answer to regenerate it, or pick up the
    truncated one to continue it) and collect what the model needs. ``hidden``: the hub speaks
    (the summary after a research run) -- a note for the model that is not stored and not shown as
    a message of the user. ``spoken``: an utterance of the live voice (D127), answered by the
    model of the ``voice`` row when it decides. Raises HTTPException for unknown conversations /
    nothing to answer."""
    started = time.monotonic()
    async with services(request).sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        conv = await store.get_conversation(conversation_id)
        if conv is None:
            raise _http(404, "not_found", "unknown conversation")
        # before anything is written: it ends the transaction, and the message below is stored
        # only together with the rest of this block
        d = await _defaults(db, request, store)
        messages = await store.messages(conversation_id)
        new_user_message = None
        continues: Message | None = None
        replaces: list[int] = []
        if continue_last:
            if (
                not messages
                or messages[-1].role != "assistant"
                or messages[-1].status not in ("truncated", "interrupted")
            ):
                raise _http(409, "nothing_to_continue", "the last answer is not truncated")
            continues = messages[-1]
        elif content is not None:
            if not messages and not conv.title:
                await store.update_conversation(conversation_id, title=title_from(content))
            msg = await store.add_message(
                conversation_id, "user", content, **({"origin": VOICE_ORIGIN} if spoken else {})
            )
            added = (
                await chat_images.ChatImageStore(db, user.uuid).add(conversation_id, msg.id, images)
                if images
                else []
            )
            messages.append(msg)
            new_user_message = message_view(
                msg, [chat_images.image_view(r.id, r.width, r.height) for r in added]
            )
        elif hidden is not None:
            if not messages:
                raise _http(409, "nothing_to_answer", "the conversation is empty")
        else:  # regenerate: everything the last question got — bubbles, progress line, report card
            while messages and messages[-1].role == "assistant":
                replaces.append(messages.pop().id)
            if not messages or messages[-1].role != "user":
                raise _http(409, "nothing_to_answer", "the conversation has no message to answer")
        pictures = await chat_images.ChatImageStore(db, user.uuid).of_messages(
            [m.id for m in messages if m.role == "user"]
        )
        chain_ids = await _chain_ids(store, conv)
        account = await db.get(User, user.uuid)
        chosen_language = account.language if account else None
        language = chosen_language or "en"
        # the application's tools are the most this conversation may use (app_scope.py)
        limit = await app_scope.ceiling(db, user, conv.application)
        await db.commit()
    scope = app_scope.cap(tool_groups.resolve_scope(conv.tool_scope, d["user"]["internet"]), limit)
    level = quality.level_of(conv.quality or d["user"]["quality"])
    chosen = quality.models_for(level, conv.model, d["effective_model"])
    model = chosen["answer"]
    policy = await chat_policy.load(services(request).sessionmaker, level)
    requested = f"{model}@{conv.node}" if conv.node else model
    chain_from = chain_state = None
    row = conv.application or "chat"
    if spoken:
        row = node_policy.spoken_row(services(request).gateway.policy, conv.application)
    if conv.model is None and conv.node is None and not continue_last:
        # no pick of the person: the answer role of this application (model_resolver.py); with
        # no list ordered, or none of its nodes able to answer now, it stays the default model
        choice = await services(request).gateway.resolver.resolve(
            "answer", application=row, fallback=model, if_none="default"
        )
        model, requested = choice.model, choice.requested
        chain_from, chain_state = choice.fallback_from, choice.fallback_state
    if policy.node and "@" not in requested:  # placement by the policy, unless chosen
        requested = f"{model}@{policy.node}"
    segment_block = ""
    if services(request).settings.main_thread_enabled and not continue_last:
        segments = services(request).segments
        plan = await segments.plan(
            user.uuid,
            conversation_id,
            messages,
            next((m.content for m in reversed(messages) if m.role == "user"), ""),
            SEGMENT_BLOCK_TOKENS,
            parse_breaks(conv.segment_breaks),
            chain_ids,
        )
        segment_block = plan.block  # the running summary of the chat: never waited for
        messages = plan.messages  # only the current segment is replayed verbatim
    # D125: the images of the replayed messages; a model that cannot see reads that one was there
    shown = {m.id: pictures[m.id] for m in messages if m.role == "user" and m.id in pictures}
    history = history_pairs(
        messages,
        keep_last=continue_last,
        extra={k: chat_images.hidden(len(v)) for k, v in shown.items()},
    )
    vision_history: list[tuple[str, str]] | None = None
    image_data: dict[str, tuple[str, bytes]] = {}
    vision: dict[str, Any] | None = None
    if shown and not continue_last:
        sight = await chat_images.sight(
            services(request).gateway, requested, picked=bool(conv.model or conv.node)
        )
        if sight.sees:
            model, requested = sight.model, sight.requested
            newest_first = [
                (i["id"], i["bytes"]) for k in sorted(shown, reverse=True) for i in shown[k]
            ]
            async with services(request).sessionmaker() as db:
                image_data = await chat_images.ChatImageStore(db, user.uuid).data(
                    chat_images.pick_for_prompt(newest_first)
                )
            vision_history = history_pairs(
                messages,
                extra={k: chat_images.marked([i["id"] for i in v]) for k, v in shown.items()},
            )
        vision = {
            "sees": sight.sees,
            "model": sight.model,
            "images": len(image_data),
            **({"routed_from": sight.routed_from} if sight.routed_from else {}),
            **({"node": sight.node} if sight.node else {}),
        }
    for_task = task_pairs(messages)
    # what the person wrote: not a hand-over's dossier, not what the live voice heard (D127)
    said = chat_tools.person_text(
        [
            ("user", m.content)
            for m in messages
            if m.role == "user" and m.kind != DOSSIER_KIND and m.origin != VOICE_ORIGIN
        ]
    )
    asked = next((m for m in reversed(messages) if m.role == "user"), None)
    if hidden is not None:
        history.append(("user", hidden))
        for_task.append(("user", hidden))
    last_answer = next((m for m in reversed(messages) if m.role == "assistant"), None)
    last_refs = tuple(
        uuid.UUID(r["id"])
        for r in (last_answer.memory_refs or [] if last_answer else [])
        if isinstance(r, dict) and isinstance(r.get("id"), str)
    )
    care_asked = any(
        isinstance(r, dict) and r.get("ask")
        for m in messages
        if m.role == "assistant"
        for r in (m.memory_refs or [])
    )
    memory_on = tool_groups.memory_on(scope, d["user"]["memory_enabled"])
    second_look = policy.wants_second_look(level)
    turn = Turn(
        replaces=replaces,
        conversation_id=conversation_id,
        requested=requested,
        model=model,
        history=history,
        user_prompt=d["user"]["system_prompt"],
        address=d["user"]["address"],
        capabilities=capabilities(request, memory_on),
        memory_enabled=memory_on,
        temperature=d["user"]["temperature"],
        new_user_message=new_user_message,
        started=started,
        continues=continues,
        last_refs=last_refs,
        care_asked=care_asked,
        quality=level,
        policy=policy,
        second_look=second_look,
        scope=scope,
        internet=scope["internet"],
        language=language,
        chosen_language=chosen_language,
        segment_block=segment_block,
        chain_from=chain_from,
        chain_state=chain_state,
        picked=bool(conv.model or conv.node),
        pin=conv.node or None,
        pinned=requested if conv.node else None,
        application=conv.application or "chat",
        row=row,
        in_program=conv.application is not None,
        context=conv.context,
        task_history=for_task,
        person_text=said,
        spoken=asked is not None and asked.origin == VOICE_ORIGIN,
        vision_history=vision_history,
        image_data=image_data,
        vision=vision,
    )
    if vision is not None and (not vision["sees"] or vision.get("routed_from")):
        # the chat says what happened to the images: another model looked, or none could
        event = "vision_routed" if vision["sees"] else "vision_blind"
        where = f"{vision['model']} @ {vision['node']}" if vision.get("node") else vision["model"]
        _, turn.vision_chunk = turn.activity.add(
            "note", where, status="info", data={"event": event}
        )
    return turn


def capabilities(_request: Request, memory_enabled: bool) -> chat.Capabilities:
    """What the assistant can do in a chat right now: text, and its notes about the user if
    memory is on for this user. Later stages (knowledge and web search, tools) switch their
    entries on here, per user."""
    return chat.Capabilities(memory=memory_enabled)


async def replace_old_answer(state: Any, user: CurrentUser, turn: Turn) -> None:
    """A message of a regenerate's new answer is stored: now the old one goes (C1, #1051)."""
    if turn.replaced or not turn.replaces:
        return
    async with state.sessionmaker() as db:
        store = ChatStore(db, user.uuid)
        for message_id in turn.replaces:
            await store.delete_message(turn.conversation_id, message_id)
        await db.commit()
    turn.replaced = True
