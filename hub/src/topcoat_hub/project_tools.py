"""The project agent's tools (brief PPH-01-planning-app, 01b; rework 2026-10-27).

A virtual node of the hub, like the notes and Topcoat itself: no machine stands behind it. The
tools write only rows of ``project_*``, the application's own data. They never delete: leaving
the working set is a status (``dropped``). The tools are offered only to a caller whose
application is ``project``; any other caller gets neither the tools nor a way to call them.

The tools cannot set a project's scope: that is the person's grant (``project_scope``) and is
set from the person's own page. Every call is scoped to the caller (``user_id``) by
:class:`ProjectStore`. A project or node of another person answers the same as a missing one.
"""

import json
import uuid
from typing import Any

import jsonschema
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import project_programs, project_refs, prompt_filter, task_run
from topcoat_hub.message_service import MessageService
from topcoat_hub.models import AgentTask, ProjectNode, ProjectRelation, ProjectReminder, User
from topcoat_hub.project_base import user_zone
from topcoat_hub.project_changes import READ_ONLY
from topcoat_hub.project_changesets import (
    EXAMPLES,
    MAX_OPERATIONS,
    SCHEMAS,
    ChangeSetError,
    ChangeSetStore,
    SetError,
    _Shared,
    _SharedMaker,
    operation_item_schema,
    plan_checked,
)
from topcoat_hub.project_events import Actor
from topcoat_hub.project_ident import akte_name
from topcoat_hub.project_mandates import ScopeRefused, clean_reason
from topcoat_hub.project_plan import (
    PLAN_DESCRIPTION,
    PLAN_SCHEMA,
    compile_plan,
    repair_plan,
    schema_problems,
)
from topcoat_hub.project_read_tools import FIND_TOOL, LONG_TEXT, READ_SPECS, run_read
from topcoat_hub.project_runs import (
    MAX_RUNS,
    RunError,
    batch_view,
    check_right,
    unfinished_blockers,
)
from topcoat_hub.project_shapes import node_view, project_view
from topcoat_hub.project_store import Conflict, Invalid, NotFound, ProjectError, ProjectStore
from topcoat_hub.project_write_tools import WRITE_NAMES, WRITE_SPECS, run_write
from topcoat_hub.project_write_tools import preview as write_preview
from topcoat_hub.research_profile import DEPTH_GUIDE
from topcoat_hub.scope_dates import names_a_date, op_sets_dates, set_dates
from topcoat_hub.task_run import run_of
from topcoat_hub.tools import Caller, ToolError

APPLICATION = "project"
# the one chat reads and works in the Akten too (2026-12-19, step 2 of D147): its runs get these
# tools as a group loaded on request; its writes are prepared as cards (stage_writes) or made under
# an Akten scope (D146), like the Projekte chat's
CHAT_APPLICATION = "chat"
TOOL_APPLICATIONS = frozenset({APPLICATION, CHAT_APPLICATION})


def may_use(caller: Caller) -> bool:
    """Whether the caller is offered the project tools: the project agent, the one chat, and a run
    of the free chat, whose checks name no application but prepare their writes (stage_writes); a
    run without an application that would write directly (a task from the API) never."""
    if caller.application in TOOL_APPLICATIONS:
        return True
    return caller.application is None and caller.stage_writes


# A run started from a project's page writes on its own inside the scope the person confirmed on
# the start card (D83): that one project, no deletes (no tool deletes), until the run ends. These
# tools act on projects as a whole, so such a run may not call them at all.
OUTSIDE_A_PROJECT = frozenset(
    {"project.create", "project.duplicate", "project.move", "project.merge"}
)
# What makes, moves, merges, closes or reopens an Ablage or Akte (D138): an agent, a program with
# a key or any other caller but the person's own click only ever prepares it as a card (a change
# set of one, X4), in every kind of run; the click runs it.
STRUCTURE = frozenset(
    {
        "project.create",
        "project.duplicate",
        "project.move",
        "project.close",
        "project.reopen",
        "project.merge",
    }
)


# what puts a new text in the place of the one that is there (a set: project_changesets.py)
REWRITES = frozenset({"project.update", "project.node.update"})
# the arguments that name a node; its project must be the run's
NODE_ARGS = ("node_id", "other_id", "parent_id")
SCOPE_REFUSAL = (
    "this run may only change the project it was started for (the scope confirmed on its start "
    "card)"
)
# what an Akten scope of the Ablage applies without a card (D146): changes inside one open Akte.
# Not relations (they write into a second project), not orders or requests (they reach an
# employee), never STRUCTURE.
SCOPED_WRITES = frozenset(
    {
        "project.node.create",
        "project.node.update",
        "project.node.complete",
        "project.node.claim",
        "project.node.reschedule",
        "project.label.add",
        "project.label.detach",
        "project.reminder.add",
        "project.report.add",
    }
)
# operations of a set that stay a card under an Akten scope: archiving (also by status, _drops) and
# relations, as project.relation.add and .end do
CARD_OPS = frozenset({"archive", "relate", "unrelate"})
REASON_HINT = (
    " Optional `reason`: one sentence why. When the Akte's Ablage has an Akten scope (D146), a "
    "change with a reason is applied at once instead of waiting for a click."
)
# nodes per page of project.get: a page must fit the observation the model reads in one turn
PROJECT_PAGE = 12
PROJECT_NODE = "project"
PROJECT_NODE_ID = uuid.UUID("00000000-0000-4000-8000-00000000a0d5")  # not the GitHub id (a0d4)

_UUID = {
    "type": "string",
    "pattern": "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
}
_TEXT = {"type": "string", "maxLength": 4000}
_TITLE = {"type": "string", "minLength": 1, "maxLength": 200}
_PROJECT_STATUS = {"enum": ["active", "paused", "done", "dropped"]}
_TASK_STATUS = {"enum": ["todo", "in_progress", "in_review", "blocked", "done", "dropped"]}
_TIME = {"type": ["string", "null"], "maxLength": 40}
# the task fields beyond title and body (project_fields.py); null clears a date, a colour, a rule
_TASK_FIELDS = {
    "start_at": _TIME,
    "due_at": _TIME,
    "end_at": _TIME,
    "priority": {"type": "integer", "minimum": 0, "maximum": 5},
    "percent_done": {"type": "integer", "minimum": 0, "maximum": 100},
    "color": {"type": ["string", "null"], "maxLength": 20},
    "estimate_minutes": {"type": ["integer", "null"], "minimum": 0},
    "repeat_rule": {"type": ["object", "null"]},
    "is_milestone": {"type": "boolean"},
    "favorite": {"type": "boolean"},
    "run": task_run.SCHEMA,
}
FIELD_NAMES = (*_TASK_FIELDS, "as_of", "origin_app")
_DEPENDS = {"type": "array", "items": _UUID, "maxItems": 100}
_REVISION = {"type": "integer", "minimum": 1}
_REASON = {"type": "string", "minLength": 1, "maxLength": 2000}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


