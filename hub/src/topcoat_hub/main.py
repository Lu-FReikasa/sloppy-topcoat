"""FastAPI application factory. Run with ``uvicorn topcoat_hub.main:app``."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select

from topcoat_hub import (
    __version__,
    agent_contract,
    clock,
    extensions,
    folder_releases,
    hub_log,
    node_rename,
    oidc,
    order_events,
    output_schemas,
    persona_plugins,
    plugin_registry,
    project_events,
    prompt_filter,
    restart_sweep,
    search_gate,
    tls,
    web_access,
)
from topcoat_hub.agent_loop import Limits
from topcoat_hub.agent_precheck import PreAnswerCheck
from topcoat_hub.agent_service import AgentService, GatewayModel, ToolsAdapter
from topcoat_hub.akten_sorter import AktenSorter
from topcoat_hub.api import agent as agent_api
from topcoat_hub.api import artifacts as artifacts_api
from topcoat_hub.api import assets as assets_api
from topcoat_hub.api import bench as bench_api
from topcoat_hub.api import blocks as blocks_api
from topcoat_hub.api import chat, core, dev_repos, gui, keys, memory, node, v1
from topcoat_hub.api import checks as checks_api
from topcoat_hub.api import folder_releases as folder_releases_api
from topcoat_hub.api import handbook as handbook_api
from topcoat_hub.api import handovers as handovers_api
from topcoat_hub.api import identity as identity_api
from topcoat_hub.api import inbox as inbox_api
from topcoat_hub.api import incognito as incognito_api
from topcoat_hub.api import infra_map as infra_map_api
from topcoat_hub.api import inventory as inventory_api
from topcoat_hub.api import kb as kb_api
from topcoat_hub.api import knowledge as knowledge_api
from topcoat_hub.api import lab_digest as lab_digest_api
from topcoat_hub.api import machines as machines_api
from topcoat_hub.api import mandates as mandates_api
from topcoat_hub.api import messages as messages_api
from topcoat_hub.api import metrics as metrics_api
from topcoat_hub.api import model_transfers as model_transfers_api
from topcoat_hub.api import overview as overview_api
from topcoat_hub.api import params as params_api
from topcoat_hub.api import personas as personas_api
from topcoat_hub.api import plugins as plugins_api
from topcoat_hub.api import project as project_api
from topcoat_hub.api import project_export as project_export_api
from topcoat_hub.api import releases as releases_api
from topcoat_hub.api import reports as reports_api
from topcoat_hub.api import research as research_api
from topcoat_hub.api import reviews as reviews_api
from topcoat_hub.api import scheduling as scheduling_api
from topcoat_hub.api import sheet_scope as sheet_scope_api
from topcoat_hub.api import sheets as sheets_api
from topcoat_hub.api import signin as signin_api
from topcoat_hub.api import system_updates as system_updates_api
from topcoat_hub.api import theme_workshop as theme_workshop_api
from topcoat_hub.api import tools as tools_api
from topcoat_hub.api import ui as ui_api
from topcoat_hub.api import updates as updates_api
from topcoat_hub.api import voice as voice_api
from topcoat_hub.api import vorhaben as vorhaben_api
from topcoat_hub.api import wiki as wiki_api
from topcoat_hub.auth import sign_in_limiter
from topcoat_hub.bench.service import BenchService
from topcoat_hub.blocks.service import BlockService
from topcoat_hub.chat_digest import ChatDigester
from topcoat_hub.chat_review import ChatReviewer
from topcoat_hub.chat_runs import AnswerRuns, sweep_interrupted
from topcoat_hub.config import Settings, get_settings
from topcoat_hub.coordinator import Coordinator
from topcoat_hub.core import CoreService
from topcoat_hub.core_mirror import Mirror
from topcoat_hub.db import make_engine, make_sessionmaker
from topcoat_hub.devrepos import DevRepoStore
from topcoat_hub.embedding import AutoEmbedder, make_embedder
from topcoat_hub.gateway import Gateway, drain_background, spawn
from topcoat_hub.github_access import GitHubService
from topcoat_hub.gui_files import GuiFiles
from topcoat_hub.handbook_photos import HandbookPhotos
from topcoat_hub.handover import HandoverService
from topcoat_hub.identity import IdentityService
from topcoat_hub.incognito import IncognitoService
from topcoat_hub.infra_map_service import InfraMapService
from topcoat_hub.inventory import InventoryService
from topcoat_hub.issue_fixes import FixService
from topcoat_hub.job_log import JobLog
from topcoat_hub.kb_tools import KbTools
from topcoat_hub.knowledge import KnowledgeService
from topcoat_hub.lab_digest import LabDigests
from topcoat_hub.live import EventBus, NodeSessions
from topcoat_hub.live_settings import LiveSettings
from topcoat_hub.memory import MemoryService
from topcoat_hub.memory_care_service import MemoryCare
from topcoat_hub.memory_store import sweep_orphaned_runs
from topcoat_hub.message_service import TASK_ENDED, MessageService
from topcoat_hub.message_tools import MessageTools
from topcoat_hub.metrics import NodeMetrics
from topcoat_hub.model_downloads import DownloadsService
from topcoat_hub.model_fit_tool import FitService
from topcoat_hub.model_transfers import TransferCoordinator
from topcoat_hub.models import Node
from topcoat_hub.nodeauth import ChallengeStore
from topcoat_hub.project_check import SecondLook
from topcoat_hub.project_events import SYSTEM
from topcoat_hub.project_knowledge import ProjectReportIndex
from topcoat_hub.project_revise import Reviser
from topcoat_hub.project_runs import RunService, batch_places
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.project_tick import ReminderTick
from topcoat_hub.project_tools import ProjectTools
from topcoat_hub.proposals import ProposalService
from topcoat_hub.protocol import PROTOCOL_VERSION, load_schema_sets
from topcoat_hub.queue_watch import QueueWatch
from topcoat_hub.ratelimit import AddressLimiter
from topcoat_hub.releases import ReleaseService
from topcoat_hub.report_knowledge import ReportIndex
from topcoat_hub.report_topics import TopicSorter
from topcoat_hub.resident_keeper import ResidentKeeper
from topcoat_hub.resume_stuck import StuckTaskResumer
from topcoat_hub.retention import Retention
from topcoat_hub.scheduling_log import SchedulingLog
from topcoat_hub.secretbox import SecretBox
from topcoat_hub.security_headers import SecurityHeaders
from topcoat_hub.segments import SegmentService
from topcoat_hub.service import NodeService
from topcoat_hub.services import Services, services_of
from topcoat_hub.sheet_tools import SheetTools
from topcoat_hub.sheets.service import SheetResearchService
from topcoat_hub.steering import SteeringBoard
from topcoat_hub.system_updates import SystemUpdateService
from topcoat_hub.tools import ToolService
from topcoat_hub.topcoat_self import TopcoatService
from topcoat_hub.trace_tool import TraceService
from topcoat_hub.ui.runtime import build_runtime
from topcoat_hub.ui.seeds import ensure_builtin as ensure_ui_builtin
from topcoat_hub.updates import UpdateStore, parse_keys
from topcoat_hub.voice import VoiceService
from topcoat_hub.wake import UdpWakeSender, demand_waker
from topcoat_hub.wiki_tools import WikiTools
from topcoat_hub.work_signal import WorkSignal

log = logging.getLogger(__name__)


async def wire_base(app: FastAPI, settings: Settings) -> None:
    """Settings, database, protocol schemas, live events, limits, updates, TLS."""
    s = services_of(app)
    clock.set_hub_zone(settings.hub_timezone)
    engine = make_engine(settings.database_url)
    hub_log.install()  # recent warnings for issues reported from the running hub
    s.settings = settings
    s.engine = engine
    s.sessionmaker = make_sessionmaker(engine)
    s.schema_sets = load_schema_sets(settings.proto_root)
    output_schemas.set_proto_root(settings.proto_root)  # the answer forms of blocks (1.12)
    agent_contract.set_proto_root(settings.proto_root)  # the employees (1.9)
    s.schemas = s.schema_sets[PROTOCOL_VERSION]  # current version
    s.bus = EventBus()
    bus = s.bus
    # every committed change to a project reaches the person's open pages (project_events.py)
    project_events.on_change = lambda user, project: bus.publish(
        "project_changed", {"project_id": project, "_user": user}
    )
    # an order that was made or moved on: its work card in the chat (order_events.py)
    order_events.on_change = lambda order: bus.publish("order_changed", order)
    s.sessions = NodeSessions()
    s.challenges = ChallengeStore()
    # per-address limits before the caller is known (ratelimit.py)
    s.sign_ins = sign_in_limiter()
    # sign-in with OIDC (D130); None when TOPCOAT_OIDC_ISSUER is empty
    s.oidc = oidc.issuer_of(settings)
    s.login_starts = AddressLimiter(signin_api.LOGIN_STARTS_PER_MINUTE, 60.0)
    s.pairings = AddressLimiter(node.PAIRINGS_PER_MINUTE, 60.0)
    s.challenge_limit = AddressLimiter(node.CHALLENGES_PER_MINUTE, 60.0)
    s.updates = UpdateStore(
        settings.update_dir, parse_keys(settings.update_pubkeys), settings.update_keep
    )
    release_root = settings.release_dir or (
        settings.update_dir / ".builds" if settings.update_dir else None
    )
    s.releases_root = release_root
    s.tls = tls.prepare(settings)
    if not s.tls.enabled:
        log.warning(
            "TOPCOAT_TLS_MODE=off: plain HTTP. Only run it like this behind a reverse proxy "
            "that terminates TLS, or in tests"
        )
    s.metrics = NodeMetrics()


async def wire_nodes(app: FastAPI, settings: Settings) -> None:
    """Nodes, model transfers, the gateway, the tool service, releases, wake-up."""
    s = services_of(app)
    s.nodes = NodeService(s.sessionmaker, s.bus, s.sessions)
    s.nodes.updates = s.updates
    s.transfers = TransferCoordinator(
        s.sessionmaker,
        s.sessions,
        s.bus,
        action_timeout_seconds=settings.action_timeout_seconds,
        timeout_seconds=settings.model_transfer_timeout_seconds,
    )
    s.nodes.transfers = s.transfers
    s.scheduling_log = SchedulingLog()
    s.gateway = Gateway(s.sessionmaker, s.sessions, settings)
    s.gateway.on_work = WorkSignal(lambda: s.bus.publish("work", {}))
    s.gateway.job_log = JobLog(s.sessionmaker)
    s.gateway.residents = ResidentKeeper(s.gateway)  # D129
    await s.gateway.load_policy()
    s.tools = ToolService(
        s.sessionmaker,
        s.sessions,
        settings,
        # nothing private goes into a web search or URL, whoever makes the call
        web_access.make_guard(web_access.private_names_of(s.sessionmaker, settings)),
    )
    s.tools.search_gate = search_gate.SearchGate.from_settings(settings)
    s.tools.gateway = s.gateway  # desktop.capture: a vision model looks at the window (#323)
    # a one-off folder release (D137): sent to the node with its config, never stored there
    s.folder_releases = folder_releases.FolderReleases(
        s.sessionmaker, push=s.nodes.push_stored, publish=s.bus.publish
    )
    s.nodes.release_roots = s.folder_releases.roots
    s.tools.releases = s.folder_releases
    # the research profile "sheets": its web goes through a node like any other call
    s.sheet_research = SheetResearchService(s.sessionmaker, s.tools, s.gateway)
    s.releases = ReleaseService(
        s.sessionmaker,
        s.tools,
        s.updates,
        s.releases_root,
        settings.release_step_timeout_seconds,
        settings.rollout_node,
    )
    s.wake = UdpWakeSender()
    # a request for the house model of a sleeping node wakes it (plan step 1.7); the sender is
    # looked up on each wake, so a test can swap it
    s.gateway.waker = demand_waker(s.sessionmaker, s.nodes, _LateSender(app), settings)


async def wire_knowledge(app: FastAPI, settings: Settings) -> asyncio.Task[None] | None:
    """Embedder, memory, knowledge and the read-only sources of the agent.

    Returns the embedder's watch task (or None), which the lifespan ends."""
    s = services_of(app)
    s.embedder = make_embedder(s.gateway, settings.embedding_model, settings.embedding_auto)
    s.memory = MemoryService(s.sessionmaker, s.gateway, settings, s.embedder)
    embedder_watch = None
    if isinstance(s.embedder, AutoEmbedder):
        log.warning(
            "memory: transitional hashing embedder (no embedding model configured); it "
            "becomes %s by itself once a node serves it, or set TOPCOAT_EMBEDDING_MODEL",
            s.embedder.preferred,
        )
        s.embedder.on_switch = lambda _name: s.knowledge.embedder_switched()
        if settings.embedding_watch_seconds > 0:
            embedder_watch = asyncio.create_task(s.embedder.watch(settings.embedding_watch_seconds))
    elif s.embedder.id.startswith("hashing"):
        log.warning(
            "memory: transitional hashing embedder (TOPCOAT_EMBEDDING_AUTO is off); set "
            "TOPCOAT_EMBEDDING_MODEL once an embedding model is served through the gateway"
        )
    s.knowledge = KnowledgeService(s.sessionmaker, s.tools, s.embedder, settings)
    # what runs on which node, read on a timer and kept with its age (E3-10)
    s.inventory = InventoryService(
        s.sessionmaker,
        s.tools,
        s.sessions,
        settings,
        s.bus.publish,
    )
    # pending updates per node (D159)
    s.system_updates = SystemUpdateService(
        s.sessionmaker, s.tools, s.sessions, settings, s.bus.publish
    )
    s.system_updates.start()
    # the infrastructure map: what hangs where, from the connectors and the nodes (D154)
    s.infra_map = InfraMapService(s.sessionmaker, s.tools, s.sessions)
    # who is in which group and which group opens which app, read from Keycloak (E3-12)
    s.identity = IdentityService(s.sessionmaker, s.tools, settings)
    # Topcoat as a read-only tool of the assistant: guide, own chats and settings, servers
    s.topcoat_self = TopcoatService(s.sessionmaker, s.tools, settings)
    # GitHub as a read-only tool (admin only, needs a token and a repository)
    secret_box = SecretBox(settings.secret_dir or settings.tls_dir)
    s.devrepos = DevRepoStore(s.sessionmaker, secret_box, settings)
    # how an answer was handled + the file reader's `repo.show` (development program only)
    s.trace = TraceService(s.sessionmaker, secret_box, s.devrepos)
    s.topcoat_self.trace = s.trace
    # the dev workshop gets the repository of a repo.* call from here
    s.tools.repo_spec = s.devrepos.call_spec
    # the screen-read mark of each repository's scratch copy (D131, #477)
    s.tools.worktrees = s.devrepos
    # the person's own steps on local repositories run through the tool service (D76)
    s.devrepos.tools = s.tools
    # its search text passes the same private-data check as a web query
    s.github = GitHubService(settings, s.devrepos, s.tools.input_guard)
    return embedder_watch


