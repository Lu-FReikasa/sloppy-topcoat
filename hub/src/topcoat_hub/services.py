"""The hub's services, typed (tech debt review 2, finding 06).

``create_app`` (main.py) replaces the app's ``State`` with a ``Services`` and the ``wire_*``
functions fill it while the app starts. ``Services`` *is* the app's state: ``app.state.x`` and
``services(request).x`` are the same object, so a test that swaps ``client.app.state.x`` swaps it
for every reader. Read a service through ``services(request)`` (or ``services_of(app)``): mypy then
knows its type, where ``request.app.state.x`` is ``Any``.

Only the annotations live here; a service the hub builds only when a setting is on (``retention``,
``stuck``, ``handovers``, ``project_tick``) is missing otherwise, exactly as before: read those with
``getattr(..., None)``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from starlette.datastructures import State

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
    from starlette.requests import HTTPConnection

    from topcoat_hub.agent_service import AgentService
    from topcoat_hub.akten_sorter import AktenSorter
    from topcoat_hub.bench.service import BenchService
    from topcoat_hub.blocks.service import BlockService
    from topcoat_hub.chat_digest import ChatDigester
    from topcoat_hub.chat_review import ChatReviewer
    from topcoat_hub.chat_runs import AnswerRuns
    from topcoat_hub.config import Settings
    from topcoat_hub.core import CoreService
    from topcoat_hub.devrepos import DevRepoStore
    from topcoat_hub.embedding import Embedder
    from topcoat_hub.folder_releases import FolderReleases
    from topcoat_hub.gateway import Gateway
    from topcoat_hub.github_access import GitHubService
    from topcoat_hub.handbook_photos import HandbookPhotos
    from topcoat_hub.handover import HandoverService
    from topcoat_hub.identity import IdentityService
    from topcoat_hub.incognito import IncognitoService
    from topcoat_hub.infra_map_service import InfraMapService
    from topcoat_hub.inventory import InventoryService
    from topcoat_hub.issue_fixes import FixService
    from topcoat_hub.knowledge import KnowledgeService
    from topcoat_hub.lab_digest import LabDigests
    from topcoat_hub.live import EventBus, NodeSessions
    from topcoat_hub.live_settings import LiveSettings
    from topcoat_hub.memory import MemoryService
    from topcoat_hub.memory_care_service import MemoryCare
    from topcoat_hub.message_tools import MessageTools
    from topcoat_hub.metrics import NodeMetrics
    from topcoat_hub.model_downloads import DownloadsService
    from topcoat_hub.model_transfers import TransferCoordinator
    from topcoat_hub.nodeauth import ChallengeStore
    from topcoat_hub.oidc import Issuer
    from topcoat_hub.project_runs import RunService
    from topcoat_hub.project_tick import ReminderTick
    from topcoat_hub.project_tools import ProjectTools
    from topcoat_hub.proposals import ProposalService
    from topcoat_hub.protocol import SchemaSet
    from topcoat_hub.queue_watch import QueueWatch
    from topcoat_hub.ratelimit import AddressLimiter
    from topcoat_hub.releases import ReleaseService
    from topcoat_hub.report_knowledge import ReportIndex
    from topcoat_hub.resume_stuck import StuckTaskResumer
    from topcoat_hub.retention import Retention
    from topcoat_hub.scheduling_log import SchedulingLog
    from topcoat_hub.segments import SegmentService
    from topcoat_hub.service import NodeService
    from topcoat_hub.sheets.service import SheetResearchService
    from topcoat_hub.steering import SteeringBoard
    from topcoat_hub.system_updates import SystemUpdateService
    from topcoat_hub.tls import TLSMaterial
    from topcoat_hub.tools import ToolService
    from topcoat_hub.topcoat_self import TopcoatService
    from topcoat_hub.trace_tool import TraceService
    from topcoat_hub.ui.runtime import UiRuntime
    from topcoat_hub.updates import UpdateStore
    from topcoat_hub.voice import VoiceService
    from topcoat_hub.wake import WakeSender


class Services(State):
    """Every service ``create_app`` builds, by the name the routes read it under."""

    # wire_base: settings, database, protocol, live events, limits, updates, TLS
    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    schema_sets: dict[int, SchemaSet]
    schemas: SchemaSet
    bus: EventBus
    sessions: NodeSessions
    challenges: ChallengeStore
    sign_ins: AddressLimiter
    oidc: Issuer | None
    login_starts: AddressLimiter
    pairings: AddressLimiter
    challenge_limit: AddressLimiter
    updates: UpdateStore
    releases_root: Path | None
    tls: TLSMaterial
    metrics: NodeMetrics
    # wire_nodes: nodes, transfers, the gateway, tools, releases
    nodes: NodeService
    transfers: TransferCoordinator
    scheduling_log: SchedulingLog
    gateway: Gateway
    tools: ToolService
    folder_releases: FolderReleases  # D137
    sheet_research: SheetResearchService
    releases: ReleaseService
    wake: WakeSender
    # wire_knowledge: memory, knowledge and the read-only sources of the agent
    embedder: Embedder
    memory: MemoryService
    knowledge: KnowledgeService
    inventory: InventoryService
    system_updates: SystemUpdateService  # D159
    infra_map: InfraMapService  # D154
    identity: IdentityService
    topcoat_self: TopcoatService
    devrepos: DevRepoStore
    trace: TraceService
    github: GitHubService
    # wire_agents: the agent, projects, fixes, proposals
    downloads: DownloadsService
    project_tools: ProjectTools
    message_tools: MessageTools
    agents: AgentService
    project_runs: RunService
    fixes: FixService
    proposals: ProposalService
    steering: SteeringBoard
    live: LiveSettings
    # wire_chat: incognito, voice, programs, answers, reviews, digests
    incognito: IncognitoService
    voice: VoiceService
    blocks: BlockService
    bench: BenchService
    core: CoreService
    ui: UiRuntime
    runs: AnswerRuns
    reviewer: ChatReviewer
    digester: ChatDigester
    akten_sorter: AktenSorter
    segments: SegmentService
    memory_care: MemoryCare
    lab_digests: LabDigests
    handbook_photos: HandbookPhotos
    queue_watch: QueueWatch
    report_index: ReportIndex
    # only when their setting is on (see the module text)
    retention: Retention
    stuck: StuckTaskResumer
    handovers: HandoverService
    project_tick: ReminderTick


def services_of(app: FastAPI | Any) -> Services:
    """The typed services of an app (its ``state``, built by ``create_app``)."""
    return cast(Services, app.state)


def services(request: HTTPConnection) -> Services:
    """The typed services of the app serving ``request`` (a request or a WebSocket)."""
    return cast(Services, request.app.state)
