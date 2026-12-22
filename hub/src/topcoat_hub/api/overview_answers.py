"""The typed answers of the Overview (``api/overview.py``)."""

from typing import Any, Literal

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.core_answers import ProposalOut as MemoryProposalOut
from topcoat_hub.api.inbox_answers import InboxItemOut
from topcoat_hub.api.memory_answers import MemoryQuestionOut
from topcoat_hub.api.project_answers import NodeOut
from topcoat_hub.api.project_run_answers import ChangeSetOut, WaitingFix
from topcoat_hub.api.proposal_answers import Proposal


class WaitingAkte(Answer):
    id: str
    title: str


class WaitingItem(Answer):
    """One thing that waits for the person. ``title`` says what a click does; the thing itself
    stands under one of the last fields, by ``kind``."""

    kind: Literal[
        "proposal",  # an action or change an agent proposes -> proposal
        "release",  # an order, a request or a suggestion of an application -> node
        "change_set",  # prepared changes in the Akten -> change_set
        "fix",  # a fix that passed the workshop -> fix
        "question",  # an employee asks -> node
        "memory_question",  # -> question
        "memory_proposal",  # -> memory_proposal
        "notice",  # a failure or a reminder, until it was seen -> item
    ]
    ref_id: str
    title: str
    summary: str
    application: str
    created_at: str | None
    expires_at: str | None
    akte: WaitingAkte | None
    # {module, props}: the page that owns the thing (empty when there is none)
    open: dict[str, Any]
    proposal: Proposal | None = None
    node: NodeOut | None = None
    change_set: ChangeSetOut | None = None
    fix: WaitingFix | None = None
    question: MemoryQuestionOut | None = None
    memory_proposal: MemoryProposalOut | None = None
    item: InboxItemOut | None = None


class ReportLine(Answer):
    """A finding of a machine's digest; ``times``: in how many of the unread digests it stands."""

    node: str
    text: str
    params: dict[str, Any]
    times: int
    item: str  # the inbox item it came with ("look into it" is asked for the item)
    at: str | None


class ReportTopic(Answer):
    topic: str
    nodes: list[str]
    items: list[str]
    findings: list[ReportLine]


class OverviewOut(Answer):
    waiting: list[WaitingItem]
    done: list[InboxItemOut]
    reports: list[ReportTopic]


class OverviewCount(Answer):
    waiting: int