async def wire_agents(app: FastAPI, settings: Settings) -> None:
    """The agent, project runs, fixes, proposals, steering, live settings."""
    s = services_of(app)
    # the project agent's tools: its own rows only (PPH-01b)
    s.downloads = DownloadsService(s.sessionmaker)  # the nodes' model downloads (D134 S2)
    s.project_tools = ProjectTools(s.sessionmaker, settings.hub_timezone)
    s.message_tools = MessageTools(s.sessionmaker, settings.hub_timezone)
    s.agents = AgentService(
        s.sessionmaker,
        GatewayModel(s.gateway, s.sessionmaker, settings),
        ToolsAdapter(
            s.tools,
            s.knowledge,
            s.inventory,
            s.identity,
            s.topcoat_self,
            s.github,
            project=s.project_tools,
            messages=s.message_tools,
            browser_shot=settings.browser_shot_allowed,
            wiki=WikiTools(s.sessionmaker),
            sheets=SheetTools(s.sessionmaker),
            kb=KbTools(s.sessionmaker),
            downloads=s.downloads,
            fit=FitService(s.sessionmaker),  # will a model fit a node (#672)
        ),
        s.bus.publish,
        settings,
    )
    s.project_tools.agents = s.agents  # sent requests join the queue
    s.message_tools.agents = s.agents

    # a project task's run (project_runs.py) starts and ends through the agents of the hub
    s.project_runs = RunService(s.sessionmaker, s.agents, SYSTEM)
    s.project_tools.runs = s.project_runs  # the person's click starts a batch
    # fixes of issues (issue_fixes.py, D103/D104): drafts from runs, applied and rolled out
    s.fixes = FixService(s.sessionmaker, s.tools, settings)
    s.project_runs.fixes = s.fixes
    s.fixes.runs = s.project_runs
    s.fixes.bus = s.bus  # "fix blocked" reaches the inbox at once
    s.fixes.waker = s.gateway.waker  # wake the dev node before applying fixes

    async def _answer_requests(user_id: uuid.UUID, task_id: uuid.UUID, event: str) -> None:
        store = ProjectStore(s.sessionmaker, SYSTEM, settings.hub_timezone)
        requests = MessageService(store, s.agents, s.proposals)
        await requests.on_task_event(user_id, task_id, event)
        if event in TASK_ENDED:  # its place is free: before the batch below takes it
            await requests.start_waiting_reviews(user_id)
        # a finished project task checks its result and starts the next task of its batch
        await s.project_runs.on_task_event(user_id, task_id, event)

    s.agents.loop.lifecycle = _answer_requests  # a finished task answers its request
    # the changes the agent may propose and the user may confirm (E3-01b); off by default
    s.proposals = ProposalService(s.sessionmaker, s.tools, settings, s.bus.publish)
    s.proposals.downloads = s.downloads  # a node action's re-check on the click (D134 S2)
    s.proposals.releases = s.folder_releases  # D137: the click creates the release
    s.proposals.record_event = s.nodes.record_event
    s.agents.loop.proposals = s.proposals
    s.message_tools.proposals = s.proposals  # a push under a mandate
    # notes and pauses the person sends into a running check (E7-01)
    s.steering = SteeringBoard()
    s.agents.loop.steering = s.steering
    # a second model reads the draft before it goes out, for work where a mistake costs most
    s.agents.loop.precheck = PreAnswerCheck(s.gateway, settings)
    # a result of a project task is confirmed by another node before review (project_check.py)
    s.project_runs.second_look = SecondLook(s.gateway, settings)
    # a row it does not confirm goes back to an author model with the reason (project_revise)
    s.project_runs.reviser = Reviser(s.gateway)

    # a batch runs as many tasks at once as the nodes of their applications have slots
    async def _batch_places(targets: set[str]) -> int:
        gw = s.gateway
        return batch_places(await gw.node_views(), gw.policy, targets)

    s.project_runs.places = _batch_places
    s.project_runs.policy = lambda: s.gateway.policy
    s.proposals.repos = s.devrepos
    # one question, one read-only check per machine, one merged report (E3-08)
    s.agents.coordinator = Coordinator(s.sessionmaker, s.agents, settings)
    # parameters an admin changes while the hub runs (E7-03): the shared Settings object is
    # changed in place; what was copied into an object at start gets a hook
    s.live = LiveSettings(settings, s.sessionmaker)
    s.live.hooks["agent"] = lambda new: setattr(s.agents.loop, "limits", Limits.of(new))
    applied = await s.live.load()
    if applied:
        log.info("live settings: %d value(s) from the database applied", applied)


