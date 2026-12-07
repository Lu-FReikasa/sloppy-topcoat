"""The typed answers of the agent's task routes (``api/agent.py``). A proposal card is
``proposal_answers.Proposal``; steps, evidence sources, the scope and the diagnosis are stored
JSON and stay loose maps."""

from typing import Any

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.proposal_answers import Proposal


class Task(Answer):
    """An agent task (``task_view``)."""

    id: str
    title: str
    prompt: str
    model: str | None
    via: str
    origin: str
    kind: str
    parent_id: str | None
    conversation_id: str | None
    deadline_at: str | None
    status: str
    stop_reason: str | None
    error: str | None
    summary: str | None
    diagnosis: dict[str, Any] | None
    step_count: int
    tool_calls: int
    scope: dict[str, Any] | None
    runs: int
    created_at: str | None
    started_at: str | None
    finished_at: str | None
    updated_at: str | None


class Step(Answer):
    seq: int
    kind: str
    data: dict[str, Any]
    created_at: str | None


class Evidence(Answer):
    ref: str
    tag: str
    source: dict[str, Any]
    excerpt: str
    bytes: int
    created_at: str | None


class Child(Answer):
    """One check of a coordinator task, as the coordinator's page shows it."""

    id: str
    node: Any
    question: str
    status: str
    stop_reason: str | None
    summary: str | None
    step_count: int
    tool_calls: int


class TaskDetail(Task):
    steps: list[Step]
    evidence: list[Evidence]
    proposals: list[Proposal]
    children: list[Child]


class ToolModesView(Answer):
    """The tool mode per model and the default (``native``, ``json`` or ``auto``)."""

    tool_modes: dict[str, str]
    default_tool_mode: str
    modes: list[str]
