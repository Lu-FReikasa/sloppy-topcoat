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
        "review",  # a task's work waits for a look; nothing but the way there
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
    before: str | None = None  # the title of the work that has the machine now


class RunningStop(Answer):
    """What ends it: POST /api/agent/tasks/{id}/cancel, /api/research/runs/{id}/stop or
    /api/chat/messages/{id}/stop."""

    kind: Literal["task", "program", "answer"]
    id: str


class RunningStep(Answer):
    """What the machines do for it now; ``working`` without a node is a tool or the hub itself."""

    code: Literal["working", "loading", "waking", "queued"]
    node: str | None = None


class RunningItem(Answer):
    # answer: in a chat; chore: the hub's own work; node: what a node runs on its own
    kind: Literal["answer", "task", "program", "fix", "digest", "chore", "node"]
    ref_id: str
    title: str
    application: str
    since: str | None
    nodes: list[str]  # the machines it works on now
    reason: RunningReason | None
    akte: WaitingAkte | None
    open: dict[str, Any]
    stop: RunningStop | None  # None: it cannot be stopped from here
    step: RunningStep | None
    origin: Literal["chat", "person", "hub"]  # hub: nobody waits for it
    ended: Literal["done", "failed", "stopped"] | None  # for half a minute after its end
    percent: int | None
    detail: str | None  # the raw names behind the line: a model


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


class TaskTurn(Answer):
    turn: Literal["click", "answer", "running", "stuck", "look", "idle", "done"]
    # the number of the unfinished entry an idle task waits for
    waits_for: str | None
    # where a click or an answer is given; none for a proposal: its card is in "Waiting for you"
    entry: str | None


class OverviewTurns(Answer):
    """Whose turn it is on each task of one Akte, by task id."""

    turns: dict[str, TaskTurn]
    elsewhere: int