def wire_akten(s: Services, settings: Settings) -> None:
    """D138 step 5: a measured model files the turns once it is free (no timer, never a wake)."""
    s.akten_sorter = AktenSorter(s.sessionmaker, s.gateway, settings, s.bus, s.digester)
    s.gateway.free_listeners.append(lambda: s.akten_sorter.kick())
    s.sessions.on_connect.append(lambda: s.akten_sorter.kick())


def _wire_voice(app: FastAPI, s: Services) -> None:
    """The live voice asks the agent of the chat (#253) and stops an answer the person cuts off."""
    s.voice.answer = lambda user, conv, text, **kw: chat.voice_turn(app, user, conv, text, **kw)
    s.voice.stop_answer = lambda user_id, message_id: s.runs.stop(user_id, message_id)
    s.voice.route = lambda: s.settings.voice_route
    s.voice.waker = s.gateway.waker  # a talk wakes the node that listens and speaks
    s.voice.wake_timeout = lambda: s.settings.wake_timeout_seconds
    # read when a hand-over starts, so a change of the live setting reaches the next one
    s.voice.background_after = lambda: s.settings.voice_background_after_seconds
    s.voice.hold_ms = lambda: s.settings.voice_route_hold_ms
    s.voice.pause_ms = lambda: s.settings.voice_pause_ms
    s.voice.pronunciation = lambda: s.settings.voice_pronunciation
    s.voice.bus = s.bus


