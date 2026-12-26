"""The typed answers of the core routes in ``api/core.py``: the parts of the core block, its
notes, the system rules and the proposals waiting for a click.

A note is the memory router's ``MemoryItemOut`` (``api.memory.item_view``). A proposal's evidence
and diff are stored JSON and stay loose maps."""

from typing import Any

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.memory_answers import MemoryItemOut


class ProposalOut(Answer):
    """A proposed change of the core (``core.proposal_view``)."""

    id: str
    action: str
    kind: str
    text: str
    example: str | None
    core: bool
    weak: bool
    reason: str
    evidence: dict[str, Any]
    diff: dict[str, Any]
    target_id: str | None
    origin: str
    status: str
    created_at: str | None
    decided_at: str | None


class CoreNote(MemoryItemOut):
    in_core: bool


class PartBudget(Answer):
    budget: int
    used: int


class Budget(Answer):
    total: int
    used: int
    context: int
    parts: dict[str, PartBudget]
    cut: list[str]
    examples_dropped: bool


class SystemRule(Answer):
    id: str
    lang: str | None
    text: str
    version: int


class RecentChat(Answer):
    id: str
    title: str
    day: str
    statements: list[str]


class CoreOverview(Answer):
    budget: Budget
    rules: list[CoreNote]
    profile: list[CoreNote]
    household: list[CoreNote]
    # what was removed and can be brought back; the household's for an admin only
    removed: list[MemoryItemOut]
    household_removed: list[MemoryItemOut]
    system: list[SystemRule]
    recent: list[RecentChat]
    proposals: list[ProposalOut]
    preview: str
    admin: bool


class SystemRuleSaved(Answer):
    id: str
    lang: str
    text: str
    version: int


class SystemVersion(Answer):
    version: int
    text: str
    actor: str
    reason: str
    created_at: str | None


class ProposalAccepted(Answer):
    proposal: ProposalOut
    item: MemoryItemOut | None