SPECS: dict[str, dict[str, Any]] = {
    "project.list": {
        "description": "The projects of the user: id, title, description, status, "
        "revision and parent_id (the Ablage an Akte is in).",
        "schema": _schema({}, []),
    },
    "project.get": {
        "description": "One project with its tree (topics, tasks and reports, in the order of "
        "their numbers), a page at a time: nodes_total says how many there are, and next_from "
        "is where the next page starts (pass it as from). Each node carries its ref (the "
        "project's title and its number) and its revision, not its body: read a node with "
        "project.node.get. Read it before you change anything.",
        "schema": _schema(
            {
                "project_id": _UUID,
                "from": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
            },
            ["project_id"],
        ),
    },
    "project.update": {
        "description": "Change a project's title, description or status. Set the status to "
        "'dropped' to archive it. Nothing is deleted. Needs the revision you read.",
        "schema": _schema(
            {
                "project_id": _UUID,
                "revision": _REVISION,
                "title": _TITLE,
                "description": _TEXT,
                "status": _PROJECT_STATUS,
            },
            ["project_id", "revision"],
        ),
    },
    "project.close": {
        "description": "Propose to close a case (Akte) or area (Ablage): the person confirms it "
        "on a card. A closed one is read-only until it is reopened. Say why in reason. Needs the "
        "revision you read.",
        "schema": _schema(
            {"project_id": _UUID, "revision": _REVISION, "reason": _REASON},
            ["project_id", "revision", "reason"],
        ),
    },
    "project.reopen": {
        "description": "Propose to reopen a closed case; the person confirms it on a card. Say why "
        "in reason. Needs the revision you read.",
        "schema": _schema(
            {"project_id": _UUID, "revision": _REVISION, "reason": _REASON},
            ["project_id", "revision", "reason"],
        ),
    },
    "project.merge": {
        "description": "Propose to merge a case into another one (into_id): the person confirms "
        "it on a card. The merged case stays readable, is closed and points at the other. Say why "
        "in reason. Needs the revision of project_id you read.",
        "schema": _schema(
            {"project_id": _UUID, "into_id": _UUID, "revision": _REVISION, "reason": _REASON},
            ["project_id", "into_id", "revision", "reason"],
        ),
    },
    "project.node.create": {
        "description": "Add a topic (a folder) or a task to a project. parent_id puts it below "
        "another topic or task of the same project; depends_on lists tasks of the same project it "
        "waits for. The node gets the next number under its parent and keeps it. One node only: "
        "for a topic with tasks, or any request for several new nodes, use "
        "project.changeset.propose (a create_node operation each).",
        "schema": _schema(
            {
                "project_id": _UUID,
                "kind": {"enum": ["topic", "task"]},
                "title": _TITLE,
                "body": _TEXT,
                "parent_id": _UUID,
                "depends_on": _DEPENDS,
                **_TASK_FIELDS,
            },
            ["project_id", "kind", "title"],
        ),
    },
    "project.node.update": {
        "description": "Change a node's title, body, status (tasks only), dependencies, dates "
        "(ISO 8601 with an offset), priority 0-5, percent done, colour, estimate in minutes, "
        "repeat rule, milestone flag or run (how a task is run; the whole object). Only the fields "
        "you give change. Set a task's status to "
        "'in_review' when the work is finished: the person closes it. Set it to 'dropped' to "
        "archive it. Needs the revision you read.",
        "schema": _schema(
            {
                "node_id": _UUID,
                "revision": _REVISION,
                "title": _TITLE,
                "body": _TEXT,
                "status": _TASK_STATUS,
                "depends_on": _DEPENDS,
                **_TASK_FIELDS,
            },
            ["node_id", "revision"],
        ),
    },
    "project.node.move": {
        "description": "Move a node below another topic or task of the same project, or to the top "
        "when parent_id is null. The node keeps its number. Needs the revision you read.",
        "schema": _schema(
            {
                "node_id": _UUID,
                "revision": _REVISION,
                "parent_id": {"anyOf": [_UUID, {"type": "null"}]},
            },
            ["node_id", "revision", "parent_id"],
        ),
    },
    "project.request.send": {
        "description": "Ask another application for something inside a project: research for a "
        "report, development for a read-only check of the code (is a claim true of the repository, "
        "which file and line; nothing changes, no branch) or for a branch or prototype's report, "
        "administration for released data. Give the claims as questions and say what each answer "
        "must show. You decide the whole request: the topic, the questions, how deep, how many "
        "sources and hosts at least, what must be covered and what you expect in the answer. "
        "Only what "
        "the person granted for this project is allowed; some requests wait for the person to "
        "confirm them. The answer arrives as a message of the same chain; you are told when it is "
        "in. Sending the same request again is a new request: look at the open ones first. "
        + DEPTH_GUIDE,
        "schema": _schema(
            {
                "project_id": _UUID,
                "target": {"enum": ["research", "dev", "admin"]},
                "topic": {"type": "string", "minLength": 1, "maxLength": 300},
                "questions": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "depth": {
                    "type": "string",
                    "maxLength": 200,
                    "description": "quick, default or thorough (Research), see above",
                },
                "min_sources": {"type": "integer", "minimum": 0, "maximum": 50},
                "min_hosts": {"type": "integer", "minimum": 0, "maximum": 50},
                "source_kinds": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "must_cover": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "expected": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "format": {"enum": ["brief", "guide", "comparison"]},
                "parent_id": _UUID,
            },
            ["project_id", "target", "topic"],
        ),
    },
    "project.order.draft": {
        "description": "Order Development to build a prototype or fix one on ONE branch below "
        "topcoat/ of a repository. You draft the order; you cannot release it. If the person gave "
        "a mandate for exactly this repository, branch and action, the order goes out by itself; "
        "otherwise it appears as a card and waits for the person's click. Describe the goal, the "
        "behaviour you expect as testable statements, the constraints, what is out of scope, and "
        "how you will judge the result (acceptance). A second branch is a second order and "
        "needs its own release.",
        "schema": _schema(
            {
                "project_id": _UUID,
                "action": {"enum": ["create_prototype", "fix"]},
                "repo": {"type": "string", "minLength": 1, "maxLength": 100},
                "branch": {"type": "string", "minLength": 1, "maxLength": 200},
                "goal": {"type": "string", "minLength": 1, "maxLength": 2000},
                "expected": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "constraints": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "out_of_scope": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "acceptance": {"type": "array", "items": {"type": "string", "maxLength": 500}},
                "parent_id": _UUID,
            },
            ["project_id", "action", "repo", "branch", "goal"],
        ),
    },
    "project.report.add": {
        "description": "Write a report into a project: a note, a question for the person, a "
        "decision, or a document. Put a question here instead of in the chat text; the person "
        "answers it on "
        "the project page. parent_id puts it below a topic or task.",
        "schema": _schema(
            {
                "project_id": _UUID,
                "report_kind": {"enum": ["note", "question", "decision", "document", "fact"]},
                "as_of": _TIME,
                "origin_app": {"type": "string", "maxLength": 40},
                "title": _TITLE,
                "body": _TEXT,
                "parent_id": _UUID,
            },
            ["project_id", "report_kind", "title"],
        ),
    },
}