async def wire_chat(app: FastAPI, settings: Settings) -> None:
    """Incognito, voice, programs, answers, reviews, digests, memory care."""
    s = services_of(app)
    s.incognito = IncognitoService(s.gateway, s.tools, s.sessionmaker, settings)
    s.voice = VoiceService(s.sessionmaker, s.tools)
    _wire_voice(app, s)
    # no fill reload of a model while someone talks (D127, speed and residency)
    s.gateway.voice_talking = s.voice.talking
    s.blocks = BlockService(s.gateway, s.agents, s.sessionmaker, settings)
    # a project task may name a program: its check is that program (project_programs.py)
    s.project_runs.blocks = s.blocks
    s.bench = BenchService(s.gateway, s.sessionmaker, settings)
    s.core = CoreService(s.sessionmaker, settings)
    s.ui = build_runtime(settings.proto_root)
    # answers are generated by tasks of the hub, not by the requests that asked (E3-07)
    s.runs = AnswerRuns(s.sessionmaker)
    s.knowledge.mirror = Mirror(s.sessionmaker, s.memory)
    s.reviewer = ChatReviewer(s.sessionmaker, s.gateway, s.memory, settings)
    # a freed node place starts the chats the digester waits with (chat_digest.py: no timer)
    s.gateway.free_listeners.append(lambda: s.digester.kick())
    s.gateway.free_listeners.append(lambda: spawn(s.project_runs.kick_all()))
    # a node that connects after a restart can take the chats that waited for it
    s.sessions.on_connect.append(lambda: s.digester.node_connected())
    # batch runs: a node that joins, or a place that frees, takes the next task of the queue
    s.sessions.on_connect.append(lambda: spawn(s.project_runs.kick_all()))
    # after a restart: the tests that were followed are followed on
    spawn(s.fixes.resume())
    # Akten A8: fixes that passed on the old build are made again once the nodes are back
    s.sessions.on_connect.append(lambda: spawn(s.fixes.rebuild_once()))
    # the dev node comes back after the hub: a followed test run is taken up again then
    s.sessions.on_connect.append(lambda: spawn(s.fixes.resume()))
    s.digester = ChatDigester(
        s.sessionmaker,
        s.gateway,
        s.memory,
        s.reviewer,
        settings,
    )
    s.segments = SegmentService(s.sessionmaker, settings)
    s.memory_care = MemoryCare(
        s.sessionmaker,
        s.gateway,
        s.memory,
        settings,
        digester=s.digester,
    )
    # D133 stage 2: the lab digest reads the machines with no model, while nobody chats
    s.lab_digests = LabDigests(
        s.sessionmaker,
        s.tools,
        s.sessions.is_connected,
        settings,
        idle=lambda: s.memory.activity.idle_for(settings.lab_digest_quiet_seconds),
    )
    wire_handbook_photos(s, settings)


