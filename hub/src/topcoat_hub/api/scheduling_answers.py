"""The typed answers of the scheduling API (``api/scheduling.py``): what its views build.

Documents the hub stores or another module shapes (a row of the table, the chat policy, probe
results, a model's profile) stay loose maps here; their own modules check them on the way in."""

from typing import Any

from topcoat_hub.api.answers import Answer


class SchedulingNode(Answer):
    id: str
    name: str
    state: str
    connected: bool
    kind: str
    loaded: list[str]
    models: list[str]
    families: list[str]


class PolicyChange(Answer):
    """One change of the node policy (``policy_history``): a unified diff of the two states."""

    id: int
    at: str | None
    by: str | None
    kind: str
    reason: str
    diff: list[str]


class PolicyHistory(Answer):
    """``GET /api/scheduling/policy-history``, newest first."""

    changes: list[PolicyChange]


class SchedulingEvent(Answer):
    """One entry of the in-memory history of scheduling changes (``SchedulingLog``)."""

    ts: str
    kind: str
    actor: str
    detail: str
    ok: bool


class SchedulingView(Answer):
    """``GET /api/scheduling`` and every change of the policy that answers with it."""

    embedding_model: str
    embedding_choices: list[str]
    nodes: list[SchedulingNode]
    paused_until: str | None
    customised: bool
    history: list[SchedulingEvent]


class RowPreview(Answer):
    """What a row of the table would use now, and why (``why`` is a code for the GUI's words)."""

    model: str | None
    node: str | None
    reason: str
    why: str
    why_args: dict[str, Any]


class ApplicationTable(Answer):
    keys: list[str]
    system_keys: list[str]
    channel_keys: list[str]
    priorities: list[str]
    rows: dict[str, dict[str, Any]]
    preview: dict[str, RowPreview]
    house_rows: list[str]


class PoolModel(Answer):
    name: str
    loaded: bool
    available: bool
    kinds: list[str]
    tags: list[str]
    kinds_source: str
    kinds_found: list[str]
    kinds_found_source: str
    capabilities: dict[str, bool | None]
    profile: dict[str, str]
    size_mb: int | None
    tps: float | None


class PoolNode(Answer):
    node: str
    node_id: str
    connected: bool
    restricted: bool
    max_loaded: int | None
    house: str | None
    house_rank: int | None
    worker: bool
    on_demand: bool
    models: list[PoolModel]


class PoolsView(Answer):
    nodes: list[PoolNode]
    default_model: str | None


class ProbeResults(Answer):
    model: str
    node: str
    results: dict[str, dict[str, Any]]


class ChatPolicyView(Answer):
    """The stored chat policy and what it comes to at each effort level."""

    policy: dict[str, Any]
    levels: dict[str, dict[str, Any]]
    numbers: dict[str, list[int]]


class QualityRow(Answer):
    application: str
    model: str
    looks: int
    ok: int
    hint: int
    error: int
    ok_share: float | None
    floor: float | None
    below_floor: bool


class QualityCounters(Answer):
    days: int
    min_looks: int
    floors: dict[str, float]
    rows: list[QualityRow]


class QualityFloors(Answer):
    floors: dict[str, float]


class MeasurementRow(Answer):
    application: str
    model: str
    node: str
    requests: int
    failed: int
    cancelled: int
    cut_off: int
    waited_seconds: float
    generated_tps: float | None
    prompt_tps: float | None
    cached_share: float | None


class Measurements(Answer):
    days: int
    rows: list[MeasurementRow]


class ChoiceMode(Answer):
    mode: str


class SwitchTotals(Answer):
    requests: int
    loads: int
    switches: int
    review_requests: int
    review_loads: int
    waited_seconds_on_loads: float
    loads_by_work: dict[str, int]
    loads_by_reason: dict[str, int]


class SwitchCell(Answer):
    """Loads and switches of one node on one day."""

    date: str
    node: str
    requests: int
    loads: int
    switches: int
    review_loads: int
    loads_by_work: dict[str, int]


class ModelSwitches(Answer):
    days: int
    choice_mode: str
    totals: SwitchTotals
    cells: list[SwitchCell]
    review_load_share: float | None


class TaskStarted(Answer):
    """A background job started by hand: ``started`` is what its own start answers (the digest
    counts the chats it queued, the others say yes)."""

    started: bool | int