SPECS.update(READ_SPECS)  # the reading tools of 04d (project_read_tools.py)
SPECS.update(WRITE_SPECS)  # the single-step writing tools of 04g (project_write_tools.py)
# the one writing tool that is never "prepared" by the chat: it *is* the preparation (04g)
PLAN_TOOL = "project.plan.propose"  # a topic and its tasks as fixed fields (project_plan.py)
SPECS[PLAN_TOOL] = {"description": PLAN_DESCRIPTION, "schema": PLAN_SCHEMA}
PROPOSE = frozenset({"project.changeset.propose", PLAN_TOOL})
SPECS["project.changeset.propose"] = {
    "description": (
        f"Propose a change set: up to {MAX_OPERATIONS} operations that change a project together, "
        "which the person looks at (with a preview of what each would change), may untick in "
        "parts and applies with one click, all or nothing. Nothing changes until then. Use it for "
        "more than a couple of changes, for example a whole tree of tasks. ONE change (a status, "
        "a title, a date) is simpler with project.node.update: that is prepared for the person's "
        "click as well. Operations (field op): " + ", ".join(SCHEMAS) + ". The node is called "
        "`node` in an operation, not `node_id`. Examples: "
        + " ".join(json.dumps(EXAMPLES[n]) for n in ("set_status", "update_node", "create_node"))
        + ' Name a node by its id, or by a local name (`"local": "n1"` on a create_node, then '
        '`"parent": "n1"`) for something the set creates earlier. Read a node before you change '
        "it and give the revision you read; update_node also takes body_append and body_replace "
        "{old, new} (old must occur exactly once) instead of rewriting the text. Search before "
        "you create."
    ),
    "schema": _schema(
        {
            "project_id": _UUID,
            "title": {"type": "string", "maxLength": 200},
            "summary": {"type": "string", "maxLength": 2000},
            "operations": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_OPERATIONS,
                "items": operation_item_schema(),
            },
        },
        ["project_id", "operations"],
    ),
}


# A batch: several task nodes run one after another (project_runs.py). The planner only proposes
# it; the card in the chat waits for the person's click, and that click is the one start.
BATCH_TOOL = "project.batch.propose"
BATCH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["project_id", "node_ids", "max_runs"],
    "properties": {
        "project_id": _UUID,
        "node_ids": {
            "type": "array",
            "minItems": 1,
            "maxItems": 50,
            "uniqueItems": True,
            "items": _UUID,
            "description": "the task nodes in run order, by id; each open (todo or blocked)",
        },
        "max_runs": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_RUNS,
            "description": "the most runs the batch may start before it stops",
        },
    },
}
SPECS[BATCH_TOOL] = {
    "description": "Propose a batch: task nodes of one project, run one after another in the "
    "order given, as long as each result fits its form. This is also how a single task is started "
    'or started again ("stoß die Aufgabe an"): a batch of that one task; a blocked task goes '
    "back into the queue when the person approves. Nothing starts until the person clicks the "
    "card; say that the batch waits for the click. Give the tasks in order (ids or their numbers, "
    "e.g. 2.1) and a limit of runs.",
    "schema": BATCH_SCHEMA,
}


# --- tiers (04d) -------------------------------------------------------------------------------
# All tools are named, schema-validated actions. Offering all of them costs about 6000 tokens in
# every turn, which a small local model feels. So the agent is offered the ten it uses all the time
# with their schemas, and reaches the rest in two steps: ``project.more.help`` lists them (or shows
# the schema of one), ``project.more.run`` calls one by name. The call is unpacked before anything
# else happens, so the schema check, the preparation in a chat and the lines of the Akte are those
# of the tool that is run, and the security baseline is the one of the single tools.

CORE = (
    "project.list",
    "project.get",
    "project.node.search",
    "project.node.get",
    # offered directly: live 2026-12-16 the 9B model paged a long report nine times and never
    # went through project.more.run, though project.node.get pointed to the finder
    "project.node.find",
    "project.agenda",
    "project.node.create",
    "project.node.update",
    "project.node.complete",
    "project.changeset.propose",
    "project.plan.propose",
    "project.batch.propose",
    "project.report.add",
)
EXTENDED = tuple(name for name in SPECS if name not in CORE)
# the planning tools of the Akten application: in the one chat they wait behind project.more.*
# (census 2026-12-19: about 1,700 of the 6,600 tokens the Akten group cost there); the chat mostly
# reads, adds a task or hands the work to an application
CHAT_LATER = ("project.changeset.propose", "project.plan.propose", "project.batch.propose")
MORE_NAMES = (*EXTENDED, *CHAT_LATER)
MORE_HELP = "project.more.help"
MORE_RUN = "project.more.run"
META_SPECS: dict[str, dict[str, Any]] = {
    MORE_HELP: {
        "description": "The less common project tools are not listed with their schema. Without "
        "a name this lists them (name and what it does); with a name it shows that tool's input "
        "schema. Use project.more.run to call one.",
        "schema": _schema({"name": {"enum": list(MORE_NAMES)}}, []),
    },
    MORE_RUN: {
        "description": "Call one of the less common project tools by name with its input (see "
        "project.more.help). It behaves exactly like calling that tool directly: in a chat the "
        "change is prepared, not made.",
        "schema": _schema(
            {"name": {"enum": list(MORE_NAMES)}, "args": {"type": "object"}}, ["name", "args"]
        ),
    },
}
# the optional reason of D146, said where the model reads the tool (copies: WRITE_SPECS stays as is)
for _name in SCOPED_WRITES:
    SPECS[_name] = {**SPECS[_name], "description": SPECS[_name]["description"] + REASON_HINT}