def wire_handbook_photos(s: Services, settings: Settings) -> None:
    """D107: the pictures of the handbook pages, taken by the workshop browser."""

    async def nobody_needs(node_id: uuid.UUID) -> bool:
        """No chat and no agent run (it may want the node's one browser), no fix or other call in
        its workshop, no work of the hub on this node, background work is not paused, and the node
        says that it is free (no game, no pause)."""
        if (
            s.gateway.policy.paused()
            or s.fixes.at_work()
            or s.agents.at_work()
            or any(
                c["capability"].startswith(("repo.", "browser.")) for c in s.tools.running(node_id)
            )
            or not s.memory.activity.idle_for(settings.handbook_pictures_quiet_seconds)
        ):
            return False
        async with s.sessionmaker() as db:
            name = await db.scalar(select(Node.name).where(Node.id == node_id))
        busy = {b["node"] for b in s.gateway.activity()}
        return (
            name is not None
            and name not in busy
            and await s.gateway.node_state(name) == "available"
        )

    s.handbook_photos = HandbookPhotos(
        s.sessionmaker, s.tools, settings, nobody_needs, s.fixes.lent
    )
    s.handbook_photos.start()


async def _settle_unheard(state: Any, settings: Settings) -> None:
    """Take in the ends of requests that nobody heard, for example because the hub went down."""
    store = ProjectStore(state.sessionmaker, SYSTEM, settings.hub_timezone)
    requests = MessageService(store, state.agents, state.proposals)
    if settled := await requests.settle_unheard():
        log.warning("requests: %d end(s) nobody had filed were taken in", settled)


