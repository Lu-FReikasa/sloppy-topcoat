"""The agent's runner (E3-01a): starts, cancels and resumes a user's tasks in the background and
connects the loop to the real model (through the gateway) and the real tools (``ToolService``).

Tasks are per user (D20): every entry point takes the user, every read goes through that user's
``AgentStore``. A task survives a hub restart: :meth:`AgentService.recover` starts the ones that
were queued or running, and the loop continues from the last finished step.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import app_scope, chat, extensions, screen_reads, tool_groups, work_repo
from topcoat_hub.agent_events import task_event
from topcoat_hub.agent_loop import (
    AgentLoop,
    Completion,
    Limits,
    ModelFailure,
    ModelPort,
    NativeUnsupported,
    Publish,
)
from topcoat_hub.agent_prompts import TOOL_MODES
from topcoat_hub.agent_store import BLOCK_ORIGIN, AgentStore, cut_by_restart, unfinished
from topcoat_hub.agent_workshop import CHANGES as WORKSHOP_EDITS
from topcoat_hub.auth import CurrentUser
from topcoat_hub.chat_store import get_hub_setting
from topcoat_hub.config import Settings
from topcoat_hub.gateway import Gateway, GatewayError, background_work, may_wake, split_model
from topcoat_hub.github_access import CAPABILITY as GITHUB_READ
from topcoat_hub.github_access import GITHUB_NODE_ID, GitHubService
from topcoat_hub.identity import IDENTITY_NODE_ID, IdentityService
from topcoat_hub.inventory import CAPABILITY as INVENTORY_CAPABILITY
from topcoat_hub.inventory import INVENTORY_NODE_ID, InventoryService
from topcoat_hub.job_log import job_context, set_job_context
from topcoat_hub.kb_tools import KB_NODE_ID, KbTools
from topcoat_hub.knowledge import KNOWLEDGE_NODE_ID, READ_CAPABILITY, KnowledgeService
from topcoat_hub.knowledge_rules import UNREVIEWED_APPLICATIONS
from topcoat_hub.message_tools import MESSAGES_NODE_ID, MessageTools
from topcoat_hub.model_downloads import MODELS_NODE_ID, DownloadsService
from topcoat_hub.model_fit_tool import CAPABILITY as FIT_CAPABILITY
from topcoat_hub.model_fit_tool import FitService
from topcoat_hub.models import AgentTask, User
from topcoat_hub.project_store import APPLICATION
from topcoat_hub.project_tools import PROJECT_NODE_ID, ProjectTools
from topcoat_hub.sheet_tools import SHEETS_NODE_ID, SheetTools
from topcoat_hub.tools import Caller, ToolError, ToolService, project_scope_of
from topcoat_hub.topcoat_self import TOPCOAT_NODE_ID, TopcoatService
from topcoat_hub.wiki_tools import WIKI_NODE_ID, WikiTools

log = logging.getLogger(__name__)

# the origin of a run of a project task (project_runs.py): idle work in the node queue
ORIGIN_BATCH = "batch"
# the origin of an agent step of a block program (blocks/service.py): staged like a task the
# person started, but the program keeps the result; nothing goes to the person's Ablage
ORIGIN_BLOCK = BLOCK_ORIGIN

CONTINUE_TEXT = (
    "The operator asks you to continue from here. Use what you have seen; look at more only if "
    'you need to, and then reply with a "finish" action.'
)


TOOL_MODES_KEY = "agent_tool_modes"


def without_blocking_test(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``repo.test`` waits for the test inside one call and a call has a short limit; a node that
    offers ``repo.test_start`` lets the agent start the run, do other things and ask for it. The
    agent is offered the second and not the first (the GUI button keeps using ``repo.test``)."""
    background = {t["node"] for t in tools if t["capability"] == "repo.test_start"}
    return [t for t in tools if not (t["capability"] == "repo.test" and t["node"] in background)]


def without_shot(tools: list[dict[str, Any]], allowed: bool) -> list[dict[str, Any]]:
    """``browser.shot`` returns a picture, which only a model that reads images can use. The hub has
    no notion of what a model can read, so the admin says so with ``TOPCOAT_BROWSER_SHOT_ALLOWED``;
    until then the agent is not offered it and works with the tree, the audit and the animations,
    which are data (brief E6-02-workshop-browser)."""
    return tools if allowed else [t for t in tools if t["capability"] != "browser.shot"]