for _name in PROPOSE:
    SPECS[_name] = {
        **SPECS[_name],
        "description": SPECS[_name]["description"]
        + " When the Akte's Ablage has an Akten scope (D146), a set with a `reason` (or a "
        "`summary`) that archives nothing is applied at once.",
    }
SPECS_ALL = {**SPECS, **META_SPECS}


def _entry(name: str, spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "node_id": str(PROJECT_NODE_ID),
        "node": PROJECT_NODE,
        "capability": name,
        "description": spec["description"],
        "input_schema": spec["schema"],
    }


def tool_entries(chat: bool = False) -> list[dict[str, Any]]:
    """The tools as the agent is offered them (the same shape as the other virtual tools): the core
    tiers and the two that reach the rest; the one chat gets the planning tools through them."""
    core = [n for n in CORE if not (chat and n in CHAT_LATER)]
    return [_entry(name, SPECS[name]) for name in core] + [
        _entry(name, spec) for name, spec in META_SPECS.items()
    ]


def _first_line(text: str) -> str:
    first = text.split(". ")[0].strip()
    return first if first.endswith(".") else first + "."


# what project.node.find gives back at most: whole passages that fit one part of a reader's prompt
# (live 2026-12-16: 7 kB of passages were themselves cut for the prompt)
FIND_OUTPUT = 2800


def _fit_passages(text: str, limit: int) -> tuple[str, int]:
    """The passages (blank-line separated) that fit ``limit``, the first always, and how many were
    left out."""
    parts = [p for p in text.split("\n\n") if p.strip()]
    kept: list[str] = []
    for p in parts:
        if kept and sum(len(k) + 2 for k in kept) + len(p) > limit:
            break
        kept.append(p if kept or len(p) <= limit else p[:limit] + " …")
    return "\n\n".join(kept), len(parts) - len(kept)


