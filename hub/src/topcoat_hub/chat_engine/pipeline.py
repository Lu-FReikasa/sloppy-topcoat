"""The pipeline of one answer (issue #205, step 1): what a chat message turns into, from the
reservation of a node to the stream of the model's answer, and how a failure before the first word
reaches the request that waits for it. The steps it picks are in
:mod:`topcoat_hub.chat_engine.answer`."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

from fastapi import Request
from fastapi.responses import Response

from topcoat_hub import chat, chat_images, chat_tools, local_tools, secretary, waiting_cards
from topcoat_hub.auth import CurrentUser
from topcoat_hub.chat_engine import answer as steps
from topcoat_hub.chat_engine import wake
from topcoat_hub.chat_engine.common import (
    _error,
)
from topcoat_hub.chat_engine.turn import Turn, replace_old_answer
from topcoat_hub.gateway import (
    BLOCKED_STATES,
    CONTEXT_FULL_MESSAGE,
    GatewayError,
    Upstream,
    is_context_full,
)
from topcoat_hub.job_log import set_job_context
from topcoat_hub.memory import Recalled, is_followup
from topcoat_hub.services import services

log = logging.getLogger(__name__)

RECALL_MAX_TOKENS = 400  # at most this much of the prompt goes to memory notes

# the events with a stored message of the new answer: a regenerate's old answer goes with the first
# one. Not with a ``delta``: text can be taken back (``discard``: a lead-in before a tool call, a
# made-up card), and a stop after that would leave neither answer. A run that ends without these
# events (a stop in the middle of the text, a stored error) is settled in ``_end_run``
KEPT_EVENTS = ("event: bubble\n", "event: report\n", "event: done\n")


async def pipeline(
    request: Request,
    user: CurrentUser,
    turn: Turn,
    tools: str,
    outcome: "asyncio.Future[Response | None]",
) -> AsyncIterator[str]:
    """The answer's events. Until the model has started to answer, a failure is reported through
    ``outcome`` (an HTTP error response) and nothing is yielded; ``outcome`` is ``None`` once the
    answer starts."""
    try:
        # (aclosing: a stop or a shutdown reaches the generators inside, which store the text)
        async with contextlib.aclosing(
            pipeline_events(request, user, turn, tools, outcome)
        ) as events:
            async for chunk in events:
                if chunk.startswith(KEPT_EVENTS):
                    await replace_old_answer(services(request), user, turn)
                yield chunk
    except asyncio.CancelledError:
        if not outcome.done():  # stopped before the model answered: the reader gets the end
            outcome.set_result(None)
        raise
    finally:
        if not outcome.done():  # a crash before the model answered: the request hears about it
            outcome.set_result(_error(500, "internal_error", "the answer could not be started"))


def _refused(requested: str, exc: GatewayError) -> None:
    """Every refusal of a reservation in the log, with model, node and code (issue 2.58: a 503
    left neither a log line nor a job record, and its code could not be found afterwards)."""
    model, _, node = requested.partition("@")
    log.warning(
        "chat: reservation refused: model=%s node=%s code=%s status=%s: %s",
        model,
        node or "-",
        exc.code,
        exc.status,
        exc.message,
    )


def _passed_over(exc: GatewayError) -> str:
    """The state node_chain gives a passed-over first entry, which the GUI knows ("paused" = kept
    for other use)."""
    if exc.code == "node_kept_free":
        return "paused"
    return "busy_gaming" if "busy" in exc.message else "offline"


async def reserve(state: Any, turn: Turn) -> Any:
    """The place for this answer. Neither a pick of the person nor a node the row chose ends in an
    error while another place can answer: a pick that cannot be served now (its machine is off,
    away or kept free) hands over to the row of the program in the table of applications; a node
    the row chose hands over to the row's next nodes, a sleeping one last, which is woken (issue
    2.58, Lu 2026-12-17). The answer says whom it replaces. A model that is nowhere (404) stays an
    error: a model the person named is not answered by another one in its place."""
    try:
        return await state.gateway.reserve(turn.requested)
    except GatewayError as exc:
        _refused(turn.requested, exc)
        if not (exc.status == 503 or exc.code == "node_not_found"):
            raise
        if turn.picked:
            return await _row_stands_in(state, turn, exc)
        return await _rest_of_row(state, turn, exc)


async def _row_stands_in(state: Any, turn: Turn, exc: GatewayError) -> Any:
    """A pick of the person that cannot be served now: the row answers instead."""
    choice = await state.gateway.resolver.resolve(
        "answer", application=turn.row or turn.application or "chat", if_none="first"
    )
    if choice.node is None or choice.requested == turn.requested:
        raise exc
    try:
        placement = await state.gateway.reserve(choice.requested)
    except GatewayError as again:
        _refused(choice.requested, again)
        raise exc from None
    # why the pick was passed over, so a measured lane that ran elsewhere says why (live u-d07i)
    log.info(
        "chat: %s not served (%s: %s); %s stands in",
        turn.requested,
        exc.code,
        exc.message,
        choice.requested,
    )
    turn.chain_from = turn.requested.partition("@")[2] or turn.requested
    turn.chain_state = _passed_over(exc)
    turn.requested, turn.model = choice.requested, choice.model
    return placement


async def _rest_of_row(state: Any, turn: Turn, exc: GatewayError) -> Any:
    """The node the row chose cannot serve (live 2026-12-13: the Akten chat was pinned to node-amd,
    which had no room for the model, while node-nvidia slept), or no node of the row could take it
    and the hub's default model, asked without a node, cannot either (live 2026-12-17: node-amd was
    gaming, the chat row's laptop was not "able now", the default model is node-amd's): the row's
    nodes in its order, the ones that are up first, a sleeping one last (its reservation wakes it,
    Gateway.candidates); one its owner uses (a game) is left out. The first that takes it
    answers, and the answer names the node it stands in for."""
    away = turn.requested.partition("@")[2]
    row_chain = getattr(state.gateway.resolver, "row_chain", None)
    if row_chain is None:
        raise exc
    chain = list(dict.fromkeys(await row_chain("answer", turn.row or turn.application or "chat")))
    states = {node: await state.gateway.node_state(node) for node, _ in chain}
    rest = [(n, m) for n, m in chain if n != away and states[n] not in BLOCKED_STATES]
    rest.sort(key=lambda e: states[e[0]] == "offline")  # stable: the row's order inside each
    # whom the answer stands in for: the node that failed, else the row's first one its owner uses
    passed = away or next((n for n, _ in chain if states[n] in BLOCKED_STATES), "")
    for node, model in rest:
        requested = f"{model}@{node}"
        if requested == turn.requested:
            continue
        try:
            placement = await state.gateway.reserve(requested)
        except GatewayError as again:
            _refused(requested, again)
            continue
        log.info("chat: %s not served (%s); %s stands in", turn.requested, exc.code, requested)
        if passed:
            turn.chain_from = passed
            turn.chain_state = states.get(passed) if not away else _passed_over(exc)
        turn.requested, turn.model = requested, model
        return placement
    raise exc


async def _notes(
    request: Request,
    user: CurrentUser,
    turn: Turn,
    recalled: list[Recalled],
    budget: int,
    report: str,
) -> str:
    """What the model is told with the person's message, in the order it reads it."""
    # What changes with the question (the recalled notes) goes last, into the final user
    # turn, so the model can reuse its prompt cache for everything before it (D27).
    notes = chat.notes_context([n.prompt_line() for n in recalled])
    notes = await steps._brief_block(request, user, turn) + notes
    notes = await steps._akten_block(request, user, turn) + notes
    notes = await steps._kb_core_block(request, user, turn) + notes
    if turn.segment_block:  # the hand-over comes first, capped by what the context allows
        cap = max(budget // 4, 0) * chat.CHARS_PER_TOKEN
        notes = turn.segment_block[:cap] + notes
    notes = await steps._second_look_block(request, user, turn) + notes
    notes += turn.accepted_hint  # last, next to the person's "ja": what it agreed to
    earlier = await steps._earlier_check(request, user, turn)
    if earlier is not None:  # a follow-up without a check still sees what was read (1.3)
        room = min(max(budget // 3, 0) * chat.CHARS_PER_TOKEN, chat_tools.EARLIER_CHARS)
        notes = chat_tools.earlier_block(earlier, room) + notes
    # a follow-up sees what the employees found for this conversation (D112, D65 amended)
    room = max(budget // 4, 0) * chat.CHARS_PER_TOKEN
    notes = (
        await secretary.results_block(
            services(request).sessionmaker, user.uuid, turn.conversation_id, room
        )
        + notes
    )
    # "is it in there now?": what was prepared and waits is not done (waiting_cards.py)
    notes = waiting_cards.line(await steps._cards(request, user, turn)) + notes
    return report + notes + turn.voice_note


async def pipeline_events(
    request: Request,
    user: CurrentUser,
    turn: Turn,
    tools: str,
    outcome: "asyncio.Future[Response | None]",
) -> AsyncIterator[str]:
    state = services(request)
    emoji = await steps._reaction_for(request, turn)
    if emoji is not None:
        outcome.set_result(None)
        async with contextlib.aclosing(
            steps._reaction_events(request, user, turn, emoji)
        ) as events:
            async for chunk in events:
                yield chunk
        return
    issue = steps._issue_request(turn, await steps._issue_project(request))
    if issue is not None:
        # "Problem: …" files an issue (the person's own command, no model); a complaint in
        # Projekte gets a card that files it on a click (project_issues.py)
        outcome.set_result(None)
        async with contextlib.aclosing(steps._issue_events(request, user, turn, *issue)) as events:
            async for chunk in events:
                yield chunk
        return
    waking = await wake.asked(request, user, turn)
    if waking is not None:
        # "weck node-b": the person's own command, no model
        outcome.set_result(None)
        async with contextlib.aclosing(wake.events(request, user, turn, waking)) as said:
            async for chunk in said:
                yield chunk
        return
    offline = await steps._offline_line(request, user, turn, tools) or await steps._work_line(
        request, user, turn, tools
    )
    if offline is not None:
        # a node that is not connected (#844), or what a node works on: the hub's own lines,
        # no check on another machine and no model
        outcome.set_result(None)
        async with contextlib.aclosing(steps._offline_events(request, user, turn, offline)) as said:
            async for chunk in said:
                yield chunk
        return
    set_job_context(
        user_id=user.uuid,
        conversation_id=turn.conversation_id,
        application=turn.row or turn.application or "chat",
    )  # the record of the model requests of this answer (SCH-03 step 3); the row of the table
    try:
        turn.placement = await reserve(state, turn)
        route = turn.placement.route
        context_length = turn.placement.context_length or state.settings.chat_default_context_tokens
        budget = chat.prompt_budget(context_length)
        # Notes about the user that fit this message (E2-02); never for a continuation.
        recalled: list[Recalled] = []
        recalls = turn.memory_enabled and turn.policy.recall and not turn.voice_quick
        if recalls and turn.continues is None:
            recalled = await state.memory.recall(
                user.uuid,
                turn.last_user_text,
                min(RECALL_MAX_TOKENS, budget // 5),
                also=turn.last_refs if is_followup(turn.last_user_text) else (),
                ask_allowed=not turn.care_asked,
                application=turn.application,
                scope_nodes=(turn.scope or {}).get("nodes"),
            )
        # A question about the person's own research is answered from its report, by nobody else;
        # a check the person switched on for this message runs all the same
        report = ""
        if tools != "on":
            room = max(budget // 3, 0) * chat.CHARS_PER_TOKEN
            report = await steps._report_block(request, user, turn, room)
        asks = "off" if report else tools
        if bool(route.candidates) and await steps.asks_for_servers(request, user, turn, asks):
            outcome.set_result(None)
            async with contextlib.aclosing(
                steps._local_answer(
                    request,
                    user,
                    turn,
                    route,
                    local_tools.SERVERS,
                    "{}",
                    context_length,
                    budget,
                    recalled,
                )
            ) as looked:
                async for chunk in looked:
                    yield chunk
            return
        # The secretary decides who does the task, by the contracts (D112, issue #36).
        decision = await steps._secretary_route(request, user, turn, asks, bool(route.candidates))
        if decision is not None:
            outcome.set_result(None)
            async with contextlib.aclosing(
                steps._secretary_events(request, user, turn, decision, recalled, context_length)
            ) as routed_events:
                async for chunk in routed_events:
                    yield chunk
            return
        # A question about the user's servers is answered after a check (E3-01d).
        checking, refusal = await steps._plan_check(
            request, user, turn, asks, bool(route.candidates)
        )
        if refusal is not None:
            outcome.set_result(refusal)
            return
        handed = None if checking else await steps._start_handoff(request, user, turn, asks, route)
        if handed is not None:
            outcome.set_result(None)
            async with contextlib.aclosing(
                steps._handoff_events(
                    request, user, turn, route, handed[0], handed[1], recalled, context_length
                )
            ) as handoff_events:
                async for chunk in handoff_events:
                    yield chunk
            return
        mode = (
            steps.research_mode(turn.application, turn.quality, turn.from_hub) if checking else None
        )
        if mode is not None:
            # in Research a check is a research of its own (at "thorough") or the offer of one
            # (at "balanced"): the chat starts it or offers it, says so and goes on; a question
            # about an earlier research is answered from its report (#818)
            outcome.set_result(None)
            recalled_report = await steps._recalled_report(request, user, turn)
            events = (
                steps._recalled_events(request, user, turn, recalled_report)
                if recalled_report is not None
                else steps._research_start_events(request, user, turn)
                if mode == "job"
                else steps._research_offer_events(request, user, turn)
            )
            async with contextlib.aclosing(events) as started:
                async for chunk in started:
                    yield chunk
            return
        if checking and turn.application == "project":
            found = await steps._iteration_target(request, user, turn)
            if found is not None:
                # "make the next version of 1.8.2": a card that starts the next iteration with
                # the message as feedback (project_iterations.py); the task text stays
                outcome.set_result(None)
                async with contextlib.aclosing(
                    steps._iteration_events(request, user, turn, *found)
                ) as offering:
                    async for chunk in offering:
                        yield chunk
                return
        if checking and turn.application == "project":
            target = await steps._write_target(request, user, turn)
            if target is not None:
                # "rewrite these tasks": the hub reads, the chat model writes, the hub builds the
                # set (project_write.py); no agent loop
                outcome.set_result(None)
                async with contextlib.aclosing(
                    steps._write_events(request, user, turn, *target)
                ) as writing:
                    async for chunk in writing:
                        yield chunk
                return
        if checking and not turn.handover_targets:
            turn.handover_targets = await steps._handover_targets(request, user, turn)
        if checking and (owner := steps.project_owner(turn)) is not None:
            # the check the hub would start has no project tools: the hand-over instead
            outcome.set_result(None)
            async with contextlib.aclosing(
                steps._handover_answer_events(request, user, turn, owner)
            ) as handing:
                async for chunk in handing:
                    yield chunk
            return
        if checking:
            outcome.set_result(None)
            async with contextlib.aclosing(
                steps._checked_answer(
                    request,
                    user,
                    turn,
                    route,
                    checking,
                    steps.notes_on_topic(recalled, turn.last_user_text),
                    context_length,
                    budget,
                    order=steps._order_of(turn, "{}")[
                        0
                    ],  # a check the hub starts: one machine, or none
                )
            ) as checked:
                async for chunk in checked:
                    yield chunk
            return
        notes = await _notes(request, user, turn, recalled, budget, report)
        core_text = await steps._core_text(request, user, turn, context_length)
        upstream: Upstream | None = None
        for attempt in (0, 1):
            # Small contexts get the short system prompt: the fixed rules must not eat the window.
            system = chat.system_prompt(
                turn.user_prompt,
                turn.address,
                turn.capabilities,
                compact=context_length < chat.COMPACT_CONTEXT_TOKENS,
                core=core_text,
                where=await steps._where(request, user, turn, route, context_length),
            )
            sent: list[dict[str, Any]] | None = None
            if turn.continues is None:
                prompt = chat.build_prompt(system, turn.history, budget, notes)
                if turn.vision_history is not None:
                    # D125: the same prompt with the images where they stand, for a model that sees
                    seen = chat.build_prompt(system, turn.vision_history, budget, notes)
                    sent, _ = chat_images.expand(seen.messages, turn.image_data)
                    sent[0] = {
                        **sent[0],
                        "content": f"{sent[0]['content']}\n\n{chat_images.DATA_RULE}",
                    }
            else:
                continued = chat.build_continue_prompt(system, turn.history, budget, notes)
                if continued is None:
                    outcome.set_result(
                        _error(
                            409,
                            "context_too_small",
                            f"The context of {turn.model} ({context_length} tokens) is too small "
                            "to continue this answer. Raise the context length of the model on "
                            "its node (runner.model_context_lengths) or write a new message.",
                        )
                    )
                    return
                prompt = continued
            payload: dict[str, Any] = {
                "model": turn.requested,
                "messages": sent if sent is not None else prompt.messages,
                "stream": True,
                "stream_options": {"include_usage": True},
                # llama-server keeps the KV cache of the last prompt of a slot and only processes
                # what differs from it; the prompt is ordered for that (D27)
                "cache_prompt": True,
            }
            offered = []
            if turn.decide:
                offered.append(
                    chat_tools.decider_tool(
                        turn.decide_groups,
                        turn.decide_targets,
                        turn.decide_keys,
                        web=turn.capabilities.web_search,
                    )
                )
                offered.extend(local_tools.definitions(set(turn.decide_keys)))
            if turn.handover_targets:
                offered.append(chat_tools.handover_tool(dict(turn.handover_targets)))
            if offered:
                payload["tools"] = offered
                payload["tool_choice"] = "auto"
            if turn.temperature is not None:
                payload["temperature"] = turn.temperature
            payload.update(chat.sampling_params(turn.model, state.settings.chat_sampling))
            payload.update(chat.seed_params(state.settings.measure_seed))
            payload.update(chat.effort_params(turn.model, turn.quality, state.settings.chat_effort))
            upstream = await state.gateway.forward(
                turn.requested,
                "POST",
                "/v1/chat/completions",
                payload,
                accept="text/event-stream",
                placement=turn.placement,
            )
            if turn.chain_from and upstream.fallback_from is None:
                upstream.fallback_from, upstream.fallback_state = turn.chain_from, turn.chain_state
            if offered and upstream.status in (400, 422) and attempt == 0:
                # a server without --jinja refuses ``tools``: this model decides by the heuristic
                # from now on, and this message is asked again without the function
                upstream.close()
                steps._no_decider(request).add(turn.requested)
                turn.decide = False
                turn.handover_targets = ()
                turn.capabilities = replace(turn.capabilities, decider=False)
                continue
            break
        if upstream is None:  # unreachable: the loop always forwards once
            outcome.set_result(_error(502, "model_error", "the model could not be asked"))
            return
    except GatewayError as exc:
        outcome.set_result(_error(exc.status, exc.code, exc.message, exc.retry_after))
        return
    try:
        if upstream.status != 200:
            detail = b"".join([c async for c in upstream.body])[:2000].decode("utf-8", "replace")
            upstream.close()
            log.warning("chat: model answered %s: %s", upstream.status, detail)
            if is_context_full(detail):
                outcome.set_result(
                    _error(
                        503,
                        "context_full",
                        CONTEXT_FULL_MESSAGE,
                        state.settings.gateway_retry_after_seconds,
                    )
                )
                return
            outcome.set_result(
                _error(502, "model_error", f"the model refused the request ({upstream.status})")
            )
            return
        on_tool = None
        if turn.decide:

            def on_tool(name: str, arguments: str) -> AsyncIterator[str]:
                if name in local_tools.LOCAL:  # read-only functions of the hub itself (T3.6, T3.8)
                    return steps._local_answer(
                        request,
                        user,
                        turn,
                        route,
                        name,
                        arguments,
                        context_length,
                        budget,
                        recalled,
                    )
                # the model decided to look: in Research that is a research (or its offer), too
                mode = steps.research_mode(turn.application, turn.quality, turn.from_hub)
                if mode is not None:
                    return steps._research_or_recalled(request, user, turn, mode)
                order, focus = steps._order_of(turn, arguments)
                return steps._checked_answer(
                    request,
                    user,
                    turn,
                    route,
                    "decided",
                    steps.notes_on_topic(recalled, turn.last_user_text),
                    context_length,
                    budget,
                    focus,
                    order,
                )

        after_done = None
        # a revision is asked with what the model was shown, the images included
        shown_prompt = replace(prompt, messages=sent) if sent is not None else prompt
        held = steps._held_for(turn, shown_prompt, on_tool, services(request).settings)
        if held is None and turn.second_look:
            # "thorough": a second look at every answer; without a check there is no evidence, the
            # reviewer marks what looks wrong or cannot be known without looking (quality.py)

            def after_done(message: dict[str, Any]) -> AsyncIterator[str]:
                return steps._verify_answer(request, user, turn, message, "")

        outcome.set_result(None)  # the model answers: the request becomes a reader of the run
        async with contextlib.aclosing(
            steps._answer(
                request,
                user,
                turn,
                upstream,
                prompt,
                context_length,
                recalled,
                on_tool=on_tool,
                after_done=after_done,
                held=held,
            )
        ) as answer:
            async for chunk in answer:
                if held is not None and held.hides(chunk):
                    continue  # the text waits for its check; the activity around it is shown
                yield chunk
    finally:
        # the model's stream ends with this answer, however it ends: a failure between the
        # forward and the moment the answer reads it (issue #205) left it open, and the place it
        # holds on the node made the next message there wait forever (close() is idempotent)
        upstream.close()
