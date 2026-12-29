"""The typed answers of the node routes in ``api/gui.py``.

The hub names the fields of a node's summary (``views.node_summary``); what the node itself reports
(its CPU, GPUs, models, network, voice, runner) is passed on as the node wrote it and stays loose
here: nodes of several versions report it, and the protocol schemas check it on the way in. A
number a node reports keeps its JSON form (``int | float``: 16000 does not become 16000.0)."""

from typing import Any

from pydantic import ConfigDict, Field

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.memory_answers import DigestStatus

Number = int | float


class NodeUpdate(Answer):
    """Signed updates (E2-06): what the node reports and the newest release the hub holds."""

    channel: str | None
    capable: bool
    updater: Any
    updater_version: str | None
    updater_behind: bool
    key_ids: list[Any]
    available: str | None
    newer: bool
    action_allowed: bool


class NodeSummary(Answer):
    id: str
    name: str
    os: str
    arch: str
    state: str
    connected: bool
    last_seen: str | None
    agent_version: str | None
    cpu: Any
    ram_total_mb: Number | None
    ram_used_mb: Number | None
    cpu_util: Number | None
    disk_total_mb: Number | None
    disk_free_mb: Number | None
    network: list[Any]
    addresses: list[Any]
    gpu_problem: Any
    voice: Any
    parts: list[dict[str, Any]]
    allowed_actions: list[str]
    roles: list[str]
    capabilities: list[str]
    gpus: list[dict[str, Any]]
    runner: Any
    models: list[dict[str, Any]]
    loaded: list[dict[str, Any]]
    loading: list[Any]
    update: NodeUpdate


class NodeEvent(Answer):
    id: int
    kind: str
    data: dict[str, Any]
    ts: str | None
    received_at: str | None


class NodeBenchmark(Answer):
    benchmark_id: str
    model: str
    backend: str
    threads: int
    n_gpu_layers: int | None
    pp_tps: float
    tg_tps: float
    ts: str | None


class NodeDetail(NodeSummary):
    config: dict[str, Any]
    config_hash: str
    events: list[NodeEvent]
    benchmarks: list[NodeBenchmark]


class NodeConfig(Answer):
    """The node's desired config (validated against node_config.schema.json) and its hash."""

    config: dict[str, Any]
    config_hash: str


class ConfigChange(NodeConfig):
    changed: bool


class Work(Answer):
    """A request or load running now (``Gateway.activity``), with what it is for when known."""

    model_config = ConfigDict(extra="allow")

    node: str
    model: str
    kind: str
    seconds: int


class Queued(Answer):
    chat: int
    answer: int
    idle: int


class NodeOwnWork(Answer):
    """What a node runs on its own (#831): ``kind`` is ``benchmark``, ``download``,
    ``transfer`` or ``load``; the other fields depend on it (node_work.py)."""

    model_config = ConfigDict(extra="allow")

    kind: str
    model: str | None = None
    seconds: int | None = None
    percent: int | None = None


class RunningToolCall(Answer):
    capability: str
    via: str
    task_id: str | None
    seconds: int


class LastToolCall(Answer):
    capability: str
    via: str
    task_id: str | None
    ok: bool
    code: str | None
    at: str | None
    duration_ms: int | None


class ActivityNode(Answer):
    name: str
    state: str
    # serves models (role gpu): the overview's first group; the others are tools nodes (#831)
    compute: bool
    work: list[Work]
    queued: Queued
    waiting: list[dict[str, Any]]
    node_work: list[NodeOwnWork]
    tool_calls_running: list[RunningToolCall]
    # tools nodes only: the newest audited calls
    tool_calls: list[LastToolCall] | None = None


class StandingRole(Answer):
    key: str
    model: str | None
    node: str | None


class Activity(Answer):
    nodes: list[ActivityNode]
    roles: list[StandingRole]
    background_nodes: list[str]
    digest: DigestStatus
    pool_waiting: list[dict[str, Any]]


class ActionResult(Answer):
    """The node's ``action_result`` body (proto/v1/action_result.schema.json); ``error`` only when
    ``ok`` is false (use the route's ``response_model_exclude_unset``)."""

    ok: bool
    result: Any = None
    error: dict[str, Any] | None = None


class Renamed(Answer):
    id: str
    from_: str = Field(alias="from")
    to: str
    rewritten: dict[str, int]


class NodePerson(Answer):
    id: str
    name: str
    shared: bool


class NodeAccess(Answer):
    owner_id: str | None
    owner_name: str | None
    # False for another person's machine: only its owner changes who may use it (D157)
    can_change: bool
    users: list[NodePerson]


class WakeSent(Answer):
    sent: int
    broadcast: str
    port: int