async def _start_waiting_reviews(state: Any, settings: Settings) -> None:
    """The reviews the queue refused before the hub went down."""
    store = ProjectStore(state.sessionmaker, SYSTEM, settings.hub_timezone)
    started = await MessageService(store, state.agents, state.proposals).start_waiting_reviews()
    if started:
        log.info("requests: %d waiting review(s) started", started)


async def _resume_agent_work(state: Any, settings: Settings) -> None:
    """At startup: what the agents had begun, or could not begin, before the hub went down."""
    await _settle_unheard(state, settings)  # before recover(): that files its own ends
    resumed = await state.agents.recover()
    if resumed:
        log.info("agent: continuing %d task(s) a restart interrupted", resumed)
    await _start_waiting_reviews(state, settings)
    if cut_runs := await state.project_runs.settle_cut_runs():
        log.warning("projects: %d program run(s) were cut by the restart", cut_runs)


def _include_machine_views(app: FastAPI) -> None:
    """What the hub shows about the machines: inventory, pending updates, the infrastructure map."""
    for api in (inventory_api, system_updates_api, infra_map_api):
        app.include_router(api.router)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        s = services_of(app)
        await wire_base(app, settings)
        await wire_nodes(app, settings)
        # before anything below can start such work anew
        await restart_sweep.sweep(s.sessionmaker, s.releases)
        embedder_watch = await wire_knowledge(app, settings)
        await wire_agents(app, settings)
        await wire_chat(app, settings)
        wire_akten(services_of(app), settings)
        prompt_filter.remember_settings(settings)
        await s.devrepos.remember_tokens()
        engine = s.engine
        scheduler = None
        if settings.memory_consolidation_interval_seconds > 0:
            scheduler = asyncio.create_task(s.memory.scheduler())
        review_scheduler = None
        if settings.review_enabled and settings.review_tick_seconds > 0:
            review_scheduler = asyncio.create_task(s.reviewer.scheduler())
        care_scheduler = None
        if settings.memory_care_interval_seconds > 0:
            care_scheduler = asyncio.create_task(s.memory_care.scheduler())
        lab_digest_scheduler = None
        if settings.lab_digest_tick_seconds > 0:
            lab_digest_scheduler = asyncio.create_task(s.lab_digests.scheduler())
        inventory_scheduler = None
        if settings.inventory_interval_seconds > 0:
            inventory_scheduler = asyncio.create_task(s.inventory.scheduler())
        release_sweeper = asyncio.create_task(s.folder_releases.scheduler())  # D137
        # the outcomes of roll-outs, from the host's spool (issue_fixes.py, D104)
        rollout_follower = asyncio.create_task(s.fixes.follow_rollouts())
        retention_scheduler = None
        if settings.retention_tick_seconds > 0:
            s.retention = Retention(s.sessionmaker, settings)
            retention_scheduler = asyncio.create_task(s.retention.scheduler())
        stuck_resumer = None
        if settings.agent_enabled and settings.resume_stuck_enabled:
            s.stuck = StuckTaskResumer(s.bus, s.sessionmaker, s.agents, settings)
            s.stuck.start()
            stuck_resumer = s.stuck
        handovers = None
        if settings.agent_enabled:
            s.handovers = HandoverService(
                s.gateway,
                s.agents,
                s.sessionmaker,
                settings,
                s.bus,
                s.incognito.store,
            )
            s.handovers.knowledge = s.knowledge
            s.handovers.start()
            handovers = s.handovers
        project_tick_scheduler = None
        if settings.project_reminder_tick_seconds > 0:
            s.project_tick = ReminderTick(s.sessionmaker, settings)
            project_tick_scheduler = asyncio.create_task(s.project_tick.scheduler())
        # the place of a person's waiting tasks in the queue, on the stream (queue_watch.py)
        s.queue_watch = QueueWatch(
            s.gateway.pool_waiting_jobs, s.sessionmaker, s.bus.publish, working=s.gateway.activity
        )
        queue_watch_task = asyncio.create_task(s.queue_watch.scheduler())
        project_index = ProjectReportIndex(s.sessionmaker, s.knowledge)
        s.report_index = ReportIndex(s.sessionmaker, s.knowledge)

        async def sync_documents() -> int:
            """The reports of the projects and the released research reports, into the person's
            private sources (one step of the background task ``knowledge``)."""
            return await project_index.sync_all() + await s.report_index.sync_all()

        s.knowledge.project_reports = sync_documents
        s.knowledge.dossier_topics = TopicSorter(s.sessionmaker, s.gateway).sync_all
        knowledge_scheduler = None
        if settings.knowledge_reindex_seconds > 0:
            knowledge_scheduler = asyncio.create_task(s.knowledge.scheduler())
        if not settings.dev_admin_token:
            log.warning("TOPCOAT_DEV_ADMIN_TOKEN is empty: the GUI API rejects every request")
        await s.nodes.mark_all_offline()
        swept = await s.transfers.sweep_interrupted()
        if swept:
            log.warning("model transfers: %d were running when the hub went down: failed", swept)
        orphaned = await sweep_orphaned_runs(s.sessionmaker)
        if orphaned:
            log.warning(
                "memory: %d run(s) were running when the hub went down: interrupted", orphaned
            )
        interrupted = await sweep_interrupted(s.sessionmaker)
        if interrupted:
            log.warning(
                "chat: %d answer(s) were running when the hub went down: interrupted", interrupted
            )
        await s.core.ensure_actors()
        written = await ensure_ui_builtin(s.sessionmaker)
        if written:
            log.info("ui: %d built-in workspace(s) or profile(s) written", written)
        # the built-in programs as plug-ins of the registry (D105), after their rows are written
        if registered := await plugin_registry.ensure_builtin(s.sessionmaker):
            log.info("plug-ins: %d built-in program(s) registered or refreshed", registered)
        # the plug-ins the hub ships that are no program (Clipper, #20), and their personas
        if shipped := await plugin_registry.ensure_shipped(s.sessionmaker):
            log.info("plug-ins: %d shipped plug-in version(s) stored", shipped)
        if synced := await persona_plugins.ensure(s.sessionmaker):
            log.info("personas: %d template(s) of plug-ins written", synced)
        # earlier names of renamed nodes still reach them (node_rename.py)
        if aliases := await node_rename.load_aliases(s.sessionmaker):
            log.info("nodes: %d earlier name(s) lead to renamed nodes", aliases)
        try:
            await s.digester.catch_up()
        except Exception:
            log.exception("chat digest: catching up failed")
        try:
            await s.akten_sorter.catch_up()
        except Exception:
            log.exception("akten: catching up failed")
        if settings.agent_enabled:
            await _resume_agent_work(s, settings)
        try:
            yield
        finally:
            await s.releases.shutdown()
            await asyncio.gather(s.transfers.shutdown(), s.devrepos.shutdown())
            s.digester.stop()
            s.akten_sorter.stop()
            await s.blocks.shutdown()
            await s.bench.shutdown()
            await s.agents.shutdown()
            await s.knowledge.shutdown()
            if embedder_watch is not None:
                embedder_watch.cancel()
                await asyncio.gather(embedder_watch, return_exceptions=True)
            if inventory_scheduler is not None:
                inventory_scheduler.cancel()
                await asyncio.gather(inventory_scheduler, return_exceptions=True)
            release_sweeper.cancel()
            await asyncio.gather(release_sweeper, s.handbook_photos.stop(), return_exceptions=True)
            rollout_follower.cancel()
            await asyncio.gather(rollout_follower, return_exceptions=True)
            if lab_digest_scheduler is not None:
                lab_digest_scheduler.cancel()
                await asyncio.gather(lab_digest_scheduler, return_exceptions=True)
            if retention_scheduler is not None:
                retention_scheduler.cancel()
                await asyncio.gather(retention_scheduler, return_exceptions=True)
            if stuck_resumer is not None:
                await stuck_resumer.stop()
            if handovers is not None:
                await handovers.stop()
            queue_watch_task.cancel()
            await asyncio.gather(queue_watch_task, s.system_updates.stop(), return_exceptions=True)
            if project_tick_scheduler is not None:
                project_tick_scheduler.cancel()
                await asyncio.gather(project_tick_scheduler, return_exceptions=True)
            if knowledge_scheduler is not None:
                knowledge_scheduler.cancel()
                await asyncio.gather(knowledge_scheduler, return_exceptions=True)
            if scheduler is not None:
                scheduler.cancel()
                await asyncio.gather(scheduler, return_exceptions=True)
            if care_scheduler is not None:
                care_scheduler.cancel()
                await asyncio.gather(care_scheduler, return_exceptions=True)
            if review_scheduler is not None:
                review_scheduler.cancel()
                await asyncio.gather(review_scheduler, return_exceptions=True)
            # fire-and-forget work (note extraction, a started consolidation or care run, a
            # stopped answer being stored) ends before the engine goes: cancel + await, never drop
            ended = await s.runs.shutdown(settings.shutdown_grace_seconds)
            if ended:
                log.info("chat: %d running answer(s) ended as interrupted", ended)
            cancelled = await drain_background(settings.shutdown_grace_seconds)
            if cancelled:
                log.info(
                    "shutdown: %d background task(s) were still running and were cancelled",
                    cancelled,
                )
            await engine.dispose()

    app = FastAPI(title="sloppy-topcoat hub", version=__version__, lifespan=lifespan)
    app.state = Services()  # the same State, with the services' types (services.py)
    app.add_middleware(SecurityHeaders)
    app.include_router(signin_api.router)
    app.include_router(node.router)
    app.include_router(updates_api.router)
    app.include_router(releases_api.router)
    app.include_router(model_transfers_api.router)
    app.include_router(metrics_api.router)  # before gui: /nodes/metrics is not a node id
    app.include_router(machines_api.router)
    app.include_router(gui.router)
    app.include_router(scheduling_api.router)
    app.include_router(kb_api.router)
    app.include_router(params_api.router)
    app.include_router(blocks_api.router)
    app.include_router(bench_api.router)
    app.include_router(inbox_api.router)
    app.include_router(overview_api.router)
    app.include_router(lab_digest_api.router)
    app.include_router(project_api.router)
    app.include_router(messages_api.router)
    app.include_router(mandates_api.router)
    app.include_router(folder_releases_api.router)
    app.include_router(vorhaben_api.router)
    app.include_router(project_export_api.router)
    app.include_router(incognito_api.router)
    app.include_router(voice_api.router)
    app.include_router(handovers_api.router)
    app.include_router(assets_api.router)
    app.include_router(ui_api.router)
    app.include_router(plugins_api.router)
    app.include_router(theme_workshop_api.router)
    app.include_router(keys.router)
    app.include_router(dev_repos.router)
    app.include_router(chat.router)
    app.include_router(memory.router)
    app.include_router(core.router)
    app.include_router(personas_api.router)
    app.include_router(tools_api.router)
    _include_machine_views(app)
    app.include_router(identity_api.router)
    app.include_router(agent_api.router)
    app.include_router(artifacts_api.router)
    app.include_router(reports_api.router)
    app.include_router(research_api.router)
    app.include_router(sheets_api.router)
    app.include_router(sheet_scope_api.router)
    for ext in extensions.installed():  # D156
        for router in ext.routers:
            app.include_router(router)
    app.include_router(wiki_api.router)
    app.include_router(handbook_api.router)
    app.include_router(wiki_api.project_router)
    app.include_router(reviews_api.router)
    app.include_router(checks_api.router)
    app.include_router(knowledge_api.router)
    app.include_router(v1.router)
    if settings.web_dist.is_dir():
        app.mount("/", GuiFiles(directory=settings.web_dist, html=True), name="web")
    return app


def app() -> FastAPI:
    """Factory for ``uvicorn --factory topcoat_hub.main:app``."""
    logging.basicConfig(level=logging.INFO)
    return create_app()


class _LateSender:
    """Forwards to ``app.state.wake`` at send time (tests replace it with a fake)."""

    def __init__(self, app: Any) -> None:
        self._app = app

    async def send(self, mac: str, broadcast: str, port: int) -> None:
        await self._app.state.wake.send(mac, broadcast, port)
