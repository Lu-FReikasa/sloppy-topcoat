"""The typed answers of the project routes in ``api/project.py``: projects, nodes, labels,
relations, reminders, saved views, the trash and the notification settings.

The shapes come from ``project_shapes`` (one place for the REST routes and the project agent's
tools).
A node carries some keys only for its kind: a task's run setting and requirements, an iteration
report's place in the chain, a message's envelope, the labels where the route loads them. Those are
optional here and the routes answer with ``response_model_exclude_unset``, so a key the view did not
set stays absent. JSON columns (a project's scope, a repeat rule, a task's run, a message's payload,
a view's config) stay loose maps."""

from typing import Any

from pydantic import Field

from topcoat_hub.api.answers import Answer


class ProjectOut(Answer):
    id: str
    title: str
    description: str
    status: str
    scope: dict[str, Any]
    parent_id: str | None
    favorite: bool
    # D138 step 5: an Akte reports its finished orders (the person's switch)
    report_orders: bool = True
    # D138: a confidential Akte reaches Clipper and its reports only as a pointer
    confidential: bool = False
    color: str | None
    identifier: str | None
    trashed_at: str | None
    revision: int
    created_at: str | None
    updated_at: str | None
    # D138: sits deeper than Ablage/Akte (made before the rule); left where it is, shown flagged
    too_deep: bool = False
    # the system project for messages nobody asked for; the GUI calls it "Not assigned"
    inbox: bool = False


class ProjectList(Answer):
    projects: list[ProjectOut]


class LabelOut(Answer):
    id: str
    title: str
    color: str | None
    description: str


class LabelList(Answer):
    labels: list[LabelOut]


class MessageOut(Answer):
    """What a message adds to its node (``project_shapes.message_view``)."""

    type: str
    from_: str | None = Field(alias="from")
    to: str | None
    chain_id: str | None
    in_reply_to: str | None
    round: int
    state: str | None
    task_id: str | None
    payload: dict[str, Any] | None
    schema_version: int | None
    trust: str | None
    stats: dict[str, Any] | None
    verification: dict[str, Any] | None


class NodeOut(Answer):
    """A node (``project_shapes.node_view``); the optional keys belong to one kind of node."""

    id: str
    project_id: str
    ref: str
    number: str
    parent_id: str | None
    kind: str
    report_kind: str | None
    title: str
    body: str
    status: str | None
    depends_on: list[str]
    start_at: str | None
    due_at: str | None
    end_at: str | None
    priority: int
    percent_done: int
    progress: int
    done_at: str | None
    color: str | None
    estimate_minutes: int | None
    repeat_rule: dict[str, Any] | None
    is_milestone: bool
    favorite: bool
    trashed_at: str | None
    as_of: str | None
    origin_app: str | None
    current: bool
    supersedes_id: str | None
    answer: str | None
    answered_at: str | None
    revision: int
    updated_at: str | None
    # a result of an iterating task
    iteration: int | None = None
    based_on_id: str | None = None
    feedback: str | None = None
    # a task
    requirements: list[dict[str, Any]] | None = None
    iterating: bool | None = None
    application: str | None = None
    mode: str | None = None
    run: dict[str, Any] | None = None
    # where the route loaded them, and a message's envelope
    labels: list[LabelOut] | None = None
    message: MessageOut | None = None


class NodeCompleted(NodeOut):
    reopened: bool


class FoundNode(NodeOut):
    """A node in a list across projects: it names its project."""

    project_title: str


class ProjectTree(Answer):
    project: ProjectOut
    nodes: list[NodeOut]


class NodeSearch(Answer):
    nodes: list[FoundNode]
    total: int
    next_after: int | None


class Trash(Answer):
    projects: list[ProjectOut]
    nodes: list[FoundNode]


class VersionOut(Answer):
    rev: int
    kind: str
    event_id: str | None
    at: str | None


class NodeHistory(Answer):
    versions: list[VersionOut]


class NodeAt(Answer):
    rev: int
    title: str
    body: str


class DiffRun(Answer):
    tag: str
    old: list[str]
    new: list[str]


class NodeDiff(Answer):
    from_: int = Field(alias="from")
    to: int
    title: list[str]
    body: list[DiffRun]


class RelatedNode(Answer):
    id: str
    ref: str
    title: str
    project_id: str


class RelationOut(Answer):
    id: str
    kind: str
    direction: str
    other: RelatedNode
    valid_from: str | None
    valid_to: str | None


class LinkedProject(Answer):
    id: str
    title: str
    parent_id: str | None


class LinkOut(Answer):
    """A link between two projects (D138): ``direction`` ``out`` = this project builds on / refers
    to ``other``, ``in`` = ``other`` builds on / refers to this one."""

    id: str
    kind: str
    direction: str
    other: LinkedProject
    valid_from: str | None
    valid_to: str | None


class LinkList(Answer):
    links: list[LinkOut]


class LinkedConversation(Answer):
    """A conversation that caused lines in the project's Verlauf (D138 step 2)."""

    id: str
    title: str
    application: str | None
    lines: int
    last_at: str


class LinkedConversations(Answer):
    conversations: list[LinkedConversation]


class RelationList(Answer):
    relations: list[RelationOut]


class RelationEnded(Answer):
    id: str
    valid_to: str


class ReminderOut(Answer):
    id: str
    node_id: str
    at: str | None
    relative_to: str | None
    offset_seconds: int | None
    fire_at: str | None
    fired_at: str | None


class ReminderList(Answer):
    reminders: list[ReminderOut]


class NotificationSettings(Answer):
    quiet_start: str | None
    quiet_end: str | None
    digest_hour: int | None


class ViewOut(Answer):
    id: str
    project_id: str | None
    title: str
    type: str
    filter: str
    sort: str
    config: dict[str, Any]
    favorite: bool
    position: int
    builtin: str | None
    revision: int


class ViewList(Answer):
    views: list[ViewOut]