class ProjectTools:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], hub_timezone: str = "UTC"
    ) -> None:
        self.sm = sessionmaker
        self.hub_timezone = hub_timezone
        # the hub's agent service, set once it exists: sent requests become its tasks
        self.agents: Any = None
        # the run service (project_runs.py), set once it exists: the person's click starts a batch
        self.runs: Any = None

    async def _find(
        self, store: ProjectStore, caller: Caller, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        """``project.node.find``: a short text whole, a long one through the finder
        (``find_passages``: a fast reader names the lines, the hub cuts them out). Without the
        finder (no run service, no free place, a failed run) the head of the text, said so."""
        node = await store.get_node(caller.user_id, uuid.UUID(tool_input["node_id"]))
        body = node.body or ""
        out: dict[str, Any] = {
            "node": {"id": str(node.id), "number": node.number, "title": node.title},
            "characters": len(body),
            "lines": body.count("\n") + 1,
        }
        if len(body) <= LONG_TEXT:
            return {**out, "text": body}
        found, why_not = "", "the finder is not running"
        if self.runs is not None:
            found, why_not = await self.runs.find_passages(
                caller.user_id, body, str(tool_input["question"])
            )
        if why_not:
            return {**out, "text": body[:LONG_TEXT], "cut": f"the first {LONG_TEXT} characters "
                    f"only: {why_not}"}  # fmt: skip
        found, left_out = _fit_passages(found, FIND_OUTPUT)
        if left_out:
            out["left_out"] = f"{left_out} more passages; ask a narrower question for them"
        return {
            **out,
            "passages": found or "(nothing in the text touches the question)",
            "how": "Each passage: its lines in the whole text, why it was chosen, and the lines "
            "as they stand. Passages are quoted from the text, not summarised.",
        }

    async def offer(self, caller: Caller) -> list[dict[str, Any]]:
        """The tools, for the project agent and the one chat (``TOOL_APPLICATIONS``)."""
        if not may_use(caller):
            return []
        return tool_entries(chat=caller.application != APPLICATION)

    async def _resolve_refs(
        self, caller: Caller, capability: str, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        """Task numbers, titles and id beginnings resolved to ids (project_refs.py). Only when the
        input holds a reference that is no id: most calls cost no lookup."""
        nested = tool_input.get("args") if isinstance(tool_input.get("args"), dict) else None
        if not project_refs.needs_lookup(tool_input) and not (
            nested and project_refs.needs_lookup(nested)
        ):
            return tool_input
        store = ProjectStore(self.sm)
        projects = await store.list_projects(caller.user_id)

        async def nodes_of(project_id: str) -> list[Any]:
            return await store.tree(caller.user_id, uuid.UUID(project_id))

        out = await project_refs.resolve(tool_input, projects, nodes_of)
        if nested is not None:  # project.more.run carries the call in "args"
            out["args"] = await project_refs.resolve(nested, projects, nodes_of)
        schema = SPECS_ALL[capability]["schema"]
        if "project_id" in out and "project_id" not in (schema.get("properties") or {}):
            # given to say where the node is, not an input of this tool: it served its purpose
            out.pop("project_id")
        return out

    async def run_tool(
        self, caller: Caller, capability: str, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        if not may_use(caller) or capability not in SPECS_ALL:
            raise ToolError(404, "unknown_capability", f"no such capability: {capability}")
        tool_input, reason = _take_reason(capability, tool_input)
        tool_input = await self._resolve_refs(caller, capability, tool_input)
        tool_input = _checked_input(capability, tool_input)
        if capability == MORE_HELP:
            return {
                "ok": True,
                "output": _more_help(
                    tool_input.get("name"), chat=caller.application != APPLICATION
                ),
                "at": None,
                "bytes": 0,
            }
        if capability == MORE_RUN:
            capability, tool_input = tool_input["name"], tool_input["args"]
            tool_input, inner = _take_reason(capability, tool_input)
            reason = reason or inner
            tool_input = _checked_input(capability, tool_input, f"{capability}: ")
        if capability in REWRITES and prompt_filter.holds_hidden(tool_input):
            raise ToolError(422, "hidden_value", prompt_filter.NOT_THE_TEXT)
        # only the person's click makes or closes an Ablage or Akte (D138): anyone else prepares
        structure = caller.via != "gui" and capability in STRUCTURE
        if (
            caller.project_scope is not None
            and capability not in READ_ONLY
            and await self._outside_scope(caller, capability, tool_input)
        ):
            raise ToolError(403, "outside_scope", SCOPE_REFUSAL)
        # who made the change: the agent in a run, the person when they confirm a prepared one
        actor = (
            Actor("agent", agent_task_id=caller.task_id)
            if caller.via == "agent"
            else Actor("person", agent_task_id=caller.task_id)
        )
        store = ProjectStore(self.sm, actor, self.hub_timezone)
        try:
            if capability == PLAN_TOOL:
                output = await self._propose_plan(store, caller, tool_input, reason)
            elif capability == BATCH_TOOL:
                output = await self._batch(store, caller, tool_input)
            elif capability in PROPOSE:
                output = await self._propose(store, caller, tool_input, reason)
            elif capability == FIND_TOOL:
                output = await self._find(store, caller, tool_input)
            elif capability in READ_SPECS:
                zone = await user_zone(self.sm, caller.user_id, self.hub_timezone)
                output = await run_read(store, caller.user_id, capability, tool_input, zone=zone)
            elif structure or (_stages(caller) and capability not in READ_ONLY):
                output = await self._scoped_or_staged(
                    store, caller, capability, tool_input, reason, structure
                )
            elif capability in WRITE_NAMES:
                zone = await user_zone(self.sm, caller.user_id, self.hub_timezone)
                output = await run_write(store, caller.user_id, capability, tool_input, zone=zone)
            else:
                output = await _dispatch(store, caller, capability, tool_input, self.agents)
        except NotFound as exc:
            raise ToolError(404, "not_found", "there is no such item") from exc
        except Conflict as exc:
            raise ToolError(
                409, "conflict", "the item changed since it was read; read it again"
            ) from exc
        except Invalid as exc:
            raise ToolError(422, "invalid_input", str(exc)) from exc
        except ProjectError as exc:  # pragma: no cover - a new subclass without a mapping
            raise ToolError(422, "invalid_input", str(exc)) from exc
        return {"ok": True, "output": output, "at": None, "bytes": len(str(output))}

    async def _outside_scope(self, caller: Caller, capability: str, args: dict[str, Any]) -> bool:
        """Whether a write leaves the one project a run from the page may change. A name that
        does not exist is left to the tool itself, which answers 404 like for any caller."""
        scope = caller.project_scope
        if capability in OUTSIDE_A_PROJECT:
            return True
        if "project_id" in args and str(args["project_id"]) != str(scope):
            return True
        named = [args[key] for key in NODE_ARGS if isinstance(args.get(key), str)]
        # a blocker is a relation like project.relation.add: it writes a line into the blocker's
        # project too
        if isinstance(args.get("depends_on"), list):
            named += args["depends_on"]
        nodes: set[uuid.UUID] = set()
        for value in named:
            try:
                nodes.add(uuid.UUID(str(value)))
            except ValueError:
                return True
        async with self.sm() as db:
            if isinstance(args.get("relation_id"), str):
                # both ends: ending a relation writes a line into the project of each
                ends = await db.execute(
                    select(ProjectRelation.node_id, ProjectRelation.other_id).where(
                        ProjectRelation.id == uuid.UUID(args["relation_id"]),
                        ProjectRelation.user_id == caller.user_id,
                    )
                )
                for row in ends:
                    nodes.update(row)
            if isinstance(args.get("reminder_id"), str):
                node = await db.scalar(
                    select(ProjectReminder.node_id).where(
                        ProjectReminder.id == uuid.UUID(args["reminder_id"]),
                        ProjectReminder.user_id == caller.user_id,
                    )
                )
                if node is not None:
                    nodes.add(node)
            if not nodes:
                return False
            projects = set(
                await db.scalars(
                    select(ProjectNode.project_id).where(
                        ProjectNode.id.in_(nodes), ProjectNode.user_id == caller.user_id
                    )
                )
            )
        return bool(projects - {scope})

    async def _propose_plan(
        self, store: ProjectStore, caller: Caller, args: dict[str, Any], reason: str = ""
    ) -> dict[str, Any]:
        """A plan: its topic and tasks become the operations, then the same check as any set."""
        async with self.sm() as db:
            role = await db.scalar(select(User.role).where(User.id == caller.user_id))
        try:
            for task in args["tasks"]:
                check_right(task["application"], role == "admin")
        except RunError as exc:
            raise ToolError(422, "invalid_input", str(exc)) from exc
        operations, problems = compile_plan(args)
        if problems:
            raise ToolError(422, "invalid_input", "; ".join(problems))
        return await self._propose(
            store,
            caller,
            {
                "project_id": args["project_id"],
                "operations": operations,
                "title": args["title"],
                "summary": args.get("summary", ""),
            },
            reason,
        )

    async def _propose(
        self, store: ProjectStore, caller: Caller, args: dict[str, Any], reason: str = ""
    ) -> dict[str, Any]:
        """Check a set, try it, keep it for the person's click. Applied here only under an Akten
        scope of the Ablage (D146), with a reason (``reason`` or the set's summary)."""
        sets = ChangeSetStore(self.sm, self.hub_timezone)
        try:
            row = await sets.propose(
                caller.user_id,
                uuid.UUID(args["project_id"]),
                args["operations"],
                title=args.get("title", ""),
                summary=args.get("summary", ""),
                task_id=caller.task_id,
                agent_plan=True,
            )
        except SetError as exc:
            raise ToolError(422, "invalid_input", str(exc)) from exc
        scoped = await self._apply_set_under_scope(
            store, caller, sets, row, reason or clean_reason(args.get("summary"))
        )
        if scoped is not None:
            return scoped
        out: dict[str, Any] = {
            "proposed": True,
            "applied": False,
            "change_set_id": str(row.id),
            "operations": len(row.operations),
            "note": "Prepared, not applied. The person sees the whole set with a preview, may "
            "untick items and applies the rest with one click. It replaces your earlier waiting "
            "set for the same nodes. Say what you prepared and that it waits.",
            "preview": [
                {
                    "i": p["index"] + 1,
                    "op": p["op"],
                    "target": p["target"],
                    "changes": sorted(p.get("change") or {}),
                }
                for p in row.preview[:40]
            ],
        }
        unchanged = getattr(row, "unchanged", [])
        if unchanged:
            out["left_out"] = {
                "operations": unchanged,
                "why": "they change nothing (same title or status as now); to rewrite a task "
                "put its complete new text into `body`",
            }
        return out

    async def _apply_set_under_scope(
        self, store: ProjectStore, caller: Caller, sets: ChangeSetStore, row: Any, reason: str
    ) -> dict[str, Any] | None:
        """Apply a just proposed set when the Akte's Ablage has an Akten scope (D146): every
        operation stays inside the Akte, none archives a node or relates two, and the agent gave
        a reason. The write, the check of the scope and its use are one transaction.
        None leaves the set waiting for the click, as without a scope."""
        mandate = await store.akten_scope_for(caller.user_id, row.project_id)
        if mandate is None or not reason:
            return None
        if any(op.get("op") in CARD_OPS or _drops(op) for op in row.operations):
            return None
        if any(op_sets_dates(op) for op in row.operations) and not names_a_date(
            await self._person_text(caller)
        ):
            return None  # 2.73: a date the person did not name is seen on the card first
        actor = Actor("agent", agent_task_id=caller.task_id, change_set_id=row.id)

        async def use(inside: ProjectStore, wrote_to: set[uuid.UUID]) -> None:
            _only_in(row.project_id, wrote_to)
            await inside.use_akten_scope(
                caller.user_id, mandate.id, row.project_id, what="change_set", reason=reason,
                payload={"change_set": str(row.id), "operations": len(row.operations)},
            )  # fmt: skip

        try:
            await sets.apply(caller.user_id, row.id, actor=actor, scope=use)
        except ScopeRefused:
            return None
        except ChangeSetError as exc:
            raise ToolError(exc.status, exc.code, exc.message) from exc
        return {
            "applied": True,
            "change_set_id": str(row.id),
            "operations": len(row.operations),
            "note": "Applied at once under the Akten scope of this Ablage (D146); the Verlauf "
            "keeps it with your reason. Say what you changed.",
        }

    async def _scoped_or_staged(
        self,
        store: ProjectStore,
        caller: Caller,
        capability: str,
        args: dict[str, Any],
        reason: str,
        structure: bool,
    ) -> dict[str, Any]:
        """A writing call of a chat run: made at once under an Akten scope of the Ablage (D146)
        when it stays inside one open Akte and carries a reason; otherwise prepared for the click.
        The tool's own checks run either way; STRUCTURE always waits for the click (D138)."""
        if caller.card_only or structure or capability not in SCOPED_WRITES or _drops(args):
            return await self._stage(store, caller, capability, args)
        project_id = await _project_of(store, caller.user_id, args)
        mandate = await store.akten_scope_for(caller.user_id, project_id)
        if mandate is None or project_id is None:
            return await self._stage(store, caller, capability, args)
        if not reason:
            # a refusal, not a note: live 2026-12-19 a 9B model read the note as "wait for the
            # click" and never gave the reason; an error with the exact retry is acted on
            raise ToolError(
                422,
                "reason_required",
                "this Akte's Ablage has an Akten scope (D146): call the same tool again with the "
                "same input plus `reason` (one sentence why, from what the person said); it is "
                "then applied at once",
            )
        given = args
        args = await self._plan_checked_single(capability, args)
        invented = set_dates(capability, args)
        left_out: list[str] = []
        if invented and not names_a_date(await self._person_text(caller)):
            # 2.73: nobody sees a card under a scope, so a date the person did not name is left
            # out of a new task; a change that is about its date waits for the click
            if capability != "project.node.create":
                return await self._stage(store, caller, capability, args)
            args = {k: v for k, v in args.items() if k not in invented}
            left_out = invented
        try:
            done = await self._write_in_scope(
                caller, capability, args, project_id, mandate.id, reason
            )
        except ScopeRefused:
            return await self._stage(store, caller, capability, given)
        out = {
            "applied": True,
            "under_scope": True,
            "result": done,
            "note": "Applied at once under the Akten scope of this Ablage (D146); the Verlauf "
            "keeps it with your reason. Say what you changed.",
        }
        if left_out:
            out["left_out"] = {
                "fields": left_out,
                "why": "the person named no date or deadline, so none was set. Do not name one "
                "in your answer; ask whether the task needs a deadline.",
            }
        return out

    async def _write_in_scope(
        self, caller: Caller, capability: str, args: dict[str, Any], akte_id: uuid.UUID,
        mandate_id: uuid.UUID, reason: str,
    ) -> Any:  # fmt: skip
        """The write, the check of what it touched and the use of the scope in one transaction: all
        or nothing (:class:`ScopeRefused`)."""
        zone = await user_zone(self.sm, caller.user_id, self.hub_timezone)
        actor = Actor("agent", agent_task_id=caller.task_id)
        async with self.sm() as db:
            shared = _Shared(db)
            inside = ProjectStore(_SharedMaker(shared), actor, self.hub_timezone)  # type: ignore[arg-type]
            if capability in WRITE_NAMES:
                done = await run_write(inside, caller.user_id, capability, args, zone=zone)
            else:
                done = await _dispatch(inside, caller, capability, args, self.agents)
            _only_in(akte_id, {e.project_id for e in shared.added})
            await inside.use_akten_scope(
                caller.user_id, mandate_id, akte_id, what=capability, reason=reason
            )
            await db.commit()
        return done

    async def _person_text(self, caller: Caller) -> str:
        """What the person wrote themselves for this run (their chat messages, AgentTask
        .person_text); empty when the run has none."""
        if caller.task_id is None:
            return ""
        async with self.sm() as db:
            task = await db.get(AgentTask, caller.task_id)
        return (task.person_text or "") if task is not None else ""

    async def _plan_checked_single(self, capability: str, args: dict[str, Any]) -> dict[str, Any]:
        """``args`` of a single task create or rewrite after the checks of a plan, with the
        settings a run needs completed (``run``, the checklist line); refused like a set that fails
        them."""
        if capability == "project.node.create" and args.get("kind", "task") == "task":
            op = {"op": "create_node", "kind": "task", "title": args.get("title", "")}
            op["body"] = args.get("body") or ""
        elif capability == "project.node.update" and isinstance(args.get("body"), str):
            op = {"op": "update_node", "body": args["body"]}
        else:
            return args
        if isinstance(args.get("run"), dict):
            op["run"] = args["run"]
        try:
            [checked] = await plan_checked(self.sm, [op])
        except SetError as exc:
            raise ToolError(422, "invalid_input", str(exc).replace("operation 1: ", "")) from exc
        out = {**args, "body": checked["body"]}
        if checked.get("run"):
            out["run"] = checked["run"]
        return out

    async def _stage(
        self, store: ProjectStore, caller: Caller, capability: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """A writing call of a chat run: checked as far as it can be without writing (the thing
        exists, the revision is the current one), then kept for the person's click. A task it
        creates or rewrites passes the checks of a plan first (project_changesets.plan_checked)."""
        args = await self._plan_checked_single(capability, args)
        if capability in ("project.create", "project.duplicate"):
            # the click would fail on the title; say so now, while the model can still change it
            taken = await store.list_projects(caller.user_id, include_trashed=True)
            if any(p.title == args["title"] for p in taken):
                raise Invalid("a project with this title exists")
        preview = await _preview(store, caller.user_id, capability, args)
        row = await ChangeSetStore(self.sm, self.hub_timezone).stage_call(
            caller.user_id,
            caller.task_id,
            await _project_of(store, caller.user_id, args),
            capability,
            args,
            preview,
        )
        return {
            "staged": True,
            "change_id": str(row.id),
            "applied": False,
            "note": "Prepared, not applied. The person confirms or refuses this change with a "
            "button in the chat. Say exactly what you prepared and that it waits for the click.",
            "preview": preview,
        }

    async def _batch(
        self, store: ProjectStore, caller: Caller, args: dict[str, Any]
    ) -> dict[str, Any]:
        """A batch: checked here (open tasks of the project, in their order), then either kept
        for the person's click or, when the click itself is the call (the apply of a prepared
        card), started. A chat, a run or an API key never starts one: they only prepare the card."""
        project = await store.get_project(caller.user_id, uuid.UUID(args["project_id"]))
        node_ids = [uuid.UUID(n) for n in args["node_ids"]]
        titles: list[str] = []
        task_waits: list[list[str]] = []
        apps: list[dict[str, Any]] = []
        problems: list[str] = []
        async with self.sm() as db:
            waits = await unfinished_blockers(db, caller.user_id, node_ids)
            role = await db.scalar(select(User.role).where(User.id == caller.user_id))
        for nid in node_ids:
            node = await store.get_node(caller.user_id, nid)
            if node.project_id != project.id:
                raise NotFound("node")
            if node.kind != "task":
                problems.append(f"{node.number} {node.title!r} is not a task")
            elif node.status not in ("todo", "blocked"):
                problems.append(f"{node.number} {node.title!r} is {node.status}, not open")
            elif project_programs.admin_only(run_of(node).program) and role != "admin":
                problems.append(f"{node.number} {node.title!r} runs only for an administrator")
            titles.append(f"{node_view(node, akte_name(project))['ref']} {node.title}")
            # the card names what the task waits for, before the click, in the person's language
            task_waits.append([w["number"] for w in waits[str(nid)]])
            apps.append({"application": run_of(node).application, "mode": run_of(node).mode})
        if problems:
            raise ToolError(422, "invalid_input", "; ".join(problems))
        if caller.via == "gui" and not caller.stage_writes:
            if self.runs is None:  # pragma: no cover - the hub always sets the run service
                raise ToolError(503, "unavailable", "the run service is not ready")
            try:
                batch = await self.runs.create_batch(
                    caller.user_id, project.id, node_ids, args["max_runs"]
                )
            except RunError as exc:
                raise ToolError(422, "invalid_input", str(exc)) from exc
            return {"started": True, "batch": batch_view(batch)}
        preview = {
            "target": project.title,
            "fields": {
                "tasks": titles,
                "task_apps": apps,  # the application and mode of each task, in the same order
                "task_waits": task_waits,  # the numbers each task waits for, in the same order
                "max_runs": args["max_runs"],
                # the nodes the applications' rows name (the gateway picks among them per run)
                "nodes": ", ".join(
                    self.runs.nodes_for({a["application"] for a in apps if a["application"]})
                    if self.runs is not None
                    else []
                )
                or "-",
            },
        }
        row = await ChangeSetStore(self.sm, self.hub_timezone).stage_call(
            caller.user_id, caller.task_id, project.id, BATCH_TOOL, args, preview
        )
        return {
            "staged": True,
            "change_id": str(row.id),
            "applied": False,
            "note": "Prepared, not started. The person starts the batch with one click on its "
            "card in the chat. Say which tasks it runs and that it waits for the click.",
            "preview": preview,
        }


def _stages(caller: Caller) -> bool:
    """Whether this caller's writes wait for a click (or an Akten scope). A run of the one chat
    always does, also when whoever started it forgot ``stage_writes``."""
    return caller.stage_writes or (caller.via == "agent" and caller.application == "chat")


def _drops(call: dict[str, Any]) -> bool:
    """A single call's input or a set's operation that archives a task by its status."""
    return call.get("status") == "dropped"


def _only_in(akte_id: uuid.UUID, wrote_to: set[uuid.UUID]) -> None:
    """An Akten scope covers one Akte: every change writes a line into the Verlauf of each project
    it touches, so a line elsewhere (a blocker or a node of another Akte) is outside of it."""
    if wrote_to - {akte_id}:
        raise ScopeRefused("the change also writes into another Akte")


def _more_help(name: str | None, chat: bool = False) -> dict[str, Any]:
    if name is not None:
        spec = SPECS[name]
        return {"name": name, "description": spec["description"], "input_schema": spec["schema"]}
    listed = MORE_NAMES if chat else EXTENDED  # the Akten application has the planning tools
    return {
        "tools": [{"name": n, "does": _first_line(SPECS[n]["description"])} for n in listed],
        "how": "Call project.more.run with name and args; project.more.help with a name shows "
        "the schema of that tool.",
    }


async def _preview(
    store: ProjectStore, user_id: uuid.UUID, capability: str, args: dict[str, Any]
) -> dict[str, Any]:
    """What a prepared call would do, as data for the card: its target and the fields it sets."""
    if capability in WRITE_NAMES:
        return await write_preview(store, user_id, capability, args)
    fields = {k: v for k, v in args.items() if k not in ("project_id", "node_id", "revision")}
    if capability in ("project.update", "project.close", "project.reopen", "project.merge"):
        project = await store.get_project(user_id, uuid.UUID(args["project_id"]))
        _same_revision(project.revision, args["revision"])
        if capability == "project.merge":
            into = await store.get_project(user_id, uuid.UUID(args["into_id"]))
            fields = {"into": into.title, "reason": args["reason"]}
        return {"target": project.title, "fields": fields}
    if capability in ("project.node.update", "project.node.move"):
        node = await store.get_node(user_id, uuid.UUID(args["node_id"]))
        _same_revision(node.revision, args["revision"])
        project = await store.get_project(user_id, node.project_id)
        fields = dict(fields)
        if capability == "project.node.move":
            parent = args.get("parent_id")
            fields = {
                "parent": "(top level)"
                if parent is None
                else node_view(
                    await store.get_node(user_id, uuid.UUID(parent)), akte_name(project)
                )["ref"]
            }
        return {"target": node_view(node, akte_name(project))["ref"], "fields": fields}
    project = await store.get_project(user_id, uuid.UUID(args["project_id"]))
    return {"target": project.title, "fields": fields}


def _checked_input(capability: str, tool_input: Any, prefix: str = "") -> dict[str, Any]:
    """The input after the tool's schema; refused with what does not fit. A plan is repaired first
    and refused with every problem at once, also when it comes through project.more.run."""
    if capability == PLAN_TOOL:
        plan = repair_plan(tool_input)
        problems = schema_problems(plan)
        if problems:
            raise ToolError(422, "invalid_input", prefix + "; ".join(problems))
        return plan
    try:
        jsonschema.validate(tool_input, SPECS_ALL[capability]["schema"])
    except jsonschema.ValidationError as exc:
        raise ToolError(422, "invalid_input", prefix + exc.message) from exc
    return dict(tool_input)


def _take_reason(capability: str, tool_input: Any) -> tuple[Any, str]:
    """Split the optional ``reason`` (D146) off a call's input; the tool's schema never sees it.
    A tool whose own schema has a ``reason`` (close, reopen, merge) keeps it."""
    spec = SPECS_ALL.get(capability) or {}
    own = "reason" in (spec.get("schema") or {}).get("properties", {})
    if own or not isinstance(tool_input, dict) or "reason" not in tool_input:
        return tool_input, ""
    rest = {k: v for k, v in tool_input.items() if k != "reason"}
    return rest, clean_reason(tool_input["reason"])


async def _project_of(
    store: ProjectStore, user_id: uuid.UUID, args: dict[str, Any]
) -> uuid.UUID | None:
    """The project a prepared call writes to, for its set of one (X4): named, or the project of
    the node it names; None for a call that names neither (``project.create``, ending a relation
    or cancelling a reminder by its id)."""
    if args.get("project_id"):
        return uuid.UUID(str(args["project_id"]))
    if args.get("node_id"):
        return (await store.get_node(user_id, uuid.UUID(str(args["node_id"])))).project_id
    return None


def _same_revision(current: int, given: int) -> None:
    if current != given:
        raise Conflict("revision")


async def _dispatch(
    store: ProjectStore, caller: Caller, capability: str, args: dict[str, Any], agents: Any
) -> Any:
    user_id = caller.user_id
    if capability == "project.list":
        # names and places only: with every column the list took two calls and 6000 tokens before
        # the model found an Akte (live 2026-12-22); ``project.get`` has the rest
        shown = ("id", "title", "description", "parent_id", "status", "revision")
        return {
            "projects": [
                {k: v for k, v in project_view(p).items() if k in shown and v}
                for p in await store.list_projects(user_id)
            ]
        }
    if capability == "project.get":
        project = await store.get_project(user_id, uuid.UUID(args["project_id"]))
        nodes = await store.tree(user_id, project.id)
        start = int(args.get("from", 0))
        size = int(args.get("limit", PROJECT_PAGE))
        page = nodes[start : start + size]
        keep = ("id", "ref", "number", "parent_id", "kind", "title", "status", "revision")
        return {
            "project": project_view(project),
            "nodes_total": len(nodes),
            "nodes": [
                {k: v for k, v in node_view(n, akte_name(project)).items() if k in keep}
                for n in page
            ],
            "next_from": start + size if start + size < len(nodes) else None,
        }
    if capability in ("project.close", "project.reopen"):
        close = capability == "project.close"
        method = store.close_project if close else store.reopen_project
        project = await method(
            user_id, uuid.UUID(args["project_id"]), revision=args["revision"], reason=args["reason"]
        )
        return project_view(project)
    if capability == "project.merge":
        project = await store.merge_project(
            user_id,
            uuid.UUID(args["project_id"]),
            uuid.UUID(args["into_id"]),
            revision=args["revision"],
            reason=args["reason"],
        )
        return project_view(project)
    if capability == "project.update":
        changes = {k: args[k] for k in ("title", "description", "status") if k in args}
        project = await store.update_project(
            user_id, uuid.UUID(args["project_id"]), revision=args["revision"], **changes
        )
        return project_view(project)
    if capability == "project.node.create":
        node = await store.create_node(
            user_id,
            uuid.UUID(args["project_id"]),
            kind=args["kind"],
            title=args["title"],
            body=args.get("body", ""),
            parent_id=_uuid_or_none(args.get("parent_id")),
            depends_on=[uuid.UUID(d) for d in args.get("depends_on", [])],
            fields={k: args[k] for k in FIELD_NAMES if k in args},
        )
        return await _node_out(store, user_id, node)
    if capability == "project.node.update":
        kwargs: dict[str, Any] = {k: args[k] for k in ("title", "body", "status") if k in args}
        if "depends_on" in args:
            kwargs["depends_on"] = [uuid.UUID(d) for d in args["depends_on"]]
        node = await store.update_node(
            user_id,
            uuid.UUID(args["node_id"]),
            revision=args["revision"],
            fields={k: args[k] for k in FIELD_NAMES if k in args},
            **kwargs,
        )
        return await _node_out(store, user_id, node)
    if capability == "project.node.move":
        node = await store.move_node(
            user_id,
            uuid.UUID(args["node_id"]),
            revision=args["revision"],
            parent_id=_uuid_or_none(args["parent_id"]),
        )
        return await _node_out(store, user_id, node)
    if capability == "project.request.send":
        payload = {
            k: args[k]
            for k in (
                "topic", "questions", "depth", "min_sources", "min_hosts", "source_kinds",
                "must_cover", "expected", "format",
            )
            if k in args
        }  # fmt: skip
        node, why = await MessageService(store, agents).send_request(
            user_id,
            caller.admin,
            uuid.UUID(args["project_id"]),
            target=args["target"],
            payload=payload,
            parent_id=_uuid_or_none(args.get("parent_id")),
        )
        out = await _node_out(store, user_id, node)
        out["queue_note"] = why  # "" when the request is in the agent queue
        return out
    if capability == "project.order.draft":
        spec = {k: args[k] for k in ("expected", "constraints", "out_of_scope") if k in args}
        order = {
            "action": args["action"],
            "repo": args["repo"],
            "branch": args["branch"],
            "spec": {"goal": args["goal"], **spec},
            **({"acceptance": args["acceptance"]} if "acceptance" in args else {}),
        }
        node, why = await MessageService(store, agents).draft_order(
            user_id,
            caller.admin,
            uuid.UUID(args["project_id"]),
            payload=order,
            parent_id=_uuid_or_none(args.get("parent_id")),
        )
        out = await _node_out(store, user_id, node)
        out["queue_note"] = why
        return out
    # project.report.add
    node = await store.create_node(
        user_id,
        uuid.UUID(args["project_id"]),
        kind="report",
        title=args["title"],
        body=args.get("body", ""),
        parent_id=_uuid_or_none(args.get("parent_id")),
        report_kind=args["report_kind"],
        fields={k: args[k] for k in ("as_of", "origin_app") if k in args},
    )
    return await _node_out(store, user_id, node)


async def _node_out(store: ProjectStore, user_id: uuid.UUID, node: Any) -> dict[str, Any]:
    project = await store.get_project(user_id, node.project_id)
    return node_view(node, akte_name(project))


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    return None if value is None else uuid.UUID(value)
