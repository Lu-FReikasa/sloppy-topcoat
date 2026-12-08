"""The typed answers of the mandates (``api/mandates.py``) and of the large tasks
(``api/vorhaben.py``). A mandate is ``project_run_answers.MandateOut``; an order is a project node.
A sub-task's latest fix stays a loose map (``issue_fixes.fix_view`` of the issue pipeline)."""

from typing import Any

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.project_answers import NodeOut
from topcoat_hub.api.project_run_answers import MandateOut


class OrderReleased(Answer):
    order: NodeOut
    mandate: MandateOut
    queue_note: str


class MandateGiven(Answer):
    mandate: MandateOut


class MandateList(Answer):
    mandates: list[MandateOut]


class WorkshopScope(Answer):
    id: str
    state: str  # active | ended
    expires_at: str


class LargeTask(Answer):
    id: str
    project_id: str
    project: str
    number: str
    title: str
    branch: str
    state: str  # planning | running | blocked | done
    scope: WorkshopScope | None
    scope_text: dict[str, str]  # the card of the workshop scope per GUI language


class Subtask(Answer):
    id: str
    node_id: str
    number: str
    title: str
    goal: str
    layer: str
    files: list[str]
    new_files: list[str]
    accept: list[str]
    depends_on: list[str]
    state: str
    status: str | None
    result: dict[str, Any] | None
    next: str


class Rollout(Answer):
    ready: bool


class LargeTaskView(Answer):
    """A large task with its sub-tasks (``vorhaben.view``)."""

    large_task: LargeTask
    subtasks: list[Subtask]
    rollout: Rollout


class Decomposed(Answer):
    """What a decomposition did: sub-tasks filed at once, or a change set to click."""

    filed: list[str]
    change_set: str | None
    summary: str
    model: str
    large_task: LargeTaskView


class TickDone(Answer):
    started: list[str]
    replanned: list[str]
    blocked: list[str]
    stopped: str
    done: bool


class Ticked(Answer):
    tick: TickDone
    large_task: LargeTaskView
