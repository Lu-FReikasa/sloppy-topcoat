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
    """One thing that is open for the person. ``title`` says what a click does; the thing itself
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
    waiting: list[WaitingItem]  # what holds work up: a card, a question back, a finished change
    notices: list[WaitingItem]  # failures and reminders, until they were seen
    suggestions: list[WaitingItem]  # a new Akte, what the memory asks; never counted
    done: list[InboxItemOut]
    reports: list[ReportTopic]


class RunningReason(Answer):
    """For what a piece of work waits: ``node`` (its place on one machine, ``ahead`` before it),
    ``pool`` (the first free one of ``nodes``) or ``machine`` (one that can take it)."""

    code: Literal["node", "pool", "machine"]
    node: str | None = None
    nodes: list[str] | None = None
    ahead: int | None = None


class RunningStop(Answer):
    kind: Literal[
        "task", "program"
    ]  # POST /api/agent/tasks/{id}/cancel | /api/research/runs/{id}/stop
    id: str


class RunningItem(Answer):
    kind: Literal["task", "program", "fix", "digest"]
    ref_id: str
    title: str
    application: str
    since: str | None
    nodes: list[str]  # the machines it works on now
    reason: RunningReason | None
    akte: WaitingAkte | None
    open: dict[str, Any]
    stop: RunningStop | None  # None: it cannot be stopped from here


class MachineLine(Answer):
    name: str
    state: str
    models: list[str]  # loaded now
    busy: bool


class OverviewRunning(Answer):
    running: list[RunningItem]
    machines: list[MachineLine]  # an admin's view; empty for everybody else


class OverviewCount(Answer):
    waiting: int  # the number in the navigation
    notices: int  # failures and reminders: a dot there while it is not 0, never a number
