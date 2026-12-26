"""The typed answers of the memory API (``api/memory.py``): what the view helpers there build."""

from typing import Any

from topcoat_hub.api.answers import Answer


class MemoryItemOut(Answer):
    """One note (``item_view``)."""

    id: str
    text: str
    kind: str
    stage: str
    status: str
    evidence: str
    confidence: float
    reliability: float
    usefulness: float
    halflife_days: float
    last_verified_at: str | None
    verified_count: int
    expires_at: str | None
    verify_with: Any  # written by hand or by a migration, never by the hub: any JSON
    recalled_count: int
    used_count: int
    last_used_at: str | None
    feedback_positive: int
    feedback_negative: int
    core: bool
    scope: str
    application: str | None
    tags: list[str]
    example: str | None
    weak: bool
    subject: str | None  # #945: the machine a device fact is about
    subject_node_id: str | None
    source_type: str
    source_ref: dict[str, Any]
    version: int
    confirmed_count: int
    last_confirmed_at: str | None
    disputed_with: str | None
    superseded_by: str | None
    embedder: str | None
    created_at: str | None
    updated_at: str | None


class MemoryVersionOut(Answer):
    version: int
    source: dict[str, Any]
    text: str
    status: str
    evidence: str
    confidence: float
    reason: str
    actor: str
    created_at: str | None


class MemoryItemWithVersions(MemoryItemOut):
    versions: list[MemoryVersionOut]


class MemoryItemUndone(MemoryItemOut):
    """A taken-back note and the ids of the notes that are active again."""

    restored: list[str]


class MemoryQuestionOut(Answer):
    """A clarification question; ``candidates``, ``question``, ``observed`` and ``program`` come
    from the stored context as it was written."""

    id: str
    topic: str
    origin: str
    status: str
    candidates: list[Any]
    question: Any
    observed: Any
    program: Any
    resolution: str | None
    created_at: str | None
    answered_at: str | None


class AnswerSummary(Answer):
    """What answering a question did: the note that is right now, when there is one."""

    question_id: str
    note_id: str | None = None


class MemoryRunOut(Answer):
    id: str
    kind: str
    trigger: str
    status: str
    stats: dict[str, Any]
    started_at: str | None
    finished_at: str | None


class EmbedderInfo(Answer):
    id: str
    transitional: bool


class DigestStatus(Answer):
    running: int
    waiting: int


class RunList(Answer):
    runs: list[MemoryRunOut]


class HalflifeDays(Answer):
    person: float
    preference: float
    operational: float
    volatile: float


class ArchiveRule(Answer):
    usefulness: float
    reliability: float
    idle_days: float


class CareSettings(Answer):
    """The numbers the care works with (``care_settings``)."""

    hour: int
    interval_seconds: float
    halflife_days: HalflifeDays
    volatile_ttl_hours: float
    check_threshold: float
    archive: ArchiveRule
    max_notes: int


class CareState(Answer):
    running: bool
    runs: list[MemoryRunOut]
    settings: CareSettings


class MemoryPage(Answer):
    """``GET /api/memory``: the notes and everything the memory page shows beside them."""

    items: list[MemoryItemOut]
    applications: dict[str, int]
    counts: dict[str, int]
    purgeable: int
    blocked: int
    enabled: bool
    embedder: EmbedderInfo
    questions: list[MemoryQuestionOut]
    kinds: dict[str, int]
    running: bool
    runs: list[MemoryRunOut]
    reviews: RunList
    digest: DigestStatus
    care: CareState


class ReportNote(Answer):
    id: str
    text: str
    status: str
    application: str | None


class MemoryReportOut(Answer):
    id: str
    kind: str
    recipient: str
    sender: str | None
    topic: str
    status: str
    reason: str
    message: str
    decision: dict[str, Any]
    created_at: str | None
    decided_at: str | None
    a: ReportNote | None
    b: ReportNote | None


class MemoryReports(Answer):
    reports: list[MemoryReportOut]


class ReportSeen(Answer):
    id: str
    status: str


class EffectiveTag(Answer):
    """What a tag hands down after inheritance."""

    responsible: str
    sensitive: bool
    released: list[str]


class MemoryTagOut(Answer):
    id: str
    parent_id: str | None
    name: str
    description: str
    responsible: str | None
    sensitive: bool | None
    released: list[str] | None
    effective: EffectiveTag
    created_by: str
    reviewed: bool
    root: bool
    notes: int


class MemoryTagTree(Answer):
    """The whole tag tree, flat (``tree_view``)."""

    tags: list[MemoryTagOut]
    programs: list[str]
    responsible: list[str]
    max_depth: int


class SortSuggestion(Answer):
    id: str
    text: str
    kind: str
    current: str | None
    suggested: str


class SortSuggestions(Answer):
    suggestions: list[SortSuggestion]


class DigestQueued(Answer):
    """How many chats were queued for the digest (a count, not a flag)."""

    started: int


class Moved(Answer):
    moved: int


class Forgotten(Answer):
    forgotten: int


class Purged(Answer):
    purged: int
