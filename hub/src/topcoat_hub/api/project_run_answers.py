"""The typed answers of the run side of ``api/project.py``: the Akte (timeline, chain check,
size), runs of tasks and their iterations, issues, batches, change sets and the fixes of issues.

A started run answers with the agent's ``Task`` (``agent_answers``) and a node with ``NodeOut``
(``project_answers``). What a run or a person wrote and the hub stores as JSON stays a loose map: an
event's payload, a change set's operations, preview and result, a fix's edits, files, tests and
roll-out, a plan, and a run's program and outcome (read from its diagnosis)."""

from typing import Any

from pydantic import Field

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.project_answers import NodeOut

# --- the Akte ------------------------------------------------------------------------------------


class EventActor(Answer):
    kind: str
    app: str | None
    agent_task_id: str | None
    chain_id: str | None
    change_set_id: str | None


class EventOut(Answer):
    """One event of a project's Akte (``project_events.view``)."""

    id: str
    seq: int
    at: str
    kind: str
    label: dict[str, str]  # the kind's name per language; empty for a kind the hub no longer has
    project_id: str
    project_title: str
    node_id: str | None
    node_ref: str | None
    node_title: str | None
    actor: EventActor
    group_id: str | None
    # D138 step 2: the conversation and chat message the line came from, when known
    conversation_id: str | None = None
    message_id: int | None = None
    payload: dict[str, Any] | None
    reason: str


class Timeline(Answer):
    events: list[EventOut]
    next_after: int | None


class ChainCheck(Answer):
    ok: bool
    problems: list[str]


class AkteSize(Answer):
    events: int
    versions: int
    events_bytes: int
    versions_bytes: int
    warn_mb: int
    warning: bool


# --- runs, iterations, issues ---------------------------------------------------------------------


class IterationStarted(Answer):
    task: str
    run: str


class GivenPlan(Answer):
    plan: dict[str, Any]


class BriefPlace(Answer):
    path: str
    line: int
    end: int
    ok: bool


class BriefCheck(Answer):
    """A brief for Claude held against its rules and the live code (claude_brief.py, B1)."""

    ready: bool
    problems: list[str]
    places: list[BriefPlace]


class BriefText(Answer):
    text: str


class BriefFiled(BriefCheck):
    report: str


class RunResult(Answer):
    id: str
    number: str
    title: str


class RunStep(Answer):
    """One run of a chain (``RunService.run_record``)."""

    id: str
    parent_run_id: str | None
    status: str
    program: Any
    outcome: Any
    stop_reason: str | None
    error: str | None
    model: str | None
    created_at: str | None
    finished_at: str | None
    result: RunResult | None
    no_result: str | None


class RunUse(Answer):
    work: str
    model: str
    node: str
    requests: int


class RunRecord(RunStep):
    chain: list[RunStep]
    used: list[RunUse]
    seconds_by_work: dict[str, float]


class IterationOut(Answer):
    """A result as one iteration of a task (``project_iterations.iteration_view``)."""

    id: str
    number: str
    iteration: int | None
    based_on: str | None
    feedback: str | None
    theme: bool
    created_at: str | None


class Iterations(Answer):
    task: str
    title: str
    number: str
    revision: int
    requirements: list[dict[str, Any]]
    iterating: bool
    iterations: list[IterationOut]


class SimilarIssue(Answer):
    id: str
    number: str
    title: str


class FiledIssue(Answer):
    task: NodeOut
    similar: list[SimilarIssue]


class IssueConfirmed(Answer):
    task: NodeOut
    run: str | None  # the next fix iteration; none when the fix works and the issue is done


# --- batches --------------------------------------------------------------------------------------


class BatchOut(Answer):
    """A batch of runs (``project_runs.batch_view``)."""

    id: str
    project_id: str
    node_ids: list[str]
    max_runs: int
    runs: int
    status: str
    stop_reason: str | None
    created_at: str | None
    stopped_at: str | None


class BatchList(Answer):
    batches: list[BatchOut]


class OpenIssuesChecked(Answer):
    batch: BatchOut | None
    count: int


class BatchTask(Answer):
    node_id: str
    number: str
    title: str
    status: str | None
    reason: str | None
    class_: Any = Field(alias="class")  # the class of the last status change, from the Akte
    waits_for: list[dict[str, str]]
    application: str | None
    mode: str


class BatchDetail(BatchOut):
    tasks: list[BatchTask]


# --- change sets ----------------------------------------------------------------------------------


class ChangeSetOut(Answer):
    """A change set (``project_changesets.view``); a set of one call carries its card in
    ``preview[0].call``."""

    id: str
    project_id: str | None
    task_id: str | None
    title: str
    summary: str
    operations: list[dict[str, Any]]
    preview: list[dict[str, Any]]
    dependants: dict[str, list[int]]
    status: str
    applied: list[int]
    result: dict[str, Any] | None
    created_at: str | None
    decided_at: str | None


class ChangeSetList(Answer):
    change_sets: list[ChangeSetOut]


# --- fixes of issues ------------------------------------------------------------------------------


class FixIssue(Answer):
    number: str
    title: str
    # the Overview opens the issue
    id: str | None = None
    project_id: str | None = None


class FixOut(Answer):
    """A fix of an issue (``issue_fixes.fix_view``); the list of running fixes adds its issue."""

    id: str
    issue_id: str
    summary: str
    state: str
    edits: list[dict[str, Any]]
    files: list[dict[str, Any]]
    branch: str | None
    base_commit: str | None
    commit: str | None
    diff: str
    diff_sha256: str | None
    core_paths: list[str]
    pr_only: bool
    tests: dict[str, Any] | None
    rollout: dict[str, Any] | None
    error: str | None
    failure_print: str | None
    place: int | None = None  # in line for the workshop (state "waiting")
    created_at: str | None
    updated_at: str | None
    issue: FixIssue | None = None


class FilmScene(Answer):
    scene: str
    step_ms: int
    measure: dict[str, Any]
    frames: list[str]  # PNG pictures, base64


class FilmOut(Answer):
    """The film of a fix's animations (``fix_film.FilmService.view``); no state without one."""

    state: str | None
    note: str
    scenes: list[FilmScene]


class MandateOut(Answer):
    """A project mandate (``project_mandates.mandate_view``)."""

    id: str
    project_id: str
    chain_id: str | None
    target: str
    actions: list[str]
    repo: str
    branch: str
    push: bool
    text: str
    expires_at: str
    created_at: str | None
    revoked_at: str | None
    uses: int
    last_used_at: str | None
    state: str
    not_covered: list[str]


class SelfTestScope(Answer):
    mandate: MandateOut | None
    branch: str
    repo: str
    days: int


class IssueFixes(Answer):
    fixes: list[FixOut]
    plan: dict[str, Any] | None
    probe_mandate: MandateOut | None
    probe_scope: dict[str, str]  # the card of the tries per GUI language
    selftest: SelfTestScope


class LiveFixes(Answer):
    fixes: list[FixOut]


class WaitingFix(FixOut):
    """A fix that passed the workshop: ``current`` when it was made on the code that runs, so the
    click can roll it out; else ``why`` says what stands in the way (made again first)."""

    current: bool
    why: str | None = None