class AgentError(Exception):
    """A request the agent service refuses; ``status`` is the HTTP status."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class GatewayModel:
    """The model behind the gateway: one non-streaming chat completion per turn."""

    def __init__(
        self,
        gateway: Gateway,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
    ) -> None:
        self.gateway = gateway
        self.sessionmaker = sessionmaker
        self.settings = settings
        # models that refused ``response_format`` (asked about once, then left out)
        self._no_json_mode: set[str] = set()
        # models that refused tool_choice "required" / cannot do native calls at all
        self._no_required: set[str] = set()
        self._json_models: set[str] = set()
        # No lock per model name any more (A2-01, R1): the gateway gives out places per node from
        # its reported n_parallel slots, so a one-slot node still serves one answer at a time and
        # a second slot or node is used when there is one. UNVERIFIED on real hardware.

    async def _model(self, requested: str | None) -> str:
        if requested:
            return requested
        # the row of the application the task works for (Research has its own models and nodes);
        # a reviewer run asks for the check row instead (its own role, so its node may differ)
        context = job_context()
        role = context.role or "agent"
        return (
            await self.gateway.resolver.resolve(role, application=context.application)
        ).requested

    async def row_model(self, avoid: frozenset[str]) -> str:
        """The row's model for the current run again, without the nodes in ``avoid`` (a run that
        moved off them, see AgentLoop._move_part); a row with no other node names them again."""
        context = job_context()
        choice = await self.gateway.resolver.resolve(
            context.role or "agent", application=context.application, avoid=avoid
        )
        return choice.requested

    async def _modes(self) -> dict[str, str]:
        async with self.sessionmaker() as db:
            value = await get_hub_setting(db, TOOL_MODES_KEY)
        if not isinstance(value, dict):
            return {}
        return {k: v for k, v in value.items() if isinstance(k, str) and v in TOOL_MODES}

    async def tool_mode(self, requested: str | None) -> str:
        """How this model is talked to: its setting (per model, admin), else the hub default
        (``auto``: native tool calls, the JSON protocol where the model cannot)."""
        name = split_model(await self._model(requested))[0]  # the setting is per model, not node
        mode = (await self._modes()).get(name) or self.settings.agent_tool_mode
        if mode == "auto" and name in self._json_models:
            return "json"
        return mode if mode in TOOL_MODES else "auto"

    async def prefer_json(self, requested: str | None) -> None:
        """Native calls did not work with this model: stay with JSON until the hub restarts."""
        self._json_models.add(split_model(await self._model(requested))[0])

    async def complete(
        self,
        messages: list[dict[str, Any]],
        model: str | None,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> Completion:
        name = await self._model(model)
        payload: dict[str, Any] = {
            "stream": False,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "messages": messages,
            # the server keeps the KV cache of the slot's last prompt and only computes what
            # differs; the prompt of a run only grows at its end (see _Run.clock)
            "cache_prompt": True,
        }
        # the thinking switch of the model family, as in the chat (a thinking model spent minutes
        # on one tool call without it)
        payload.update(
            chat.effort_params(
                name,
                getattr(self.settings, "agent_effort", "fast"),
                getattr(self.settings, "chat_effort", None),
            )
        )
        payload.update(chat.seed_params(getattr(self.settings, "measure_seed", 0)))
        if tools:
            # native tool calls (llama-server --jinja). "required": the model must call a function
            # — a tool or finish — instead of talking about it (gpt-oss does not call tools
            # unasked). A server that rejects that gets "auto" once, then the JSON protocol.
            payload["tools"] = tools
            payload["parallel_tool_calls"] = True  # see Limits.max_parallel_calls
            if name not in self._no_required:
                payload["tool_choice"] = "required"
        elif name not in self._no_json_mode:
            # llama.cpp: keeps the answer a JSON object. UNVERIFIED on the pinned build; a model
            # that answers 400/422 is asked again without it.
            payload["response_format"] = {"type": "json_object"}
        try:
            data = await self._call(name, payload, tools is not None)
            context_length, node = await self._loaded_context(name)
        except GatewayError as exc:
            if exc.code != "wake_timeout" or model is not None:
                raise self._failure(exc, name) from exc
            # the first node of the row did not wake (D149): once more without it
            name = await self.row_model(avoid=frozenset({self._bound_node(name)}))
            try:
                data = await self._call(name, payload, tools is not None)
                context_length, node = await self._loaded_context(name)
            except GatewayError as again:
                raise self._failure(again, name) from again
        text, tokens, calls, finish_reason, prompt_tokens = "", 0, None, "", 0
        reasoning = 0
        choices = data.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            if isinstance(choices[0].get("finish_reason"), str):
                finish_reason = choices[0]["finish_reason"]
            message = choices[0].get("message")
            if isinstance(message, dict):
                if isinstance(message.get("content"), str):
                    text = message["content"]
                if isinstance(message.get("reasoning_content"), str):
                    reasoning = len(message["reasoning_content"])
                raw_calls = message.get("tool_calls")
                if isinstance(raw_calls, list):
                    calls = [c for c in raw_calls if isinstance(c, dict)] or None
        usage = data.get("usage")
        if isinstance(usage, dict):
            if isinstance(usage.get("prompt_tokens"), int):
                prompt_tokens = usage["prompt_tokens"]
            tokens = sum(
                v
                for v in (usage.get("prompt_tokens"), usage.get("completion_tokens"))
                if isinstance(v, int)
            )
        return Completion(
            text=text,
            tokens=tokens,
            model=split_model(name)[0],
            tool_calls=calls,
            finish_reason=finish_reason,
            context_length=context_length,
            node=node,
            prompt_tokens=prompt_tokens,
            reasoning_chars=reasoning,
        )

    async def _loaded_context(self, name: str) -> tuple[int | None, str | None]:
        """The context (of one slot) the model is loaded with and where; (None, None) when the hub
        does not know yet (the node reports it in its next heartbeat) or no node has it."""
        try:
            route = await self.gateway.route(name)
        except GatewayError:
            return None, None
        if not route.candidates:
            return None, None
        # the node that served this run's last request (its lease, A2-04), not merely the first
        # of the list: the next prompt is fitted to the context of that node
        served = self.gateway.lease_node(split_model(name)[0])
        best = next((c for c in route.candidates if c.name == served), route.candidates[0])
        return best.context_length, best.name

    def _gateway_call(self, name: str, payload: dict[str, Any]) -> Any:
        if self.settings.agent_stream:
            return self.gateway.call_streamed(
                name,
                "/v1/chat/completions",
                payload,
                min_context=self.settings.agent_min_context,
                label="agent",
            )
        return self.gateway.call(
            name,
            "/v1/chat/completions",
            payload,
            min_context=self.settings.agent_min_context,
            label="agent",
        )

    def _failure(self, exc: GatewayError, name: str) -> "ModelFailure":
        # 503 (no node right now, context_full) and 504 are worth asking again later
        return ModelFailure(
            exc.message,
            retry=exc.status in (503, 504) and not exc.reason,
            reason=exc.reason,
            code=exc.code,
            node=self._bound_node(name),
        )

    def _bound_node(self, name: str) -> str:
        """The one node a request for ``name`` was bound to: its pin (``model@node``), else the node
        the current run holds its lease on (also when the pin names several nodes: the lease says
        which one answered); "" when nothing says which node it was."""
        model, pin = split_model(name)
        if pin and "," not in pin:
            return pin
        lease_node = getattr(self.gateway, "lease_node", None)
        return (lease_node(model) or "") if lease_node is not None else ""

    def leave(self, task_id: uuid.UUID) -> None:
        """A run moves off the node it worked on (#354): its claim and lease there end."""
        self.gateway.release_lease(task_id)

    async def _call(self, name: str, payload: dict[str, Any], native: bool) -> dict[str, Any]:
        """One request; a 400/422 about an option the server does not know is asked again without
        that option (JSON mode, then ``tool_choice``), and for native calls without a way
        forward it is :class:`NativeUnsupported`."""
        try:
            return await self._gateway_call(name, payload)
        except GatewayError as exc:
            refused = "answered 400" in exc.message or "answered 422" in exc.message
            if not refused:
                raise
            if "response_format" in payload:
                self._no_json_mode.add(name)
                payload.pop("response_format")
                return await self._gateway_call(name, payload)
            if native and "tool_choice" in payload:
                self._no_required.add(name)
                payload.pop("tool_choice")
                try:
                    return await self._gateway_call(name, payload)
                except GatewayError as again:
                    if "answered 400" in again.message or "answered 422" in again.message:
                        raise NativeUnsupported(again.message) from again
                    raise
            if native:
                raise NativeUnsupported(exc.message) from exc
            raise


class ToolsAdapter:
    """``ToolService`` as the loop sees it."""

    def __init__(
        self,
        tools: ToolService,
        knowledge: KnowledgeService | None = None,
        inventory: InventoryService | None = None,
        identity: IdentityService | None = None,
        topcoat: TopcoatService | None = None,
        github: GitHubService | None = None,
        project: ProjectTools | None = None,
        messages: MessageTools | None = None,
        browser_shot: bool = False,
        wiki: WikiTools | None = None,
        sheets: SheetTools | None = None,
        kb: KbTools | None = None,
        downloads: DownloadsService | None = None,
        fit: FitService | None = None,
    ) -> None:
        self.browser_shot = browser_shot
        self.tools = tools
        self.knowledge = knowledge
        self.inventory = inventory
        self.identity = identity
        self.topcoat = topcoat
        self.github = github
        self.project = project
        self.messages = messages
        self.wiki = wiki  # read-only, released pages, Projekte and Verwaltung only (wiki_tools.py)
        self.sheets = sheets  # read-only, chord sheets, chat and sheets only (sheet_tools.py)
        self.kb = kb  # read-only, the infrastructure knowledge base, Verwaltung only (D145)
        self.downloads = downloads  # the nodes' model downloads, admins only (D134 S2)
        self.fit = fit  # will a model fit a node, computed, admins only (#672)

    async def available(self, caller: Caller) -> list[dict[str, Any]]:
        """What the caller is offered; a run with an allow-list is offered nothing outside it."""
        offered = await self._available(caller)
        # an extension's read tools (D156), in the hub like the notes: never a task's only tools,
        # except in a program the extension names
        own = extensions.offered_tools(caller.application)
        if own and (offered or caller.application is not None):
            offered = [*offered, *own]
        if caller.allowed_capabilities is None:
            return offered
        return [t for t in offered if t["capability"] in caller.allowed_capabilities]

    async def _available(self, caller: Caller) -> list[dict[str, Any]]:
        """The machines' capabilities the caller may run and — only next to them, so a task never
        starts on the notes alone — ``knowledge.search`` when the caller has notes to search."""
        if caller.application == APPLICATION and self.project is not None:
            # a project run has the project tools, the notes (the wiki, read only: the project agent
            # compares it with the repository) and no machine, no web
            tools = await self.project.offer(caller)
            if self.messages is not None:
                tools = [*tools, *await self.messages.offer(caller)]
            if self.knowledge is not None:
                tools = [*tools, *await self.knowledge.offer(caller.user_id)]
            if self.wiki is not None:
                tools = [*tools, *await self.wiki.offer(caller)]
            if self.sheets is not None:
                tools = [*tools, *await self.sheets.offer(caller)]
            return tools
        if caller.application == "sheets" and self.sheets is not None:
            # a Sheets run has its sheet tools without a machine (2.70: next to no machine tool
            # it had none, and the chat claimed a capo change it never made)
            tools = await self.sheets.offer(caller)
            if self.messages is not None:
                tools = [*tools, *await self.messages.offer(caller)]
            if self.knowledge is not None:
                tools = [*tools, *await self.knowledge.offer(caller.user_id)]
            return tools
        # D99: a file change is never a direct call of the agent; it comes back as a proposal the
        # user confirms one by one (ToolService.writable), so it is not in this list
        usable = without_blocking_test(await self.tools.usable_tools(caller))
        usable = [t for t in usable if t["capability"] not in WORKSHOP_EDITS]
        if usable and self.knowledge is not None:
            usable = [*usable, *await self.knowledge.offer(caller.user_id)]
        if usable and self.sheets is not None:
            usable = [*usable, *await self.sheets.offer(caller)]
        if usable and self.inventory is not None:
            listing = await self.inventory.offer(caller)
            if listing:
                # the raw snapshot is the hub's own input for inventory.list: one call per node,
                # long, and no age; the model gets the stored list of all nodes instead (H1)
                usable = [t for t in usable if t["capability"] != INVENTORY_CAPABILITY]
            usable = [*usable, *listing]
        if usable and self.identity is not None:
            usable = [*usable, *await self.identity.offer(caller)]
        if usable and self.downloads is not None:  # admins: model downloads (D134 S2)
            usable = [*usable, *await self.downloads.offer(caller)]
        if usable and self.fit is not None:  # admins: will a model fit (#672)
            usable = [*usable, *await self.fit.offer(caller)]
        if usable and self.project is not None:  # the one chat's Akten (empty for the others)
            usable = [*usable, *await self.project.offer(caller)]
        if self.topcoat is not None:  # Topcoat explains itself even with no node connected
            usable = [*usable, *await self.topcoat.offer(caller)]
        if self.github is not None and not github_plugins(usable):
            # read-only GitHub, admin and configured only; the fallback while no GitHub plug-in
            # node (D105 step 4, #21) is connected and switched on for this caller
            usable = [*usable, *await self.github.offer(caller)]
        if self.messages is not None:  # the answer of an application to a request (PPH-05)
            usable = [*usable, *await self.messages.offer(caller)]
        if self.wiki is not None:  # the released wiki pages, for Verwaltung (and Projekte above)
            usable = [*usable, *await self.wiki.offer(caller)]
        if self.kb is not None:  # the infrastructure knowledge base, Verwaltung only (D145)
            usable = [*usable, *await self.kb.offer(caller)]
        return without_shot(await self._name_local_repos(caller, usable), self.browser_shot)

    async def _name_local_repos(
        self, caller: Caller, usable: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """D76: the local repositories of a dev node are named in its ``repo.sync``, so the model
        knows what it may edit and test there (an external one is read with github.read)."""
        repos = getattr(self.github, "repos", None) if self.github is not None else None
        if repos is None:
            return usable
        local: dict[str, list[str]] = {}
        for row in await repos.list(caller.user_id):
            if row.kind == "local" and row.node_id is not None:
                local.setdefault(str(row.node_id), []).append(row.name)
        if not local:
            return usable
        out = []
        for entry in usable:
            names = local.get(str(entry.get("node_id")), [])
            if entry.get("capability") == "repo.sync" and names:
                entry = {
                    **entry,
                    "description": f"{entry.get('description', '')} Local repositories here, "
                    f"which you edit and test on work branches and keep with repo.commit: "
                    f"{', '.join(sorted(names))}.",
                }
            out.append(entry)
        return out

    async def locate(self, caller: Caller, name: str) -> list[dict[str, Any]]:
        """Where the inventory saw a container or service of this name (for error hints)."""
        if self.inventory is None:
            return []
        return await self.inventory.locate(caller, name)

    async def proposable(self, caller: Caller) -> list[dict[str, Any]]:
        """The state-changing actions the agent may *propose* for this caller (E3-01b)."""
        if caller.allowed_capabilities is not None:
            return []  # a run with an allow-list proposes nothing
        return await self.tools.proposable_tools(caller)

    async def invoke(
        self,
        caller: Caller,
        node_id: uuid.UUID,
        capability: str,
        tool_input: dict[str, Any],
        task_id: uuid.UUID | None = None,
        person_url: bool = False,
        url_refusal: str | None = None,
        offline: bool = False,
    ) -> dict[str, Any]:
        if (
            caller.allowed_capabilities is not None
            and capability not in caller.allowed_capabilities
        ):
            raise ToolError(
                403, "not_allowed", f"{capability} is not among the capabilities of this run"
            )
        if capability == GITHUB_READ and (other := work_repo.refusal(capability, tool_input)):
            raise ToolError(403, "other_repo", other)
        if node_id == KNOWLEDGE_NODE_ID and self.knowledge is not None:
            unreviewed = (
                caller.application in UNREVIEWED_APPLICATIONS or caller.chat_reads_unreviewed
            )
            if capability == READ_CAPABILITY:
                return await self.knowledge.read(caller.user_id, tool_input, unreviewed)
            return await self.knowledge.run_tool(caller.user_id, tool_input, unreviewed)
        if node_id == INVENTORY_NODE_ID and self.inventory is not None:
            return await self.inventory.run_tool(caller, tool_input)
        if node_id == IDENTITY_NODE_ID and self.identity is not None:
            return await self.identity.run_tool(caller, tool_input)
        if node_id == TOPCOAT_NODE_ID and self.topcoat is not None:
            return await self.topcoat.run_tool(caller, capability, tool_input)
        if node_id == GITHUB_NODE_ID and self.github is not None:
            # a call of the hub's own tool goes to the plug-in once one is there (D105 step 4)
            plugin = await self._github_plugin(caller) if capability == GITHUB_READ else None
            if plugin is None:
                return await self.github.run_tool(caller, capability, tool_input)
            node_id = plugin
        elif (
            capability == GITHUB_READ
            and self.github is not None
            and self.tools.sessions.get(node_id) is None
        ):
            # the plug-in left during the run (stopped, being replaced): another plug-in, else
            # the hub's own tool answers, with its own checks (admin, registered repositories)
            plugin = await self._github_plugin(caller)
            if plugin is None:
                return await self.github.run_tool(caller, capability, tool_input)
            node_id = plugin
        if node_id == PROJECT_NODE_ID and self.project is not None:
            return await self.project.run_tool(caller, capability, tool_input)
        if node_id == MESSAGES_NODE_ID and self.messages is not None:
            return await self.messages.run_tool(caller, capability, tool_input)
        if node_id == WIKI_NODE_ID and self.wiki is not None:
            return await self.wiki.run_tool(caller, capability, tool_input)
        if node_id == KB_NODE_ID and self.kb is not None:
            return await self.kb.run_tool(caller, capability, tool_input)
        if (found := extensions.find_tool(node_id, capability)) is not None:
            return await self._extension_tool(caller, *found, tool_input)
        if node_id == SHEETS_NODE_ID and self.sheets is not None:
            return await self.sheets.run_tool(caller, capability, tool_input)
        if node_id == MODELS_NODE_ID and capability == FIT_CAPABILITY and self.fit is not None:
            return await self.fit.run_tool(caller, tool_input)
        if node_id == MODELS_NODE_ID and self.downloads is not None:
            return await self.downloads.run_tool(caller, tool_input)
        return await self.tools.invoke(
            caller,
            node_id,
            capability,
            tool_input,
            task_id,
            person_url=person_url,
            url_refusal=url_refusal,
            offline=offline,
        )

    async def _extension_tool(
        self,
        caller: Caller,
        ext: extensions.Extension,
        tool: extensions.Tool,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        """Run an extension's read tool (D156) after the checks that are the core's."""
        if caller.application not in ext.applications:
            raise ToolError(403, "forbidden", "application not allowed")
        if (why := extensions.input_problem(tool.input_schema, tool_input)) is not None:
            raise ToolError(400, "bad_input", why)
        output = await tool.run(self.tools.sessionmaker, caller.user_id, tool_input)
        return {
            "ok": True,
            "output": output,
            "at": datetime.now(UTC).isoformat(),
            "bytes": len(str(output)),
        }

    async def _github_plugin(self, caller: Caller) -> uuid.UUID | None:
        """The connected GitHub plug-in node this caller may use, if there is one."""
        plugins = github_plugins(await self.tools.usable_tools(caller))
        return uuid.UUID(plugins[0]["node_id"]) if plugins else None


def github_plugins(usable: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ``github.read`` entries of machines: tool plug-in nodes (D105 step 4, issue #21) that
    replace the hub's virtual GitHub tool while they are connected and switched on."""
    return [
        t
        for t in usable
        if t.get("capability") == GITHUB_READ and t.get("node_id") != str(GITHUB_NODE_ID)
    ]


# the programs that have a template with a tool ceiling (ui/seeds.py)
CEILING_APPLICATIONS = ("chat", "research", "dev", "admin", "project")


class AgentService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        model: ModelPort,
        tools: ToolsAdapter,
        publish: Publish,
        settings: Settings,
        limits: Limits | None = None,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.tools = tools
        self.settings = settings
        self.publish = publish
        self.loop = AgentLoop(sessionmaker, model, tools, publish, limits or Limits.of(settings))
        self.loop.auto_groups = settings.agent_auto_tool_groups
        self.loop.lazy_tools = settings.agent_lazy_tool_groups
        self.loop.settings = settings
        self._running: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._canceled: set[uuid.UUID] = set()
        # batch runs that wait for a sleeping node, and whose they are (:meth:`_node_is_on`)
        self._parked: dict[uuid.UUID, uuid.UUID] = {}
        self.node_poll_seconds = 10.0  # how often a parked run looks whether its node is on
        self._limits: dict[uuid.UUID, Limits] = {}  # per-task limits of this process's lifetime
        self._hooks: dict[uuid.UUID, dict[str, Any]] = {}  # the hooks a block program set
        # a run writes the task's end before it leaves ``_running``; how long a /continue waits
        # for those last lines before it calls the task still running (#114)
        self.tail_wait_seconds = 5.0
        self.coordinator: Any = None  # set by main (E3-08)
        # the gateway behind the model (GatewayModel): a run's lease on its model ends with the run
        # (A2-06); a test model has none
        self.gateway: Gateway | None = getattr(model, "gateway", None)

    # --- entry points, all per user --------------------------------------------------------

    async def start(
        self,
        user: CurrentUser,
        prompt: str,
        model: str | None,
        origin: str = "tasks",
        limits: Limits | None = None,
        scope: dict[str, Any] | None = None,
        kind: str = "single",
        parent_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
        deadline_at: datetime | None = None,
        application: str | None = None,
        capabilities: list[str] | None = None,
        hooks: dict[str, Any] | None = None,
        person_text: str | None = None,
        project_scope: uuid.UUID | None = None,
        screen_read: bool = False,
        project_id: uuid.UUID | None = None,
    ) -> AgentTask:
        """Queue a task. ``origin="chat"``: a check that a chat answer is based on (kept out of the
        Tasks list); ``limits``: this task's own limits (a chat check is short); ``scope``: the
        nodes and tool groups it may use on top of the user's grants (E3-04); ``person_text``:
        what the person wrote themselves (the URLs in it may be fetched without a search hit;
        never text a model wrote, such as earlier answers or a dossier); ``project_scope``: the
        one project a run started from its page may change (the scope its start card showed,
        D83), kept with the task as ``scope["project"]``; ``screen_read``: the block program that
        starts it has read the person's screen, so the task makes no web call (D131, kept as
        ``scope["screen_read"]``, screen_reads.py); ``project_id``: the project whose results the
        task reads (a task run, a review, a planner run): one that holds a result of a run that
        read the screen starts it marked as well (#456; ``project_scope`` counts the same)."""
        if not self.settings.agent_enabled:
            raise AgentError(503, "agent_disabled", "the agent is switched off on this hub")
        if kind == "coordinator" and not self.settings.coordinator_enabled:
            raise AgentError(503, "coordinator_disabled", "the coordinator is switched off")
        scope = await self._within_application(user, application, scope)
        caller = replace(
            Caller.of(user, "agent"),
            application=application,
            allowed_capabilities=frozenset(capabilities) if capabilities is not None else None,
        )
        if not tool_groups.apply_scope(await self.tools.available(caller), scope):
            raise AgentError(
                409,
                "no_capabilities",
                "there is no capability you may run on a connected tool node "
                "(is a tool node connected, and did an admin grant you its capabilities?)",
            )
        async with self.sessionmaker() as db:
            store = AgentStore(db, user.uuid)
            # the checks of a coordinator are bounded by the coordinator's own parallelism
            if parent_id is None and (
                await self.active(store, user.uuid) >= self.settings.agent_max_active_per_user
            ):
                raise AgentError(
                    429, "too_many_tasks", "too many tasks are running; wait or cancel one"
                )
            stored = tool_groups.clean_scope(scope)
            # the mark travels (#440): a task of a conversation that read the screen, or a check
            # of a coordinator that started marked, starts marked too
            if not screen_read and conversation_id is not None:
                screen_read = await screen_reads.conversation_marked(db, user.uuid, conversation_id)
            if not screen_read and parent_id is not None:
                parent = await store.get(parent_id)
                screen_read = bool(parent and (parent.scope or {}).get(screen_reads.SCOPE_KEY))
            # a project's results may carry screen text that reached it from a marked
            # conversation (a request handed on, its review): its runs start marked (#456)
            for project in {p for p in (project_id, project_scope) if p is not None}:
                if not screen_read:
                    screen_read = await screen_reads.project_marked(db, user.uuid, project)
            if project_scope is not None:
                stored = {**(stored or {}), "project": str(project_scope)}
            if screen_read:
                stored = {**(stored or {}), screen_reads.SCOPE_KEY: True}
            if work_repo.measuring():
                stored = {**(stored or {}), work_repo.SCOPE_KEY: work_repo.current()}
            task = await store.create_task(
                prompt,
                model,
                user.starts_as,
                origin,
                stored,
                kind,
                parent_id,
                conversation_id,
                deadline_at,
                application=application,
                capabilities=capabilities,
                person_text=person_text,
            )
            await db.refresh(task)  # server-side columns (updated_at) before the session is gone
        if hooks:
            self._hooks[task.id] = hooks
        if limits is not None:
            self._limits[task.id] = limits
        self._announce(task)
        self._schedule(task.id, user.uuid)
        return task

    async def _within_application(
        self, user: CurrentUser, application: str | None, scope: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """The scope of a task that works for a program, narrowed to that program's tool ceiling
        (app_scope.py); a task of no such program (the task box, a Sheets run, which also reads the
        notes) is narrowed to what the person's profile leaves. Done here, where every task starts,
        so that no way of starting one (a request from a project, the planner, a revision, the API)
        can forget it: a Research task that got every tool of every machine filled a 16k context
        with tool definitions.
        The ceiling only removes; a scope that is narrower stays as it is."""
        async with self.sessionmaker() as db:
            return await self._narrowed(db, user, application, scope)

    @staticmethod
    async def _narrowed(
        db: AsyncSession, user: CurrentUser, application: str | None, scope: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        limit = (
            await app_scope.ceiling(db, user, application)
            if application in CEILING_APPLICATIONS
            else await app_scope.of_profile(db, user)
        )
        if limit is None:
            return scope
        settled = tool_groups.clean_scope(scope) or {
            "nodes": None,
            "groups": None,
            "internet": None,
        }
        return app_scope.cap(settled, limit)

    async def cancel(self, user_id: uuid.UUID, task_id: uuid.UUID) -> AgentTask | None:
        async with self.sessionmaker() as db:
            store = AgentStore(db, user_id)
            task = await store.get(task_id)
            if task is None:
                return None
            if task.status not in ("queued", "running"):
                return task
            self._canceled.add(task_id)
            await store.set_status(task, "canceled", stop_reason="canceled")
            await store.add_step(task, "note", {"text": "canceled by the user"})
            await db.refresh(task)
            self._announce(task)
        running = self._running.get(task_id)
        if running is not None:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
        self._canceled.discard(task_id)
        await self.loop.tell(user_id, task_id, "canceled")
        return task

    async def wait(
        self, user_id: uuid.UUID, task_id: uuid.UUID, seconds: float
    ) -> AgentTask | None:
        """Wait up to ``seconds`` for a queued or running task to end, then the task as
        stored (still running when the time ran out); ``None`` for no such task (D149: the chat
        reads what an order is about before it writes the order)."""
        running = self._running.get(task_id)
        if running is not None:
            # asyncio.wait neither cancels the task nor hides a cancellation of the caller
            await asyncio.wait({running}, timeout=seconds)
        async with self.sessionmaker() as db:
            task = await AgentStore(db, user_id).get(task_id)
            db.expunge_all()
            return task

    async def resume(self, user: CurrentUser, task_id: uuid.UUID) -> AgentTask | None:
        async with self.sessionmaker() as db:
            store = AgentStore(db, user.uuid)
            task = await store.get(task_id)
            if task is None:
                return None
            if not user.is_person and project_scope_of(task.scope) is not None:
                # a run from a project's page writes on the person's click on its scope (D83); an
                # API key neither starts nor continues one
                raise AgentError(
                    403, "person_only", "only the signed-in person can continue this run"
                )
            running = self._running.get(task_id)
            if running is not None and running is not asyncio.current_task() and _resumable(task):
                # the run has written the task's end and is in its last lines (its ``finally``
                # still has to run): wait for it, so that it does not clear the new run's entries
                await asyncio.wait({running}, timeout=self.tail_wait_seconds)
                await db.refresh(task)
            if not _resumable(task) or task_id in self._running:
                raise AgentError(
                    409, "not_resumable", "only a stopped, failed or cut-off task can continue"
                )
            if await self.active(store, user.uuid) >= self.settings.agent_max_active_per_user:
                raise AgentError(
                    429, "too_many_tasks", "too many tasks are running; wait or cancel one"
                )
            # what the person may use now, not when the task began; the role from the account, since
            # the hub also continues tasks by itself
            role = await db.scalar(select(User.role).where(User.id == user.uuid))
            narrowed = await self._narrowed(
                db, replace(user, role=role or "user"), task.application, task.scope
            )
            if narrowed is not None:  # next to the marks and the project the scope also holds
                task.scope = {**(task.scope or {}), **narrowed}
            await store.add_step(
                task,
                "observation",
                {"kind": "note", "text": CONTINUE_TEXT, "evidence": None, "tool": None},
            )
            await store.set_status(
                task, "queued", stop_reason=None, error=None, summary=None, diagnosis=None
            )
            task.finished_at = None
            await db.commit()
            await db.refresh(task)
            self._announce(task)
        self._schedule(task_id, user.uuid)
        return task

    async def recover(self) -> int:
        """Start the tasks a restart interrupted; returns how many. The steps of block programs
        are not started again: their program is gone, they end as "cut by a restart" (X1)."""
        async with self.sessionmaker() as db:
            cut = await cut_by_restart(db)
            pending = await unfinished(db)
        if cut:
            log.warning("agent: %d step(s) of block programs were cut by the restart", cut)
        for task_id, user_id in pending:
            self._schedule(task_id, user_id)
        return len(pending)

    async def shutdown(self) -> None:
        """Stop the runs without touching the tasks: they are picked up again after a restart."""
        running = list(self._running.values())
        for t in running:
            t.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    # --- internals -------------------------------------------------------------------------

    def _announce(self, task: AgentTask) -> None:
        self.publish("agent_task", task_event(task))

    async def _is_coordinator(self, task_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        async with self.sessionmaker() as db:
            task = await AgentStore(db, user_id).get(task_id)
            return task is not None and task.kind == "coordinator"

    async def _is_origin(self, task_id: uuid.UUID, user_id: uuid.UUID, origin: str) -> bool:
        async with self.sessionmaker() as db:
            task = await AgentStore(db, user_id).get(task_id)
            return task is not None and task.origin == origin

    async def _repo_of(self, task_id: uuid.UUID, user_id: uuid.UUID) -> str:
        """The workshop repository the task is about (work_repo.py), from its row and not from
        whoever scheduled it: after a restart, on "continue" and when a node comes back nobody
        around it knows the repository."""
        async with self.sessionmaker() as db:
            task = await AgentStore(db, user_id).get(task_id)
            scope = (task.scope if task is not None else None) or {}
            return work_repo.named(scope.get(work_repo.SCOPE_KEY))

    def _schedule(self, task_id: uuid.UUID, user_id: uuid.UUID) -> None:
        if task_id in self._running:
            return
        self._running[task_id] = asyncio.create_task(
            self._run(task_id, user_id), name=f"agent-{task_id}"
        )

    def at_work(self) -> bool:
        """Whether a run of anybody is at work; one that only waits for a sleeping node is not."""
        return any(task_id not in self._parked for task_id in self._running)

    async def active(self, store: AgentStore, user_id: uuid.UUID) -> int:
        """The person's active tasks. One that waits for a sleeping node uses nothing, so it takes
        no place from the work they start meanwhile (#948)."""
        return await store.count_active() - list(self._parked.values()).count(user_id)

    async def _run_when_node_is_on(
        self,
        task_id: uuid.UUID,
        user_id: uuid.UUID,
        limits: Limits | None,
        hooks: dict[str, Any] | None,
    ) -> None:
        await self._node_is_on(task_id, user_id)
        await self.loop.run(task_id, user_id, limits, hooks)

    async def _node_is_on(self, task_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Hold a batch run while only sleeping nodes could answer it (#948). It wakes none of them
        (#947); it stays "queued" until one is on or ``background_node_wait_seconds`` are over (the
        run then says itself that no model answered). A run the person started may wake its node,
        so it does not wait here. A hub restart starts the wait again (:meth:`recover`)."""
        limit = self.settings.background_node_wait_seconds
        if self.gateway is None or limit <= 0 or may_wake():
            return
        async with self.sessionmaker() as db:
            task = await AgentStore(db, user_id).get(task_id)
            if task is None:
                return
            application, model = task.application, task.model
        until = time.monotonic() + limit
        try:
            while await self._must_wait(task_id, application, model):
                if time.monotonic() >= until:
                    log.info("agent task %s: no node of it came on, it starts", task_id)
                    return
                if task_id not in self._parked:
                    self._parked[task_id] = user_id
                    # a run a restart cut while it ran waits as "queued" too, not as "running"
                    async with self.sessionmaker() as db:
                        store = AgentStore(db, user_id)
                        if await store.requeue(task_id) and (task := await store.get(task_id)):
                            self._announce(task)
                await asyncio.sleep(self.node_poll_seconds)
        finally:
            self._parked.pop(task_id, None)

    async def _must_wait(
        self, task_id: uuid.UUID, application: str | None, model: str | None
    ) -> bool:
        """One look of :meth:`_node_is_on`. A run that already waits goes on waiting while the look
        says nothing about its nodes: background work is paused, or the look itself failed (hours
        of looks must not end with one lost database connection)."""
        if self.gateway is None:
            return False
        waits = task_id in self._parked
        if waits and self.gateway.policy.paused():
            return True
        try:
            off = await self.gateway.resolver.sleeping_for("agent", application, model)
        except Exception:
            log.warning("agent task %s: the look for its node failed", task_id, exc_info=True)
            return waits
        if off and not waits:
            log.info("agent task %s waits for a node: %s asleep", task_id, ", ".join(off))
        return bool(off)

    def waits_for_node(self, task_id: uuid.UUID) -> bool:
        """Whether this run has not begun and only waits for a sleeping node (#948)."""
        return task_id in self._parked

    async def _run(self, task_id: uuid.UUID, user_id: uuid.UUID) -> None:
        # whoever scheduled it (another person's ended run, a restart): the run is its owner's,
        # also before the loop starts (the wait for a sleeping node looks at nodes, D157)
        set_job_context(user_id=user_id)
        try:
            with work_repo.working_on(await self._repo_of(task_id, user_id)):
                if await self._is_coordinator(task_id, user_id) and self.coordinator is not None:
                    await self.coordinator.run(task_id, user_id)
                else:
                    run = self.loop.run
                    if await self._is_origin(task_id, user_id, ORIGIN_BATCH):
                        # a batch run is idle work on its node: a chat request never waits for it
                        # longer than the model call that is running (project_runs.py)
                        run = background_work(self._run_when_node_is_on)
                    await run(task_id, user_id, self._limits.get(task_id), self._hooks.get(task_id))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the loop's own bug must not leave a task "running" forever
            log.exception("agent task %s crashed", task_id)
            ended = False
            with contextlib.suppress(Exception):
                async with self.sessionmaker() as db:
                    store = AgentStore(db, user_id)
                    task = await store.get(task_id)
                    if task is not None and task.status in ("queued", "running"):
                        await store.set_status(
                            task,
                            "failed",
                            stop_reason="internal",
                            error=f"{type(exc).__name__}: {exc}",
                        )
                        ended = True
                        self._announce(task)
            if ended:  # who waits for it hears of this end too (a request, its order, a batch)
                await self.loop.tell(user_id, task_id, "failed")
        finally:
            self._running.pop(task_id, None)
            self._limits.pop(task_id, None)
            self._hooks.pop(task_id, None)
            if self.gateway is not None:  # its model may be unloaded again (A2-06)
                self.gateway.release_lease(task_id)
                if (resolver := getattr(self.gateway, "resolver", None)) is not None:
                    resolver.run_ended(task_id)


def _resumable(task: AgentTask) -> bool:
    """A stopped, failed or cut-off task can continue."""
    return task.status in ("canceled", "failed") or bool(task.status == "done" and task.stop_reason)
