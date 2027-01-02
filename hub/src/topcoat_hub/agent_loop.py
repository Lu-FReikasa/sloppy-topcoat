"""The agent loop (E3-01a): one run of a task — ask the model, let it look at servers through the
read-only capabilities its user may run, keep what it saw as evidence, end with a diagnosis.

Everything the loop does to a machine goes through :class:`~topcoat_hub.tools.ToolService` with the
rights of the task's user (D20) and ``via = "agent"``, so it is checked and audited like a call
from the GUI. The loop offers **no** tool that changes state: the capabilities it lists are the
read-only ones, and a call for anything else is answered with "you cannot use that".

A run ends with a diagnosis (``done``), because a limit was hit and the model was asked to write
what it has (``done`` with a ``stop_reason``), or as ``failed``. Cancelling is the runner's business
(:mod:`topcoat_hub.agent_service`): the loop only has to be safe to abandon at any ``await`` — every
finished step is already stored.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, tzinfo
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import (
    admin_checks,
    agent_done,
    agent_fleet,
    agent_hits,
    agent_hooks,
    agent_scope,
    agent_sources,
    agent_stages,
    agent_tests,
    agent_workshop,
    answer_conflicts,
    app_catalogue,
    causes,
    context_fill,
    folder_releases,
    machine_facts,
    message_tools,
    node_actions,
    place_proposals,
    project_write_tools,
    question_time,
    recent_change,
    report,
    report_service,
    research_profile,
    screen_reads,
    search_gate,
    sheet_proposals,
    sheet_scope,
    sort_tools,
    step_check,
    tool_groups,
    tool_hints,
    tool_inputs,
    tool_loading,
    web_access,
)
from topcoat_hub import agent_prompts as prompts
from topcoat_hub import clock as hub_clock
from topcoat_hub.agent_events import task_event
from topcoat_hub.agent_store import BLOCK_ORIGIN, AgentStore
from topcoat_hub.artifact_store import ArtifactStore
from topcoat_hub.auth import task_is_admin
from topcoat_hub.chat import CHARS_PER_TOKEN, language_of_task
from topcoat_hub.config import Settings
from topcoat_hub.gateway import CUT, set_context_need
from topcoat_hub.github_access import GITHUB_NODE
from topcoat_hub.identity import IDENTITY_NODE
from topcoat_hub.inventory import INVENTORY_NODE
from topcoat_hub.job_log import set_job_context
from topcoat_hub.knowledge import KNOWLEDGE_NODE, READ_CAPABILITY, SEARCH_CAPABILITY
from topcoat_hub.knowledge_rules import UNREVIEWED_APPLICATIONS, holds_unreviewed
from topcoat_hub.memory_scope import DEFAULT_APPLICATION, scope_for
from topcoat_hub.memory_store import MemoryStore
from topcoat_hub.message_tools import MESSAGES_NODE, REPORT_SECTION
from topcoat_hub.model_downloads import MODELS_NODE
from topcoat_hub.models import AgentTask, Conversation, DevRepo, User
from topcoat_hub.project_base import user_zone
from topcoat_hub.project_tools import PROJECT_NODE, PROJECT_NODE_ID
from topcoat_hub.report_doc import WRITE_UP_KEY
from topcoat_hub.steering import SteeringBoard
from topcoat_hub.tools import URL_NOT_GIVEN, Caller, ToolError, project_scope_of
from topcoat_hub.topcoat_self import GUIDE_CAPABILITY, TOPCOAT_NODE

log = logging.getLogger(__name__)
# the project tool a finish may name instead of calling it (_propose_sets)
CHANGESET_PROPOSE = "project.changeset.propose"
# tools that only prepare something for the person's click: named again in a finish after the run
# called them, they repeat it (a change set is tried again: the call may have been refused, and a
# new set replaces the run's waiting one)
PREPARING_TOOLS = frozenset({"project.batch.propose", "project.plan.propose"})
# what a finish may name instead of calling it: the project's tools that only prepare (live
# 2026-11-15: "ja bitte" to "start 1.6 again" put the batch into the finish, where it was dropped)
PROJECT_PROPOSALS = frozenset({CHANGESET_PROPOSE, *PREPARING_TOOLS})
PROPOSAL_FIELDS = frozenset({"reason", "effect", "who_notices", "way_back", "evidence", "node"})

# a note the person sent into the running check (E7-01): said to the model like a message from them
NOTE_FROM_PERSON = (
    "Note from the person who asked, sent while you work. Take it into account from now on; it "
    "does not change which tools you may use: "
)

# why a node could not load the model (the node's error code), shown as the task's stop reason
MODEL_REASONS = ("insufficient_memory", "insufficient_disk")
MAX_PART_MOVES = 3  # how often a part of a research team may move off a busy node (#354)
# what a turn whose thinking used the whole answer budget may get on top of it, once
REASONING_ALLOWANCE_TOKENS = 2048
THOUGHT_OUT_HINT = (
    "Your thinking used the whole output budget, so no answer came: think briefly, then answer "
    "with one action."
)
TOO_LONG_HINT = (
    "Your answer was too long and was cut off at the output limit — it is not a format error. "
    "Answer again, much shorter: for a function call keep the arguments short; for finish give "
    "a summary of at most two sentences and at most three findings, each claim one short "
    "sentence."
)
# tools whose result is no evidence of anything: ``repo.show`` only points the person's file
# reader at a place and returns no text, so a model guessing paths made no progress
NO_CONTENT_CAPABILITIES = ("repo.show",)
# reads of one file shown as lines with the exact next call (agent_prompts.read_window)
FILE_WINDOW_CAPABILITIES = ("repo.read",)
# failures of a read that a hit of the run's own searches might have avoided
MISSED_CODES = ("not_found", "capability_failed", "invalid_input", "error")

LOG_CAPABILITIES = (
    "docker.logs",
    "compose.logs",
    "journal.logs",
    agent_tests.STATUS,
)  # long output: keep the newest lines
# logs read on page by page (#530, live 2026-12-06: 20 more pages of the same docker.logs, back
# through access lines a logs.search had already ruled out, until the time budget ran out): after
# a few pages of one call, or a few more in all, the next ask points to a search instead
PAGED_LOGS = ("docker.logs", "compose.logs", "journal.logs")
LOG_PAGES_PER_CALL = 3
LOG_PAGES_PER_RUN = 6


def _virtual(tool: dict[str, Any]) -> bool:
    """The notes and the web are tools of the hub, not machines: they are never "not asked"."""
    return (
        tool.get("node")
        in (
            KNOWLEDGE_NODE,
            INVENTORY_NODE,
            IDENTITY_NODE,
            TOPCOAT_NODE,
            GITHUB_NODE,
            PROJECT_NODE,
            MESSAGES_NODE,
            MODELS_NODE,
        )
        or web_access.is_web(str(tool.get("capability")))
        or tool_groups.is_github(tool)
    )


def coverage(
    tools: list[dict[str, Any]], evidence: list[tuple[str, dict[str, Any]]]
) -> tuple[list[str], list[str]]:
    """The machines a run asked, and the ones that could have answered the same kind of question
    and were not asked. "The same kind" is a capability family the run used (``omada`` of
    ``omada.clients``): a Wi-Fi question asked of the one node with the Omada connector names no
    GPU box as "not checked" (live 2026-11-17: five unrelated nodes headed the answer). Hub tools
    (notes, web, Topcoat itself) are no machines and appear in neither list."""
    live = [
        (str(src.get("node")), str(src.get("capability") or ""))
        for tag, src in evidence
        if tag == "live" and src.get("node")
    ]
    machines = [(n, c) for n, c in live if not _virtual({"node": n, "capability": c})]
    asked = sorted({n for n, _ in machines})
    families = {c.split(".", 1)[0] for _, c in machines if c}
    could = {
        str(t["node"])
        for t in tools
        if not _virtual(t) and str(t.get("capability") or "").split(".", 1)[0] in families
    }
    return asked, sorted(could - set(asked))


EVIDENCE_EXCERPT_CHARS = 8000
# a stopped research run answered with plain text: from this length it is a write-up worth keeping
WRITE_UP_MIN_CHARS = 400
WRITE_UP_MAX_CHARS = 60000
# the small model's look at one step may take this long; past it the step simply has no note
STEP_CHECK_SECONDS = 60.0


_SHELL_NOISE_FLAGS = set("rRniIlcsHhEFw")
_SHELL_TAIL = re.compile(r"\s*\|\s*(?:head|tail|wc|sort|uniq|less|more)(?:\s+[^|]*)?$")


# An id the model shortened or garbled ("281df60f-ce8f-4944-b0...", "22c53e4b-3c6a-4df5-a3ae-
# ba735b?" with two characters dropped inside; live 2026-11-18 in three of five Projekte runs: a
# refused call and a confusing line in the chat). Issue 2.2: Dev's drafts did not get there.
_FULL_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_ID_LIKE = re.compile(r"[0-9a-fA-F]{8}-")
_ID_START = re.compile(r'"[0-9a-fA-F]{8}-')  # a JSON value that begins like an id
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…)\s*$")
GARBLED_ID_MIN = 18  # characters a garbled id must share with the start of the one it means


def _common_start(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a.lower(), b.lower(), strict=False):
        if x != y:
            break
        n += 1
    return n


def expand_short_ids(value: Any, seen_text: str) -> tuple[Any, list[str]]:
    """``value`` with every shortened or garbled id replaced by the one full id of ``seen_text``
    (what the run has read) it means, and a note per replacement. It means an id when it is the
    beginning of it ("281df60f-ce8f-…") or shares at least GARBLED_ID_MIN characters with its
    beginning, more than with any other id read. A valid id, and a text that fits none or
    several equally, stays and is refused by the tool as before."""
    notes: list[str] = []
    seen = {i.lower() for i in _FULL_ID.findall(seen_text)}

    def mean(text: str) -> str | None:
        stem = _ELLIPSIS.sub("", text.strip())
        if not _ID_LIKE.match(stem) or _FULL_ID.fullmatch(stem):
            return None
        scored = [(u, _common_start(stem, u)) for u in seen]
        fits = [(u, n) for u, n in scored if n == len(stem) or n >= GARBLED_ID_MIN]
        if not fits:
            return None
        best = max(n for _, n in fits)
        top = [u for u, n in fits if n == best]
        return top[0] if len(top) == 1 else None

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str) and (one := mean(v)) is not None:
            notes.append(f"'{v.strip()}' was shortened; the hub used the full id {one}")
            return one
        return v

    return walk(value), notes


def normalise_shell(command: str) -> str:
    """A shell command as far as it asks the same thing: no trailing ``| head -n 20`` style
    tail, no ``2>&1``, no flags that only change how a match is shown (``-r``, ``-n``, ``-i``,
    ``-l`` …, also combined), quotes and trailing slashes of paths dropped."""
    text = " ".join(command.split())
    text = re.sub(r"\s*2>\s*(?:&1|/dev/null)", "", text)
    previous = None
    while previous != text:
        previous = text
        text = _SHELL_TAIL.sub("", text)
    tokens: list[str] = []
    for token in text.split(" "):
        flag = token[1:] if token.startswith("-") and not token.startswith("--") else ""
        if flag and set(flag) <= _SHELL_NOISE_FLAGS:
            continue
        token = token.strip("\"'")
        tokens.append(token.rstrip("/") if len(token) > 1 else token)
    return " ".join(tokens)


def _more_hits(depth: str | None, capability: str, call_input: Any) -> dict[str, Any] | None:
    """A research run's search input with the number of hits it asks for; ``None``: as it is."""
    if depth is None or capability != web_access.SEARCH or not isinstance(call_input, dict):
        return None
    return {**call_input, "limit": research_profile.SEARCH_HITS}


async def _chat_reads_unreviewed(db: AsyncSession, user_id: uuid.UUID, task: AgentTask) -> bool:
    """A chat check names no application (it keeps every server tool the person may use), so the
    chat it belongs to says whether it may read unreviewed dossiers: the Chat's own may, one in
    another program's window may not."""
    if task.origin != "chat" or task.application is not None or task.conversation_id is None:
        return False
    chat = await db.scalar(
        select(Conversation.application).where(
            Conversation.id == task.conversation_id, Conversation.user_id == user_id
        )
    )
    return (chat or DEFAULT_APPLICATION) in UNREVIEWED_APPLICATIONS


def _after_reading(caller: Caller, capability: str, result: Any) -> Caller:
    """The caller from a knowledge result on: with an unreviewed dossier in the run, writes
    need a card."""
    if capability in (SEARCH_CAPABILITY, READ_CAPABILITY) and holds_unreviewed(result):
        return replace(caller, card_only=True)
    return caller


# what changes the workshop's scratch copy (what repeated reads of it must not be judged against)
WORKSHOP_CHANGES = frozenset(
    {
        "repo.sync",
        "repo.start",
        "repo.edit",
        "repo.write",
        "repo.apply_patch",
        "repo.reset",
    }
)


REPEAT_HINT_INPUTS = 8  # the inputs a repeat refusal names


def _repeat_hint(capability: str, schema: Any = None) -> str:
    """What the agent may do instead of repeating a call: only what this capability offers, by
    the inputs its schema names (live U12: a filtered event read was told to change start_line,
    an input it does not have)."""
    if capability == READ_CAPABILITY:
        return "Read the next piece with its next_offset, or finish."
    if capability == SEARCH_CAPABILITY:
        return "Ask a different question, or read a document by its path, or finish."
    props = schema.get("properties") if isinstance(schema, dict) else None
    if isinstance(props, dict) and props:
        names = list(props)[:REPEAT_HINT_INPUTS]
        return (
            f"Make a different call: change what {capability} is asked "
            f"({', '.join(names)}), or finish."
        )
    return "Make a different call or finish."


def refusal_reason(
    node: str, capability: str, offered: list[dict[str, Any]], usable: list[dict[str, Any]]
) -> str:
    """Why a call to a tool this run does not offer is refused. ``offered`` is what the run may
    use, ``usable`` what the person may use at all. Three cases, so the model does not guess a
    different name: the node is outside the run's scope (pruefauftrag T2.2), the node is in the
    run but this capability's group is not, or the person cannot use it at all."""
    run_nodes = {t["node"] for t in offered}
    if node and node not in run_nodes and any(t["node"] == node for t in usable):
        return (
            f"node {node} is not part of this run's scope (servers: "
            f"{', '.join(sorted(run_nodes)) or 'none'}); "
            "the person can add it in the chat's server choice."
        )
    if any(t["node"] == node and t["capability"] == capability for t in usable):
        return (
            f"you cannot use that: {capability} on {node} belongs to a tool group this run "
            "does not include."
        )
    return "you cannot use that."


def _name_key(name: str) -> str:
    """A name as models garble it: case and punctuation ignored (as in resolve_capability)."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _offering(capability: str, tools: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """The (node, capability) pairs among ``tools`` that ``capability`` may mean (also written as
    ``docker_logs`` or a bare ``list``). A bare name that fits several capabilities of one node
    (``logs`` for docker.logs and journal.logs) gives all of them, so it is never picked."""
    caps: dict[str, list[str]] = {}
    for t in tools:
        caps.setdefault(str(t["node"]), []).append(str(t["capability"]))
    raw = capability.strip().strip("`'\"")
    out: list[tuple[str, str]] = []
    for node, names in sorted(caps.items()):
        cap, _ = prompts.resolve_capability(capability, names)
        if cap is not None:
            out.append((node, cap))
        elif raw and "." not in raw:
            end = _name_key(raw)
            out += [(node, c) for c in sorted(set(names)) if _name_key(c.rsplit(".", 1)[-1]) == end]
    return out


def _exists_on(offering: list[tuple[str, str]]) -> str:
    caps = {c for _, c in offering}
    if len(caps) == 1:
        return f"{caps.pop()} exists on: {', '.join(sorted({n for n, _ in offering}))}"
    return "it exists as: " + ", ".join(f"{c} on {n}" for n, c in sorted(offering))


def pick_node(capability: str, offered: list[dict[str, Any]]) -> tuple[str | None, str]:
    """A call that names no node (live round 5: ``"node": ""`` for docker.logs, refused four times
    with the whole capability list). Returns (node, note) when exactly one capability of one node
    of the run fits, else (None, why) when several do, or (None, "") when none does."""
    offering = _offering(capability, offered)
    if len(offering) == 1:
        node, cap = offering[0]
        return node, f"no node named: used {node}, the only server of this run that offers {cap}"
    if offering:
        return (
            None,
            f"no node named, and {_exists_on(offering)}. Call it again with one of them as node.",
        )
    return None, ""


def unnamed_refusal(
    capability: str, offered: list[dict[str, Any]], usable: list[dict[str, Any]]
) -> str:
    """Why a call without a node that no node of the run offers is refused, naming where the
    capability does exist for this person; "" when it exists nowhere they may look."""
    offering = _offering(capability, usable)
    if not offering:
        return ""
    run_nodes = {t["node"] for t in offered}
    inside = [(n, c) for n, c in offering if n in run_nodes]
    if inside:
        return (
            f"no node named, and {_exists_on(inside)}, but in a tool group this run does not "
            "include. Use another tool of this run, or finish and say what is missing."
        )
    return (
        f"no node named, and no server of this run offers it: {_exists_on(offering)}, which "
        f"this run does not include (servers: {', '.join(sorted(run_nodes)) or 'none'}). The "
        "person can add a server in the chat's server choice; use the servers of this run or "
        "finish."
    )


# input keys a model writes for the tool itself, not as an input of it
_TOOL_KEYS = ("node", "capability", "tool")


def drop_stray_keys(
    node: str, capability: str, call_input: dict[str, Any], schema: Any
) -> tuple[dict[str, Any], list[str]]:
    """Input keys that only repeat the tool's own name (#409, live round 5: inventory.list with
    ``{"inventory": "inventory"}`` failed as invalid_input and cost two steps). A key the schema
    does not know is dropped when it is the node's name or the capability's family or name, or
    when it is ``node``/``capability``/``tool`` and holds this node or capability. Keys the schema
    knows are never touched; without a schema nothing is dropped."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return call_input, []
    names = {node.casefold(), capability.casefold(), capability.split(".", 1)[0].casefold()}
    dropped = [
        k
        for k, v in call_input.items()
        if k not in props
        and (
            k.casefold() in names
            or (k.casefold() in _TOOL_KEYS and str(v).strip().casefold() in names)
        )
    ]
    if not dropped:
        return call_input, []
    return {k: v for k, v in call_input.items() if k not in dropped}, dropped


def _earlier_inputs(s: "_Run", node: str) -> list[tuple[str, dict[str, Any]]]:
    """(capability, input) of the run's calls on this node that brought a result, oldest first
    (``s.seen`` keeps the call keys in the order the results came)."""
    out: list[tuple[str, dict[str, Any]]] = []
    for key in s.seen:
        try:
            n, capability, call_input = json.loads(key)
        except (ValueError, TypeError):
            continue
        if n == node and isinstance(call_input, dict):
            out.append((str(capability), call_input))
    return out


def call_key(node: str, capability: str, call_input: dict[str, Any]) -> str:
    """What makes two tool calls "the same call": the node, the capability and the input as it
    reads after normalisation (a shell command without display flags and ``| head``, a search
    without case, punctuation and word order). A second call that asks the same is refused."""
    normalised: Any = call_input
    if capability == "shell.read" and isinstance(call_input.get("command"), str):
        normalised = {**call_input, "command": normalise_shell(call_input["command"])}
        normalised.pop("timeout_seconds", None)
    elif capability == SEARCH_CAPABILITY and isinstance(call_input.get("query"), str):
        words = sorted(set(re.findall(r"\w+", call_input["query"].casefold())))
        normalised = {**call_input, "query": " ".join(words)}
    return json.dumps([node, capability, normalised], sort_keys=True)


# errors that may pass by themselves: the same call may be tried again (everything else, a wrong
# path or an input the node refuses, gives the same answer the second time)
TRANSIENT_CODES = frozenset(
    {"timeout", "busy", "node_offline", "canceled", "interrupted", "internal", "runner_error"}
)
# applications whose runs are no look at the machines: no known-shape check there
CHECKLESS_APPLICATIONS = ("research", "dev", "project")
KEPT_OUTPUT_CHARS = 60_000  # what a run keeps of one output to show its next parts
NOTHING_NEW_AFTER = 3  # results in a row without anything new before the model is told so
NOTHING_NEW_HINT = (
    "\n(hub) Your last three calls brought nothing new: empty, or the same as an earlier result. "
    "If what you have answers the question, finish now and say what you looked at; otherwise "
    "make a different kind of look, not another variant of the same search."
)
# A line search over a log that is still being written answers the same lines with other counters
# (live U1 r14: four files.search results with the same three matches differed only in
# scanned_bytes, because Plex kept writing its log, so none counted as "the same result" and the
# run ended in repeats). For these searches the counters stay out of the comparison.
LINE_SEARCHES = ("files.search", "logs.search")
SEARCH_COUNTERS = frozenset(
    {
        "scanned",
        "scanned_bytes",
        "took_ms",
        "bytes",
        "size",
        "mtime",
        "files_searched",
        "files_not_searched",
        "files_without_match",
        "files_after_until",
        "files_before_since",
        "related_ids",
    }
)


def _without_counters(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_counters(v) for k, v in value.items() if k not in SEARCH_COUNTERS}
    if isinstance(value, list):
        return [_without_counters(v) for v in value]
    return value


# Results that echo what they searched (#753: windows.events `scope`, and its `note` on an empty
# answer): the echo holds the resolved window, which moves with the clock ("since 24h" is another
# time stamp on every call), so the same events would never count as "the same result". The
# events alone are compared, as before the echo.
SCOPE_ECHO = {"windows.events": frozenset({"scope", "note"})}


def result_digest(capability: str, output: Any, full: str) -> str:
    """What two results must share to be "the same result": the text shown, or for a line search
    its matches without the counters that grow with a log still being written."""
    if capability in LINE_SEARCHES and isinstance(output, dict):
        kept = _without_counters(output)
        full = json.dumps(kept, sort_keys=True, ensure_ascii=False, default=str)
    elif capability in SCOPE_ECHO and isinstance(output, dict):
        echo = SCOPE_ECHO[capability]
        kept = {k: v for k, v in output.items() if k not in echo}
        full = json.dumps(kept, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(full.encode("utf-8", "replace")).hexdigest()


_EMPTY_KEYS = ("data", "hits", "items", "results", "events", "matches", "lines")
# the workshop's answer to a range after the end of a file (node/internal/workshop/caps.go)
_PAST_THE_END = re.compile(r"(\S+) has only (\d+) lines")


def says_nothing(output: Any) -> bool:
    """A tool output that holds no finding: an empty list under its usual key, or a count of 0."""
    if not isinstance(output, dict):
        return output in (None, "", [], {})
    if output.get("count") == 0:
        return True
    return any(k in output and output[k] in ([], {}, None, "", 0) for k in _EMPTY_KEYS)


CUT_NOTE = "cut for the prompt; the same call again shows the next part"
DROPPED_MARK = "[output folded to save room"
_REF_HEAD = re.compile(r"^\[(E\d+)\]")
_START_CUT = "\n[… cut]"
_END_CUT = "[… earlier lines left out]\n"


@dataclass
class KeptOutput:
    """One tool output as the run keeps it: what was shown first, and where the part not yet
    shown begins. A log was cut at its start (the newest lines are shown), so its next part lies
    before what was shown; anything else goes on after it."""

    text: str
    first: str
    newest: bool
    total: int
    pos: int = -1  # forward: next start; backward (a log): end of the part not yet shown
    parts: int = 0  # how many next parts were shown
    # next parts shown since the first look or the last rewind, and the most there ever were: a
    # part the model saw before the result left the prompt is no news when it is shown again
    since_rewind: int = 0
    furthest: int = 0
    last_new: bool = True  # the part just shown was never shown before

    def left(self) -> int:
        """Characters not shown yet (the kept part that is still to come, and what was not kept)."""
        if self.newest:
            return self.pos + self.total - len(self.text)
        return max(0, len(self.text) - self.pos) + self.total - len(self.text)

    def __post_init__(self) -> None:
        if self.pos >= 0:
            return
        if self.newest:  # the kept text is the tail of the output (see ``kept``)
            cut = self.first.startswith(_END_CUT)
            self.pos = len(self.text) - (len(self.first) - len(_END_CUT)) if cut else 0
        else:
            cut = self.first.endswith(_START_CUT)
            self.pos = len(self.first) - len(_START_CUT) if cut else len(self.text)

    def rewind(self) -> bool:
        """Start the parts again after the first one; whether there is a next part to ask for."""
        self.pos = -1
        self.since_rewind = 0
        self.__post_init__()
        return self.pos > 0 if self.newest else self.pos < len(self.text)

    @classmethod
    def kept(cls, full: str, shown: str, newest: bool) -> "KeptOutput":
        text = full[-KEPT_OUTPUT_CHARS:] if newest else full[:KEPT_OUTPUT_CHARS]
        return cls(text, shown, newest, len(full))

    def _count_part(self) -> None:
        self.parts += 1
        self.since_rewind += 1
        self.last_new = self.since_rewind > self.furthest
        self.furthest = max(self.furthest, self.since_rewind)

    def next_part(self, limit: int) -> tuple[str, str] | None:
        """The next part not yet shown and a note for its header, or ``None`` when all is shown."""
        limit = max(limit, 500)
        if self.newest:
            if self.pos <= 0:
                return None
            start = max(0, self.pos - limit)
            part, self.pos = self.text[start : self.pos], start
            self._count_part()
            more = (
                f"\n[… earlier lines: about {-(-start // limit)} more part(s); ask the same again]"
                if start > 0
                else "\n[the earliest lines: all of it has been shown now; do not ask again]"
            )
            return part + more, f"continued: earlier lines, {len(part)} characters"
        if self.pos >= len(self.text):
            return None
        part = self.text[self.pos : self.pos + limit]
        first, self.pos = self.pos + 1, self.pos + len(part)
        self._count_part()
        if self.pos < len(self.text):
            part += "\n[… cut; ask the same again for the next part]"
        elif len(self.text) < self.total:
            part += f"\n[the rest of the {self.total} characters is not kept]"
        else:
            part += "\n[end: this was the last part, all of it has been shown; do not ask again]"
        return part, f"continued: characters {first}-{self.pos} of {self.total}"


def log_page_cap(
    node: str,
    capability: str,
    call_input: Any,
    ref: str,
    kept: KeptOutput,
    pages: int,
    tools: list[dict[str, Any]],
) -> str:
    """Why the next page of a log is not shown, and what finds the answer instead (#530)."""
    given = call_input if isinstance(call_input, dict) else {}
    offered = {t["capability"] for t in tools if t.get("node") == node}
    search_props = next(
        (
            (t.get("input_schema") or {}).get("properties") or {}
            for t in tools
            if t.get("node") == node and t["capability"] == "logs.search"
        ),
        {},
    )
    why = (
        f"you have read {kept.parts} more part(s) of this log after [{ref}]"
        if kept.parts >= LOG_PAGES_PER_CALL
        else f"this run has read {pages} log parts already"
    )
    text = (
        f"No next part: {why}, and about {kept.left()} characters are still not shown. Paging "
        "back through a log rarely finds the cause and costs a step per part."
    )
    if "logs.search" in offered:
        search: dict[str, Any] = {
            "pattern": "<the error or word you look for>",
            "since": "<how far back>",
        }
        if capability == "journal.logs":
            search["where"] = "journal"
            if isinstance(given.get("unit"), str) and given["unit"]:
                search["unit"] = given["unit"]
        else:
            search["where"] = "containers"
            if isinstance(given.get("container"), str) and given["container"]:
                search["container"] = given["container"]
        text += (
            f" Search the log instead: logs.search {json.dumps(search, ensure_ascii=False)} on "
            f"{node}; it reads further back and shows only the matching lines."
        )
        if "level" in search_props:
            text += ' For the error lines without a word to look for: "level": "error".'
    if capability in ("docker.logs", "compose.logs") and "docker.inspect" in offered:
        text += (
            " Why a container stops or restarts: docker.inspect shows its exit code, OOM flag, "
            "restart count and health."
        )
    return text + " Or finish with what you have and say how far back you read."


CUT_CALL_SHOWN = 300
CONTEXT_MARGIN_TOKENS = 512  # chat template, role markers and the rounding of the estimate
MIN_PROMPT_CHARS = 8000  # below this a run cannot work at all; the context note says so


def replayable_call(call: dict[str, Any]) -> dict[str, Any]:
    """A native call as it may be sent back to the model. A call that was cut off at the output
    limit carries half a JSON text as its arguments, and a llama-server refuses the whole next
    request (HTTP 500 "Failed to parse tool call arguments") when its history holds one: the run
    would end as "model unavailable" because the model wrote too much. The id stays (the error
    that answers it needs it); the arguments become ``{}``."""
    args = call.get("arguments")
    if isinstance(args, str):
        try:
            if isinstance(json.loads(args), dict):
                return call
        except ValueError:
            pass
    elif isinstance(args, dict):
        return call
    return {**call, "arguments": "{}"}


def _asked_before(seen: dict[str, str], node: str, capability: str, limit: int = 8) -> str:
    """The last few things this tool was already asked, for the refusal of a repeat: a small model
    that is told only "you asked that" asks a near-identical thing next; a list of what it has
    asked lets it choose something else (or see that it has enough and finish)."""
    asked: list[str] = []
    for key in seen:
        try:
            n, c, given = json.loads(key)
        except ValueError:
            continue
        if n != node or c != capability or not isinstance(given, dict):
            continue
        value = next((v for v in given.values() if isinstance(v, str) and v), None)
        if value:
            asked.append(" ".join(value.split())[:80])
    if len(asked) < 2:
        return ""
    return " Already asked with this tool: " + "; ".join(f'"{x}"' for x in asked[-limit:]) + "."


def file_read_key(node: str, capability: str, call_input: dict[str, Any]) -> str | None:
    """Which file a read call opens, whatever line range or ``find`` it asks for; ``None`` when the
    call reads no single file. A model that cannot find what it looks for moves the range of the
    same file again and again; the exact-call check never sees that, a count per file does."""
    path = call_input.get("path")
    if not isinstance(path, str) or not path:
        return None
    if capability == "repo.read":
        return json.dumps([node, capability, call_input.get("repo"), path])
    if capability == "github.read" and call_input.get("what") == "file":
        return json.dumps([node, capability, call_input.get("repo"), call_input.get("ref"), path])
    return None


def first_unread(shown: list[tuple[int, int]], start: int) -> int:
    """The first line at or after ``start`` that no read of the run has shown yet."""
    line = start
    for first, last in sorted(shown):
        if first <= line <= last:
            line = last + 1
    return line


def unread_parts(shown: list[tuple[int, int]], total: int) -> list[tuple[int, int]]:
    """The line ranges of a file of ``total`` lines that no read of the run has shown yet."""
    parts: list[tuple[int, int]] = []
    line = first_unread(shown, 1)
    while line <= total:
        end = min([first - 1 for first, _ in shown if first > line] + [total])
        parts.append((line, end))
        line = first_unread(shown, end + 1)
    return parts


def reads_unread_lines(
    call_input: dict[str, Any], shown: list[tuple[int, int]], total: int | None
) -> bool:
    """Whether a file read would show lines the run has not seen yet. A read that moves on into
    the unread part of a long file is no search (live 2026-12-07: a 2796-line file, read in four
    windows, was refused at line 1000 and the answer said the rest was "not read").

    The read shows one window from ``start_line`` (``end_line`` alone does not move it), so the
    unread line must lie within a window's reach of the start, else a model that moves the start
    by a line at a time (2, 3, 4, ...) would read shown lines again past the budget. A window is
    taken to be as long as the longest one the run has seen of this file."""
    if total is None or not shown:
        return False
    start, end = call_input.get("start_line", 1), call_input.get("end_line")
    if not isinstance(start, int) or isinstance(start, bool) or start < 1:
        return False
    if not isinstance(end, int) or isinstance(end, bool) or end > total:
        end = total
    reach = max(last - first + 1 for first, last in shown)
    return first_unread(shown, start) <= min(end, start + reach - 1)


def window_lines(output: Any, nxt: int | None) -> tuple[tuple[int, int], int] | None:
    """The lines a windowed file read showed (``read_window``: up to the line before ``nxt``, or to
    the end) and the file's number of lines; None for an output without line numbers."""
    if not isinstance(output, dict):
        return None
    start, total = output.get("start_line"), output.get("total_lines")
    if not isinstance(start, int) or not isinstance(total, int):
        return None
    return (start, nxt - 1 if nxt is not None else total), total


def range_hint(full: str, shown: str) -> str:
    """The note after an output that was cut: which lines are shown, how many there are, and how
    to read the next range (``sed -n``) instead of asking for the whole file again."""
    total = full.count("\n") + 1
    last = shown.count("\n") + 1
    nxt = f"sed -n '{last + 1},{min(total, last + last)}p' FILE"
    return f"\n[lines 1-{last} of {total} shown; next range: {nxt}]"


# machine tools with a rule of their own (file reads, the web budget, the workshop's steps): no
# max_same_tool; the hub's own views (Akten, notes, wiki, messages ...) never count either
SAME_TOOL_EXEMPT = ("files.read", "web.", "repo.")


@dataclass(frozen=True)
class Limits:
    """One run's limits (a later "Continue" starts a new run with fresh ones)."""

    max_turns: int = 24
    max_tool_calls: int = 16
    time_budget_seconds: float = 600.0
    # upper limit of one model answer, 0 = none: a run ends on a silent model, not on the clock
    model_timeout_seconds: float = 0.0
    model_retry_seconds: float = 10.0
    observation_chars: int = 3500
    context_chars: int = 20000
    max_format_errors: int = 3
    max_repeats: int = 3
    # reads of one file (other ranges or ``find`` count) before the next one is refused as a repeat
    max_file_reads: int = 4
    # calls of one machine tool on one node before the next is refused (live 2026-12-19, issue 2.75:
    # 13 files.list through download folders, health.check and kuma.monitors five times each)
    max_same_tool: int = 4
    # the most a reply may have. A finish carries the summary and every finding as JSON, so
    # this is not small: a cut-off finish was the commonest way a good run ended in bad_format
    max_output_tokens: int = 1536
    native_output_tokens: int = 2048  # a native call may follow a long reasoning
    tools_wait_seconds: float = 60.0
    # tool calls one model answer may carry (a model that knows it needs several independent
    # looks asks for them together: one model turn instead of one per call); 1 = one at a time
    max_parallel_calls: int = 4
    min_context: int = 16384  # the context of one slot an agent with tools needs; 0 = no hint
    # the internet (web.search / web.fetch) is asked a little: a simple question must not become
    # nine calls (E3-04); a usable page ends it earlier (web_access.WebBudget)
    max_web_searches: int = 3
    max_web_fetches: int = 2
    # one repo.test_status call of the agent waits for its test run up to this long (the hub asks
    # the node again and again, 15 s at a time): the model does not spend a turn per 15 seconds
    test_wait_seconds: float = 120.0
    # the small model that looks at each tool step of a Gründlich run (step_check.py); "" = no look
    step_check_model: str = ""
    # research (research_profile.py): a run that makes no progress for this many model turns in a
    # row (no new evidence) ends; 0 = off. The web budget can stop asking for an answer at the
    # first usable page (a server check) or let the run read on (research).
    max_stalled_turns: int = 0
    # a server check: results in a row that were the same as an earlier one before the model is
    # asked for its answer (``agent_same_results_stop``); 0 = off. Research, Development and
    # Projects keep looking (a test run that fails the same way again is news there)
    max_same_results: int = 0
    # hooks a block program may switch (agent_hooks.py): the rules on the answer before it is
    # delivered, and the second model that reads the draft against the tool results
    check_claims: bool = True
    second_reader: bool = True
    stop_web_at_usable: bool = True
    max_web_attempts: int = web_access.MAX_WEB_ATTEMPTS

    @classmethod
    def of(cls, s: Settings) -> "Limits":
        return cls(
            max_turns=s.agent_max_turns,
            max_tool_calls=s.agent_max_tool_calls,
            time_budget_seconds=s.agent_time_budget_seconds,
            model_timeout_seconds=s.agent_model_hard_cap_seconds,
            model_retry_seconds=s.agent_model_retry_seconds,
            observation_chars=s.agent_observation_chars,
            context_chars=s.agent_context_chars,
            tools_wait_seconds=s.agent_tools_wait_seconds,
            min_context=s.agent_min_context,
            max_web_searches=s.agent_max_web_searches,
            max_web_fetches=s.agent_max_web_fetches,
            max_same_results=s.agent_same_results_stop,
        )


def admin_frame(limits: Limits, settings: Settings) -> Limits:
    """Verwaltung's larger room for one output and the prompt (``admin_observation_chars``,
    ``admin_context_chars``), never smaller than ``limits`` already has."""
    return replace(
        limits,
        observation_chars=max(limits.observation_chars, settings.admin_observation_chars),
        context_chars=max(limits.context_chars, settings.admin_context_chars),
    )


@dataclass
class Completion:
    text: str
    tokens: int = 0
    model: str = ""
    # the model's native tool calls (OpenAI ``tool_calls`` entries), if it made any
    tool_calls: list[dict[str, Any]] | None = None
    # why the model stopped: "stop", "tool_calls", "length" (max_tokens hit: the answer is cut off)
    finish_reason: str = ""
    # what the model is loaded with (context of one slot) and where, when the hub knows
    context_length: int | None = None
    node: str | None = None
    prompt_tokens: int = 0  # what the model counted for the prompt of this request (0 = unknown)
    reasoning_chars: int = 0  # what a reasoning model thought before its answer (characters)


def thought_out(c: Completion) -> bool:
    """The model stopped at ``max_tokens`` while still thinking: no answer, no call, only
    reasoning. llama-server counts the thinking against the same limit as the answer, so asking
    for a shorter answer misreads it (live U2/U5: 4 of 7 requests ended so, each ~52 s)."""
    if c.finish_reason != "length" or c.tool_calls:
        return False
    text = (c.text or "").strip()
    if not text:
        return c.reasoning_chars > 0
    # a server that leaves the thinking in the answer (no reasoning split): a ``<think>`` block
    # that never closed is the same case, whatever the model
    return text.startswith("<think>") and "</think>" not in text


class ModelFailure(Exception):
    """No model answer: nothing can serve it, it timed out, it answered garbage. ``retry`` says
    that asking again a little later may work (no node could serve the model right now)."""

    def __init__(
        self, message: str, retry: bool = False, reason: str = "", code: str = "", node: str = ""
    ) -> None:
        super().__init__(message)
        self.retry = retry
        # why, where a node said so: insufficient_memory, insufficient_disk, … (see the gateway)
        self.reason = reason
        self.code = code  # the gateway's code (model_unavailable, …), "" when there was none
        self.node = node  # the one node the request was bound to, "" when any node could take it


class NativeUnsupported(ModelFailure):
    """The model (or the server behind it) refuses native tool calls: ``tools`` is not accepted."""


class Truncated(prompts.ActionError):
    """The model hit the output limit (``finish_reason`` length) in the middle of its answer: it
    is not "an invalid action", it is too long. ``call`` is the cut native call, if there was
    one."""

    def __init__(self, message: str, call: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.call = call


class CallError(prompts.ActionError):
    """A native tool call that is no valid action; ``call`` is what the model sent (its id is
    answered with the error)."""

    def __init__(self, message: str, call: dict[str, Any]) -> None:
        super().__init__(message)
        self.call = call


class ModelPort(Protocol):
    """``complete`` asks once. With ``tools`` (OpenAI function definitions) the model may answer
    with ``tool_calls``. A port may also have ``tool_mode(model)`` -> auto | native | json (how
    this model is talked to; absent = json) and ``prefer_json(model)`` (remember that native did
    not work)."""

    async def complete(
        self,
        messages: list[dict[str, Any]],
        model: str | None,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> Completion: ...


class ToolsPort(Protocol):
    async def available(self, caller: Caller) -> list[dict[str, Any]]: ...

    async def invoke(
        self,
        caller: Caller,
        node_id: uuid.UUID,
        capability: str,
        tool_input: dict[str, Any],
        task_id: uuid.UUID | None = None,
    ) -> dict[str, Any]: ...


Publish = Callable[[str, dict[str, Any]], None]


def utcnow() -> datetime:
    return datetime.now(UTC)


class AgentLoop:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        model: ModelPort,
        tools: ToolsPort,
        publish: Publish,
        limits: Limits,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.model = model
        self.tools = tools
        self.publish = publish
        self.limits = limits
        # the live settings (set by the agent service): Research reads its frame's numbers there
        self.settings: Settings | None = None
        self._sleep = sleep
        # set by the agent service when proposals (E3-01b) are switched on
        self.proposals: Any = None
        # E7-01: notes and pauses from the person, read before each turn (set by main)
        self.steering: SteeringBoard | None = None
        # a second model reads the draft before it goes out (PreAnswerCheck); None = off
        self.precheck: Any = None
        # a chat check starts with the tool groups its question names (set from the settings)
        self.auto_groups = True
        # a run with many tools starts with the clear groups, the rest on request (tool_loading)
        self.lazy_tools = True
        # told when a task starts or ends (``started``, ``done``, ``failed``, ``canceled``), so a
        # request that waits for it can be answered (PPH-05); a failure here never fails the task
        self.lifecycle: Callable[[uuid.UUID, uuid.UUID, str], Awaitable[None]] | None = None

    # --- storage helpers: short sessions, every write through the owner's store ------------

    @asynccontextmanager
    async def _store(self, user_id: uuid.UUID) -> AsyncIterator[AgentStore]:
        async with self.sessionmaker() as db:
            yield AgentStore(db, user_id)

    def _announce(self, task: AgentTask) -> None:
        self.publish("agent_task", task_event(task))

    async def _step(
        self, user_id: uuid.UUID, task_id: uuid.UUID, kind: str, data: dict[str, Any]
    ) -> None:
        async with self._store(user_id) as store:
            task = await store.get(task_id)
            if task is None:
                return
            step = await store.add_step(task, kind, data)
            self.publish(
                "agent_step", {"task_id": str(task_id), "seq": step.seq, "_user": str(user_id)}
            )

    async def _steer(self, s: "_Run") -> float:
        """What the person said to the running check, read before a turn: a pause holds the check
        here (the time it waited is returned, so it does not eat the budget), notes become a
        message in the transcript like a tool result — text from the person who asked, nothing
        that widens the check's rights or tools."""
        board = self.steering
        if board is None:
            return 0.0
        waited = 0.0
        if board.is_paused(s.task_id):
            await self._step(s.user_id, s.task_id, "note", {"text": "steer: paused by the person"})
            waited = await board.wait_while_paused(s.task_id)
            await self._step(s.user_id, s.task_id, "note", {"text": "steer: resumed"})
        for text in board.take(s.task_id):
            await self._observe(s, "user_note", f"{NOTE_FROM_PERSON}{text}")
        return waited

    async def _finish(
        self, user_id: uuid.UUID, task_id: uuid.UUID, status: str, **fields: Any
    ) -> None:
        if self.steering is not None and status in ("done", "failed", "canceled"):
            self.steering.forget(task_id)
        async with self._store(user_id) as store:
            task = await store.get(task_id)
            if task is None or task.status == "canceled":  # a cancel wins over a late result
                return
            await store.set_status(task, status, **fields)
            research_done = status == "done" and task.application == research_profile.APPLICATION
            # a thorough research becomes a report (report_service), not a library copy as well;
            # a block program's research is filed by the program itself (#610, blocks/service.py:
            # one research, one report), and a part of it files none (#354)
            files_report = (
                research_done
                and task.origin != BLOCK_ORIGIN
                and research_profile.files_report(task.prompt, False)
            )
            if status == "done" and task.origin == "tasks" and not files_report:
                await self._file_report(store, task)
            self._announce(task)
        if files_report:  # a thorough research ends as a report in the Ablage (D102)
            await report_service.try_file_for_task(
                self.sessionmaker,
                user_id,
                task_id,
                self.report_titler(user_id, task_id),
                getattr(self.settings, "search_mark_engines", ""),
            )
            from topcoat_hub import secretary

            await secretary.report_filed(
                self.sessionmaker, user_id, task_id, self._ask_about_sources
            )
        if status in ("done", "failed", "canceled"):
            await self.tell(user_id, task_id, status)

    async def _ask_about_sources(self, messages: list[dict[str, str]], model: str) -> str:
        return (await self.model.complete(messages, model, answer_conflicts.MAX_TOKENS)).text

    def report_titler(self, user_id: uuid.UUID, task_id: uuid.UUID) -> report_service.Titler:
        """A report's title from one short call to the model that ran the research."""

        async def make(
            language: str, question: str, summary: str, chapters: list[str]
        ) -> str | None:
            async with self._store(user_id) as store:
                task = await store.get(task_id)
                model = task.model if task is not None else None
            msgs = report_service.title_messages(language, question, summary, chapters)
            c = await self.model.complete(msgs, model, TITLE_TOKENS)
            title = report_service.clean_title(c.text)
            if title is None:
                log.info(
                    "report: no usable title from %s (finish %s): %r",
                    c.model or model,
                    c.finish_reason,
                    (c.text or "")[-200:],
                )
            return title

        return make

    async def tell(self, user_id: uuid.UUID, task_id: uuid.UUID, event: str) -> None:
        if self.lifecycle is None:
            return
        try:
            await self.lifecycle(user_id, task_id, event)
        except Exception:
            log.exception("agent: the lifecycle hook failed for task %s (%s)", task_id, event)

    async def _file_report(self, store: AgentStore, task: AgentTask) -> None:
        """The report of a handed-over task goes to the library, not into a chat. A failure to
        file it never fails the task."""
        try:
            card = report.build(task, await store.evidence(task.id))
            body = report.text(card) if card else (task.summary or "")
            if not body.strip():
                return
            await ArtifactStore(store.db, task.user_id).put_report(task.id, task.title, body)
            await store.db.commit()
        except Exception:
            log.exception("agent: could not file the report of task %s", task.id)
            await store.db.rollback()

    # --- the run ---------------------------------------------------------------------------

    async def run(
        self,
        task_id: uuid.UUID,
        user_id: uuid.UUID,
        limits: Limits | None = None,
        hooks: dict[str, Any] | None = None,
    ) -> None:
        lim = limits or self.limits
        started = time.monotonic()
        deadline = started + lim.time_budget_seconds
        async with self._store(user_id) as store:
            task = await store.get(task_id)
            if task is None or task.status in ("done", "failed", "canceled"):
                return
            research_depth: str | None = None
            if task.application == research_profile.APPLICATION:
                # Research is not run with the limits of a server check; a request names its
                # frame in its prompt, so a task started again reads the same one
                research_depth = research_profile.depth_in_prompt(task.prompt)
                if limits is None and self.settings is not None:
                    lim = research_profile.limits_for(self.settings, research_depth, lim)
                    deadline = started + lim.time_budget_seconds
            elif task.application == "admin" and limits is None and self.settings is not None:
                lim = admin_frame(lim, self.settings)
            if hooks:  # what a block program switched on top of the application's frame
                lim = agent_hooks.apply(
                    lim, hooks, getattr(self.settings, "step_check_model", "") or ""
                )
            user = await store.db.get(User, user_id)
            # an API key never runs with admin rights, and neither does a task it started (D29)
            admin = task_is_admin(user.role if user else None, task.via)
            await store.set_status(
                task, "running", runs=task.runs + 1, started_at=task.started_at or utcnow()
            )
            self._announce(task)
            prompt, model, scope = task.prompt, task.model, task.scope
            # a block program hands on that it read the screen before it started this task (D131)
            screen_read = bool((task.scope or {}).get(screen_reads.SCOPE_KEY))
            application = task.application
            chat_dossiers = await _chat_reads_unreviewed(store.db, user_id, task)
            allowed = frozenset(task.capabilities) if task.capabilities is not None else None
            origin = task.origin
            person_text = task.person_text or ""
            steps = list(await store.steps(task_id))
            evidence = list(await store.evidence(task_id))
        await self.tell(user_id, task_id, "started")
        # a task of no application of its own (a chat check) keeps the application of the chat
        # that started it, so the model of its row is used (SCH-04)
        set_job_context(
            user_id=user_id,
            task_id=task_id,
            **({"application": application} if application else {}),
            # a reviewer run is the second look at a message: its model comes from the check row
            role="check" if origin == "review" else None,
            # a part of a research team takes the node with the fewest agent runs (#354 step 5)
            part=research_profile.is_part(prompt, origin == BLOCK_ORIGIN) or None,
        )
        # what this run's loads need (D135): its own floor, and the whole card for heavy work
        set_context_need(
            lim.min_context,
            context_fill.wants_fill(
                origin, application, getattr(self.settings, "context_fill", False)
            ),
        )
        caller = Caller(
            user_id,
            admin,
            "agent",
            application,
            # a chat check and a planner run prepare their writes; the person's click applies them
            stage_writes=origin in ("chat", "planner"),
            chat_reads_unreviewed=chat_dossiers,
            task_id=task_id,
            allowed_capabilities=allowed,
            project_scope=project_scope_of(scope),
        )
        for row in evidence:  # a run that is taken up again keeps what it read
            source = row.source or {}
            caller = _after_reading(caller, str(source.get("capability")), row.excerpt)

        # what the task may reach before a topic narrows its tools: the application's ceiling and
        # the person's choice of servers and groups, which bound its proposals as well
        task_scope = scope
        narrowed: list[str] = []
        if origin == "chat" and self.auto_groups:
            scope, narrowed = tool_groups.auto_scope(
                prompt, scope, await self.tools.available(caller)
            )
        tools = await self._wait_for_tools(caller, lim, scope)
        if not tools:
            await self._finish(
                user_id,
                task_id,
                "failed",
                stop_reason="no_tools",
                error="no capability this user may run is available (is a tool node connected?)",
            )
            return

        # the first thing a run settles: has it the tools for what it is asked? Not after minutes
        # of thinking, but before the first model turn (a resumed run was settled when it began)
        # (a run of the hub's own — a review, a planner — is told what it is to do, not asked)
        lacking = (
            []
            if steps or origin in ("review", "planner")
            else tool_groups.missing_tools(prompt, tools)
        )
        if lacking:
            have = tool_groups.tools_summary(tools)
            await self._step(
                user_id,
                task_id,
                "note",
                {"text": f"No tool for: {', '.join(lacking)}. The agent can look at: {have}."},
            )
            await self._finish(
                user_id,
                task_id,
                "failed",
                stop_reason="tools_missing",
                error=(
                    f"the agent has no tool for {', '.join(lacking)} here (it can look at: {have}) "
                    "— switch the tool group on in the conversation or connect a node that "
                    "offers it"
                ),
            )
            return

        transcript: list[dict[str, Any]] = []
        for s in steps:
            if s.kind == "assistant":
                item: dict[str, Any] = {"role": "assistant", "content": s.data.get("content", "")}
                if isinstance(s.data.get("native"), dict):
                    item["call"] = replayable_call(s.data["native"])
                transcript.append(item)
            elif s.kind == "observation":
                item = {"role": "user", "content": s.data.get("text", "")}
                if s.data.get("tool_call_id"):
                    item["call_id"] = s.data["tool_call_id"]
                transcript.append(item)
        tags = {e.ref: e.tag for e in evidence}
        seen = {
            e.source.get("key", ""): e.ref for e in evidence if isinstance(e.source.get("key"), str)
        }
        state = _Run(task_id, user_id, caller, prompt, model, transcript, tags, seen, lim)
        if self.lazy_tools:  # many tools: the clear ones now, the others on request
            # the groups the person named, not the hub's long task text around the question
            # (live 2026-12-19: an 8,000-character chat check named nearly every group, loaded
            # 49 tools and crawled on the laptop's CPU)
            named_by = person_text or prompt
            state.loaded_groups = tool_loading.initial(named_by, tools, caller.application)
        state.row_model = model is None  # the row of its application picks the model and node
        state.branches.of_prompt(prompt)
        state.workshop.of_prompt(prompt)
        if any(str(t["capability"]).startswith("repo.") for t in tools):
            state.repos = await self._repos(user_id)
        state.name_notes = await self._name_notes(user_id, application, prompt)
        # a date or moment in the question is on the person's wall clock (question_time)
        state.zone = hub_clock.zone(
            await user_zone(self.sessionmaker, user_id, getattr(self.settings, "hub_timezone", ""))
        )
        if research_depth is not None and user is not None and user.role == "admin":
            # the same reach as topcoat.state: every machine's hardware only for an admin
            state.machine_facts = await self._machine_facts()
        state.scope = scope
        # Topcoat's own state reads the chat's scope from the caller (pruefauftrag T2.3)
        state.caller = replace(caller, scope=scope)
        state.deadline = deadline
        if narrowed and not steps:
            await self._step(
                user_id,
                task_id,
                "note",
                {
                    "text": "The question names a topic, so the agent was offered only these "
                    f"tool groups: {', '.join(narrowed)}."
                },
            )
        state.proposable = await self._proposable(caller, origin, task_scope)
        if application == "project":  # Projekte writes tasks: which application can do what
            async with self.sessionmaker() as db:
                state.catalogue = app_catalogue.section(await app_catalogue.catalogue(db))
        state.can_write = any(writes(str(t.get("capability") or "")) for t in tools)
        state.web = web_access.WebBudget(
            lim.max_web_searches,
            lim.max_web_fetches,
            stop_at_usable=lim.stop_web_at_usable,
            max_attempts=lim.max_web_attempts,
        )
        # the URLs the person wrote themselves may be fetched; the run finds the rest through its
        # own searches (finding 03: no URL a model made up). Only the person's own text counts,
        # not the prompt: that also carries model text (earlier answers, a dossier, a report)
        state.web.origins.of_person(person_text)
        # nothing goes to the internet after the run read the screen (D131): this task's own reads
        # after a restart, the coordinator's or another check's, or a block program's before it
        if not screen_read:
            async with self.sessionmaker() as db:
                screen_read = await screen_reads.read_in_run(db, user_id, task_id)
        state.web.screen_read = screen_read
        state.research_depth = research_depth
        state.progress_mark = state.informative
        mode = await self._tool_mode(model)
        state.mode, state.auto = ("json" if mode == "json" else "native"), mode == "auto"
        if (
            steps
            and steps[-1].kind == "assistant"
            and isinstance(steps[-1].data.get("native"), dict)
        ):
            state.pending_call = steps[-1].data["native"].get("id")

        checked = False
        if (
            not steps
            and origin in ("chat", "tasks")  # a person's question, not a program's or the hub's
            and research_depth is None
            and application not in CHECKLESS_APPLICATIONS
            and getattr(self.settings, "admin_checks", False)
        ):  # a question of a known shape: the hub looks first, the model words it (admin_checks)
            checked = await self._check(state, tools)
        if (
            not steps
            and not checked
            and origin in ("chat", "tasks", "block")  # a check with a question, not the hub's own
            and research_depth is None
            and getattr(self.settings, "agent_staged", False)
        ):  # Phase 1: plan the check in steps, each with a fresh context (agent_stages.py)
            await self._plan(state, tools)

        # resuming: an answer that asked for a tool (or to finish) and was never acted on
        if steps and steps[-1].kind == "assistant":
            try:
                pending = prompts.parse_action(steps[-1].data.get("content", ""))
            except prompts.ActionError:
                pending = None
            if isinstance(pending, prompts.Finish):
                await self._conclude(state, pending, None)
                return
            if isinstance(pending, prompts.ToolAction):
                await self._tool(state, pending, tools)

        format_errors = 0
        while True:
            if state.answered:
                # the answer went out (also by a call resumed above): the run ends with its
                # finish, no tool is offered again (live 2026-12-05: gpt-oss sent the same
                # answer nine more times)
                await self._wrap_up(state, ANSWERED, deadline)
                return
            deadline += await self._steer(state)  # a pause does not use up the time budget
            # nor does a wait for the search gate (throttle, retry of a blocked engine)
            deadline += search_gate.take_waited(state.task_id)
            if state.turns >= lim.max_turns:
                await self._wrap_up(state, "max_turns", deadline)
                return
            if state.calls >= lim.max_tool_calls:
                await self._wrap_up(state, "max_tool_calls", deadline)
                return
            st = state.stages
            if st is not None and state.calls - st.start_calls >= st.budget():
                if st.final:  # the answer step looked enough: it writes the answer now
                    await self._wrap_up(state, STAGE_ANSWER, deadline)
                    return
                await self._end_stage(state, None)  # the step used its calls: the next one goes on
                continue
            if lim.max_stalled_turns and state.turns > state.counted_turns:
                state.counted_turns = state.turns
                if state.informative > state.progress_mark:
                    state.progress_mark, state.stalled = state.informative, 0
                else:
                    state.stalled += 1
                if state.stalled >= lim.max_stalled_turns:
                    await self._wrap_up(state, "no_progress", deadline)
                    return
            if time.monotonic() > deadline:
                await self._wrap_up(state, "time_budget", deadline)
                return
            if enough_seen(state):
                # the last calls brought back what the run had: it answers with that now
                await self._wrap_up(state, SAME_RESULTS, deadline)
                return
            tools = await self._available(caller, scope) or tools
            offered = (
                agent_stages.step_tools(state.stages, tools) if state.stages is not None else tools
            )
            # a web tool whose every call would be refused is not offered any more
            offered = [t for t in offered if not state.web.closed(t["capability"])]
            if state.check_offer is not None:
                # the short turn after a check: only the tools of its shape, a small prompt
                offered = [t for t in state.check_offer if t in offered] or offered
                state.check_offer = None
            offered = tool_loading.offer(offered, state.loaded_groups)
            try:
                completion = await self._ask(state, offered, deadline, extra=budget_note(state))
            except NativeUnsupported as exc:
                if state.auto:
                    await self._to_json(state, str(exc))
                    continue
                await self._model_failed(state, exc)
                return
            except ModelFailure as exc:
                if await self._move_part(state, exc):
                    continue
                await self._model_failed(state, exc)
                return
            state.turns += 1
            state.author = completion.model or state.author
            if state.model is None and completion.model:
                # the run stays with the model its first turn got: the next turns would else go
                # to whichever node of the row has a free place, another model with another
                # style of calls and no cache of this prompt (node_chain prefers free places)
                state.model = completion.model
            await self._note_context(state, completion)
            try:
                action, call = self._parse(state, completion)
            except prompts.ActionError as exc:
                call = exc.call if isinstance(exc, (CallError, Truncated)) else None
                await self._assistant(state, completion, call, None)
                thought = isinstance(exc, Truncated) and thought_out(completion)
                # thinking that used the whole budget is no format error: counted on its own
                # (thought_out), and "shorter" would mislead, the answer was never started
                format_errors += not thought
                state.cut_replies += isinstance(exc, Truncated) and not thought
                if thought:
                    hint = THOUGHT_OUT_HINT
                elif isinstance(exc, Truncated):
                    hint = TOO_LONG_HINT
                elif state.mode == "native" and call is None:
                    hint = (
                        "You answered in text. Answer with a function call: one of the tools, "
                        'or "finish" when you know enough.'
                    )
                else:
                    hint = f"Your reply was not a valid action ({exc}). " + (
                        "Call one of the functions with valid arguments."
                        if state.mode == "native"
                        else "Reply with exactly one JSON object as described in the instructions."
                    )
                await self._observe(state, "error", hint, reason="thought_out" if thought else None)
                if state.auto and state.mode == "native" and format_errors >= 2:
                    await self._to_json(state, "the model does not make native tool calls")
                    format_errors = state.cut_replies = 0
                    continue
                if format_errors >= lim.max_format_errors:
                    await self._finish(
                        user_id,
                        task_id,
                        "failed",
                        stop_reason="bad_format",
                        error=(
                            f"the model's answer was cut off at the output limit "
                            f"{format_errors} times in a row (too long)"
                            if state.cut_replies >= format_errors
                            else f"no valid action from the model {format_errors} times in a row"
                        ),
                    )
                    return
                continue
            format_errors = state.cut_replies = 0
            await self._assistant(state, completion, call, action)
            if (
                isinstance(action, prompts.Finish)
                and state.stages is not None
                and not state.stages.final
            ):
                await self._end_stage(state, action)  # a step's result, not the answer yet
                continue
            if isinstance(action, prompts.Finish):
                if (
                    not state.tags
                    and not state.nudged
                    and not state.refused_writes
                    and not _asks_for_access(action)
                    # a read refused as not released gets the more exact note in _sent_back
                    and _unreleased_read(state, action) is None
                ):
                    # (a refused proposal has its own, more exact note in _sent_back)
                    # a diagnosis nobody looked for: send the model to look first, once. "Looked"
                    # is a result, not an attempt (live U12: the only call was refused for an
                    # input, and the answer said nothing was found)
                    state.nudged = True
                    await self._observe(
                        state,
                        "error",
                        (
                            "None of your calls brought back a result (each was refused or "
                            "failed: see the errors), so nothing you say can be tagged live and "
                            "nothing was shown to be absent. Make the call again with the fix "
                            "the error names, or another call that can show it. "
                            if state.calls
                            else "You finished without looking at anything, so nothing you say "
                            "can be tagged live. Look first: make at least one tool call that "
                            "can show whether your suspicion is true. "
                        )
                        + "Finish without looking only if no available tool could possibly "
                        'help, and then tag every claim "assumption".',
                    )
                    continue
                if await self._sent_back(state, action, tools):
                    continue
                await self._conclude(state, action, None)
                return
            await self._tool(state, action, tools)
            await self._more_calls(state, completion, tools)
            if state.repeats >= lim.max_repeats:
                await self._wrap_up(state, "repeated_calls", deadline)
                return

    async def _check(self, s: "_Run", tools: list[dict[str, Any]]) -> bool:
        """A question of a known shape (admin_checks.route): the hub makes the calls that answer
        it, each like a call of the model (stored, audited, evidence), and tells the model what
        stands out and what to say. Returns whether it did. The model then has one short turn
        with the shape's tools; if it looks further, the run goes on as the full loop."""
        plan = admin_checks.route(s.prompt, tools, s.zone)
        if plan is None:
            return False
        await self._step(
            s.user_id,
            s.task_id,
            "note",
            {"text": f"Known shape '{plan.shape}': the hub looks first ({plan.why})."},
        )
        results: list[admin_checks.Result] = []
        await self._check_calls(s, plan.calls, tools, results)
        # later rounds read what the earlier ones found (the transcode shape: the log folder, then
        # the lines that name the file, then the server's decisions); a call is never made twice
        for _ in range(admin_checks.MAX_ROUNDS - 1):
            made = {admin_checks.call_key(c) for c, _r, _t in results}
            more = tuple(
                c
                for c in admin_checks.more_calls(plan, results)
                if admin_checks.call_key(c) not in made
            )
            if not more:
                break
            await self._check_calls(s, more, tools, results)
        await self._observe(s, "note", admin_checks.hub_note(plan, results))
        wanted = set(plan.capabilities)
        s.check_offer = [t for t in tools if t["capability"] in wanted]
        return True

    async def _check_calls(
        self,
        s: "_Run",
        calls: tuple[admin_checks.Call, ...],
        tools: list[dict[str, Any]],
        results: list[admin_checks.Result],
    ) -> None:
        """The hub's own calls of a check, each like a call of the model (``results`` grows)."""
        for c in calls:
            if s.calls >= s.limits.max_tool_calls:
                break
            i = len(results)
            action = prompts.ToolAction(c.node, c.capability, dict(c.input), c.reason)
            call = None
            if s.mode == "native":
                call = {
                    "id": f"check_{i + 1}",
                    "name": prompts.function_name(c.capability),
                    "arguments": json.dumps(
                        {"node": c.node, **c.input, "reason": c.reason}, ensure_ascii=False
                    ),
                }
            await self._assistant(
                s, Completion(text=prompts.action_text(action), model=""), call, action
            )
            refs = set(s.texts)
            await self._tool(s, action, tools)
            new = [r for r in s.texts if r not in refs]
            ref = new[-1] if new else ""
            # the hub's own reading of a result takes its JSON (a log search is shown as lines)
            results.append((c, ref, (s.json_texts.get(ref) or s.texts.get(ref)) if ref else None))

    async def _fleet(self, s: "_Run", tools: list[dict[str, Any]], rows: list[Any]) -> bool:
        """A question about all the machines whose draft rests on some of them (#817): the hub
        makes the run's machine-independent reads on the left-out machines (like a known shape's
        calls) and sends the draft back once with them. ``True`` = sent back."""
        question = admin_checks.question_of(s.task_prompt or s.prompt)
        if not agent_fleet.asks_all(question):
            return False
        machines = [t for t in tools if not _virtual(t)]
        if admin_checks.named_nodes(question, sorted({str(t["node"]) for t in machines})):
            return False  # "all the systems on tools-a": a question about the machine it names
        asked, missing = coverage(machines, [(e.tag, e.source or {}) for e in rows])
        if not asked or not missing:
            return False
        s.fleet_nudged = True
        sources = [e.source for e in rows if e.tag == "live" and isinstance(e.source, dict)]
        reads = [
            (str(src["node"]), str(src.get("capability") or ""), src.get("input"))
            for src in sources
            if src.get("node")
        ]
        calls, left = agent_fleet.sweep(machines, reads, missing)
        results: list[admin_checks.Result] = []
        await self._check_calls(
            s,
            tuple(
                admin_checks.Call(n, c, i, "the question asks about all machines")
                for n, c, i in calls
            ),
            tools,
            results,
        )
        # the hub's own reads are no repeats of the model's: results that look like one another
        # on several machines (the same container list) must not end the run as "same results"
        # before the model has read them
        s.same_results.clear()
        read = [(ref or "", c.node, c.capability) for c, ref, _t in results]
        await self._observe(s, "error", agent_fleet.send_back(asked, read, left))
        return True

    async def _plan(self, s: "_Run", tools: list[dict[str, Any]]) -> None:
        """One model call that splits the check into steps; a plan that cannot be used leaves the
        run as one loop (a planning failure never ends a run)."""
        try:
            c = await self.model.complete(
                agent_stages.plan_messages(s.prompt, tools), s.model, PLAN_TOKENS
            )
        except ModelFailure:
            return
        plan = agent_stages.parse_plan(c.text or "", tools)
        if len(plan) < 2:  # one step is the plain loop: nothing to split
            await self._step(
                s.user_id, s.task_id, "note", {"text": "One step: no plan needed.", "plan": []}
            )
            return
        limit = int(getattr(self.settings, "agent_stage_calls", 6) or 6)
        s.stages = agent_stages.Stages(plan, max_calls=limit)
        s.task_prompt = s.prompt
        s.prompt = agent_stages.step_prompt(s.task_prompt, s.stages)
        s.stage_refs = len(s.tags)
        await self._step(
            s.user_id,
            s.task_id,
            "note",
            {
                "text": agent_stages.plan_note(plan),
                "plan": [st.__dict__ for st in plan],
                "plan_tokens": c.tokens,
            },
        )

    async def _end_stage(self, s: "_Run", f: prompts.Finish | None) -> None:
        """The current step is done (its finish) or out of calls: keep its result, start the next
        step with an empty transcript."""
        st = s.stages
        if st is None:
            return
        found = self._stage_found(s)
        if f is not None:
            st.results.append(agent_stages.result_text(st, f.summary, f.findings, found))
        else:
            st.results.append(agent_stages.incomplete_text(st, found))
        st.index += 1
        st.start_calls = s.calls
        s.stage_refs = len(s.tags)
        s.stage_shown = set()
        s.transcript = []  # the fresh context: the next step sees the results, not the outputs
        s.prompt = agent_stages.step_prompt(s.task_prompt, st)
        goal = "write the answer" if st.final else st.steps[st.index].goal
        await self._step(
            s.user_id, s.task_id, "note", {"text": f"Step {st.index + 1} of {st.total}: {goal}"}
        )

    @staticmethod
    def _stage_found(s: "_Run") -> list[tuple[str, str, str]]:
        """What the current step collected: mark, the call, the first characters of the output."""
        refs = set(list(s.tags)[s.stage_refs :])
        out = []
        for key, ref in s.seen.items():
            if ref not in refs:
                continue
            try:
                _node, cap, given = json.loads(key)
            except (ValueError, TypeError):
                _node, cap, given = "", key, {}
            call = f"{cap} {json.dumps(given, ensure_ascii=False)[:100]}"
            out.append((ref, call, " ".join(str(s.texts.get(ref, "")).split())[:200]))
        return out

    async def _sent_back(
        self, s: "_Run", f: prompts.Finish, tools: list[dict[str, Any]] | None = None
    ) -> bool:
        """Checks of a draft before it is delivered; ``True`` = the draft goes back to the model
        once with what is wrong (the run goes on), ``False`` = deliver it.

        1. The hub's own check, no model: a statement that tests passed needs a ``repo.test_status``
           of this task that showed ``passed`` (and the numbers it names).
        2. A second model (``PreAnswerCheck``) reads draft and tool results when the task used one
           of the tools it is switched on for. A finding that says the draft states something the
           results contradict or do not contain sends the draft back; everything else becomes a
           remark in the diagnosis. Never blocks: no reviewer or no answer in time = a remark."""
        texts = [f.summary, *[str(x.get("claim") or "") for x in f.findings]]
        claims = s.limits.check_claims
        problem = agent_tests.unbacked_claim(texts, s.test_runs) if claims else None
        if problem:
            if not s.test_nudged:
                s.test_nudged = True
                await self._observe(s, "error", problem)
                return True
            s.hints.append(
                "a statement about passing tests is not backed by a test run of this task"
            )
        problem = agent_done.unbacked_branch(texts, s.branches) if claims else None
        if problem:
            if not s.branch_nudged:
                s.branch_nudged = True
                await self._observe(s, "error", problem)
                return True
            s.hints.append("the branch named in the answer was not shown by a repo result")
        if claims:
            # a claim about one source that cites a read of another (#530, live 2026-12-06:
            # "access to the journal failed [E3]", E3 a logs.search, the journal never read)
            async with self._store(s.user_id) as store:
                rows = list(await store.evidence(s.task_id))
            reads = agent_sources.reads_of(rows)
            if tools and not s.fleet_nudged and await self._fleet(s, tools, rows):
                return True  # "all my servers" from some of them: the hub read the others (#817)
            problem = agent_sources.wrong_source(f.summary, f.findings, reads)
            if problem:
                if not s.source_nudged:
                    s.source_nudged = True
                    await self._observe(s, "error", problem)
                    return True
                s.hints.append("a claim cites a read of another source than the one it names")
            # "nothing was found" from reads of another time than the question names (U12)
            problem = agent_scope.missed_range(
                f.summary, f.findings, reads, self._named_window(s), s.clock.replace(tzinfo=None)
            )
            if problem:
                if not s.scope_nudged:
                    s.scope_nudged = True
                    await self._observe(s, "error", problem)
                    return True
                s.hints.append(
                    "a claim that something was not there rests on reads of another time range "
                    "than the question names"
                )
        problem = prompts.blanket_evidence(f)
        if problem and not s.blanket_nudged:
            s.blanket_nudged = True  # once: a second draft like it is delivered (and checked)
            await self._observe(s, "error", problem)
            return True
        unreleased = _unreleased_read(s, f)
        if unreleased is not None and not s.release_nudged:
            # live D137: a read found the folder not released and the run finished without the
            # card, so the person had to ask for it twice more
            s.release_nudged = True
            node, path = unreleased
            await self._observe(
                s,
                "error",
                f"Your read of {json.dumps(path[:200], ensure_ascii=False)} on "
                f"{json.dumps(node[:80], ensure_ascii=False)} was refused: no folder release "
                "covers it, or it does not exist (the node's words are in the error above). If "
                "the answer needs that folder and its path is right, finish with a files.release "
                "proposal: the node, the folder's full drive-letter path and the reason; the "
                "person gets a card and the next question may read it. If it is not needed, say "
                "plainly that the folder is not released and that a card can release it. Never "
                "write a card yourself.",
            )
            return True
        if (
            s.caller.application == "sheets"
            and s.prompt.startswith("[request from ")
            and not s.order_nudged
            and not s.answered  # it asked back or said it cannot (a refused result is no answer)
            and any(t.get("kind") == sheet_proposals.SHEET_EDIT for t in s.proposable)
            and not any("edit" in str(p.get("capability")) for p in _plain_proposals(f.proposals))
        ):
            s.order_nudged = True
            why = f"Nothing is prepared yet. {sheet_proposals.SHEET_CHANGE}"
            await self._observe(s, "error", why)
            return True
        if f.proposals and not s.proposal_nudged and self.proposals is not None:
            # a proposal the hub would drop is told now, once, with the reason (live D137: a
            # release with a doubled backslash was dropped in silence and the answer named a card)
            dropped = await self.proposals.precheck(
                s.caller, s.task_id, _plain_proposals(f.proposals), s.tags, allowed=s.proposable
            )
            if dropped:
                s.proposal_nudged = True
                # kept in the diagnosis: a draft that gives the proposal up leaves a trace of why
                s.hints.extend(f"a draft proposal was sent back: {why}" for why in dropped)
                await self._observe(
                    s,
                    "error",
                    "The hub would drop "
                    + ("this proposal" if len(dropped) == 1 else "these proposals")
                    + ", so no card would reach the person: "
                    + "; ".join(dropped)
                    + "\nFix it and finish again, or leave it out and say plainly in the summary "
                    "that nothing waits for a click, and why. Never write a card yourself (no "
                    "block that looks like one): only the hub shows cards.",
                )
                return True
        if s.refused_writes and not s.write_nudged:
            # live 2026-11-18: a proposal was refused for two invented fields, and the run ended
            # with "Task 3.1.1 updated" - nothing was prepared, the person found nothing to apply
            s.write_nudged = True
            (capability, why), *_ = s.refused_writes.items()
            await self._observe(
                s,
                "error",
                f"Your call {capability} was refused, so nothing is prepared: {why}\n"
                "Make the call again with the fix the message names. Finish only after it went "
                "through, or say plainly that the change was not prepared and why.",
            )
            return True
        if s.can_write and not s.wrote and not s.change_nudged:
            said = agent_done.claims_change([*texts, f.next])
            offered = {str(p.get("capability")) for p in s.proposable}
            stray = [str(p.get("capability")) for p in f.proposals if isinstance(p, dict)]
            stray = [c for c in stray if c not in offered]
            if said or stray:
                # live 2026-11-18: "a changeset has been prepared" with the change written into the
                # finish as a proposal of project.node.update - no proposal was ever made
                s.change_nudged = True
                what = f'"{said}"' if said else f"a change of {stray[0]} in your finish"
                await self._observe(
                    s,
                    "error",
                    f"Your draft says a change is prepared ({what}), but no call of this run "
                    "prepared one: nothing waits for the person's click. A change is prepared only "
                    "by calling the tool for it (project.changeset.propose for a project). Call it "
                    "now, then finish; or say plainly that you did not prepare a change.",
                )
                return True
        problem = agent_done.unfinished(texts) if claims else None
        if problem:
            if not s.announce_nudged:
                s.announce_nudged = True
                await self._observe(s, "error", problem)
                return True
            s.hints.append("the answer announces a step that was not taken")
        if s.research_depth == "thorough" and s.pages_nudged < message_tools.PAGES_SEND_BACKS:
            # a thorough report rests on pages, not on snippets (live 2026-11-13: one page read,
            # finished after 99 s): sent back like a chapter, at most twice
            async with self._store(s.user_id) as store:
                rows = list(await store.evidence(s.task_id))
            pages, hosts = message_tools._pages_read(rows)
            if pages < message_tools.MIN_PAGES or hosts < message_tools.MIN_HOSTS:
                s.pages_nudged += 1
                await self._observe(
                    s,
                    "error",
                    f"Not finished yet: you read {pages} page(s) from {hosts} site(s). "
                    + message_tools.SENT_BACK["few_pages"]
                    + " Then write the chapters with research.report.section and finish.",
                )
                return True
        check = self.precheck
        if check is None or not s.limits.second_reader or s.prechecked or not check.wanted(s.used):
            return False
        s.prechecked = True
        async with self._store(s.user_id) as store:
            rows = list(await store.evidence(s.task_id))
        evidence = [
            (e.ref, str(e.source.get("capability") or ""), e.excerpt or "")
            for e in rows
            if e.tag == "live"
        ]
        try:
            found = await check.check(
                s.prompt, f.summary, f.findings, evidence, s.author or s.model
            )
        except Exception:  # a second look must never cost the answer
            log.exception("pre-answer check failed")
            found = None
        if found is None:
            s.hints.append("not cross-checked by a second model before this answer")
            return False
        major = [x for x in found if x["severity"] == "major"]
        for x in found:
            if x["severity"] != "major":
                s.hints.append(f"second model: {x['claim']} - {x['reason']}")
        if major:
            lines = "; ".join(f'"{x["claim"]}" ({x["reason"]})' for x in major)
            await self._observe(
                s,
                "error",
                "A second model read your draft against the tool results and found: "
                f"{lines}. Correct the draft: say only what the results show, or look again.",
            )
            return True
        return False

    async def _repos(self, user_id: uuid.UUID) -> list[tuple[str, str]]:
        """The repositories this person registered, ``(name, mode)``: the hint names them, so the
        model does not have to find out (or guess) which `repo` value the tools take."""
        try:
            async with self.sessionmaker() as db:
                rows = await db.execute(
                    select(DevRepo.name, DevRepo.mode)
                    .where(DevRepo.user_id == user_id)
                    .order_by(DevRepo.name)
                )
                return [(str(n), str(m)) for n, m in rows.all()]
        except Exception:  # a hint must never cost the run
            log.exception("agent: could not list the registered repositories")
            return []

    async def _machine_facts(self) -> str:
        """The block of machine facts a Research run reads first (machine_facts.py, #551)."""
        try:
            async with self.sessionmaker() as db:
                return machine_facts.hint(await machine_facts.read(db))
        except Exception:  # a hint must never cost the run
            log.exception("agent: could not read the machine facts for a research run")
            return ""

    async def _name_notes(
        self, user_id: uuid.UUID, application: str | None, prompt: str
    ) -> dict[str, list[str]]:
        """The person's own active notes that mention a name the question puts in quotes
        ("Orbit"): what they told Topcoat about it, such as which device that is. Read through
        the memory store, so the program's scope (D74) applies; at most two notes per name."""
        names = prompts.quoted_names(prompt.split("\n\n(", 1)[0])
        if not names:
            return {}
        try:
            async with self.sessionmaker() as db:
                store = MemoryStore(db, user_id, scope=await scope_for(db, user_id, application))
                found: dict[str, list[str]] = {}
                for name in names:
                    notes = await store.items(q=name, status="active", limit=2)
                    if notes:
                        found[name] = [n.text for n in notes]
                return found
        except Exception:  # a hint must never cost the run
            log.exception("agent: could not read the notes about the names of the question")
            return {}

    async def chat_actions(self, caller: Caller) -> list[dict[str, Any]]:
        """What a check of a chat may propose for this caller (:meth:`_proposable`): the only
        changes the chat's assistant may offer (#223)."""
        return await self._proposable(caller, "chat")

    async def _proposable(
        self, caller: Caller, origin: str, scope: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """The state-changing actions this task's user could confirm (E3-01b), only when the hub
        has proposals switched on. A task from the tasks page may propose all of them (the card
        is on that page). A check of a chat may propose the file changes of the workshop (D99):
        the report card under the answer shows each with its diff and the one click (TaskProposals);
        a restart or any other action stays with the tasks page. Either way only within the task's
        ``scope`` (its application's ceiling and the chosen servers and groups), like its reads: a
        Verwaltung run proposed a workshop edit it could never have read for (live r6)."""
        port = getattr(self.tools, "proposable", None)
        if (
            self.proposals is None
            or not self.proposals.enabled
            or port is None
            or origin not in ("tasks", "chat")
            or (scope or {}).get("read_only")  # a look before an order: its card would be lost
        ):
            return []
        try:
            found = list(await port(caller))
        except Exception:
            log.exception("agent: could not list the actions that may be proposed")
            return []
        found = tool_groups.apply_scope(found, scope)
        if origin == "chat":
            # the file changes of the workshop, the node actions (D134 S2: the report card
            # under the answer stops a download on the admin's click) and a folder release (D137:
            # the next question of the conversation may read the folder once it is clicked)
            return [
                t
                for t in found
                if t.get("capability") in agent_workshop.CHANGES
                or sort_tools.handles(str(t.get("capability") or ""))  # D162: sort, tracks
                or t.get("kind")
                in (
                    node_actions.NODE_ACTION,
                    folder_releases.FOLDER_RELEASE,
                    # a one-field change of a chord sheet (2.56; live 2026-12-20 it never reached
                    # the chat's check, so the model said it could only read)
                    sheet_proposals.SHEET_EDIT,
                    sheet_scope.SHEET_SCOPE,  # D150
                    place_proposals.OPEN_PLACE,  # D139 item 4: it opens a place, nothing runs
                )
            ]
        return found

    async def _more_calls(self, s: "_Run", c: Completion, tools: list[dict[str, Any]]) -> None:
        """The other calls of an answer that asked for several (native mode): each is stored and
        run like a call of its own, in the model's order, so the transcript stays valid for any
        chat template — only the model turns in between are saved. Calls beyond
        ``max_parallel_calls`` or the call budget, and anything that is not a valid tool call,
        are left out."""
        extra = (c.tool_calls or [])[1 : s.limits.max_parallel_calls]
        for raw in extra:
            if s.calls >= s.limits.max_tool_calls:
                return
            fn = raw.get("function") if isinstance(raw.get("function"), dict) else {}
            args = fn.get("arguments")
            call = {
                "id": str(raw.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                "name": str(fn.get("name") or ""),
                "arguments": args if isinstance(args, str) else json.dumps(args or {}),
            }
            try:
                action = prompts.parse_native(raw, s.tool_index)
            except prompts.ActionError:
                continue
            if not isinstance(action, prompts.ToolAction):
                continue
            await self._assistant(s, replace(c, tokens=0, text=""), call, action)
            await self._tool(s, action, tools)

    async def _move_part(self, s: "_Run", exc: ModelFailure) -> bool:
        """A run whose node became busy (yield, game, pause) or went away, or whose answer broke
        off there (``cut``: the node unloaded the model under memory pressure while its owner used
        the machine, live 2026-12-09), moves to another node of its row instead of failing (#354,
        live A/B 2026-12-06; first only for the parts of a research team). Its prompt cache is
        lost, its transcript goes with it. Only a run whose model the row chose: a model the
        person (or the program) named, ``model@node`` above all (#520), fails as before.
        ``True``: the next turn asks the row again, without the nodes the run left."""
        if (
            not s.row_model
            or (exc.code != "model_unavailable" and exc.reason != CUT)
            or not exc.node
            or exc.node in s.left_nodes
            or len(s.left_nodes) >= MAX_PART_MOVES
        ):
            return False
        s.left_nodes.add(exc.node)
        leave = getattr(self.model, "leave", None)
        if leave is not None:
            leave(s.task_id)  # its claim and lease would else keep it on the node it left
        # the row decides again, without the nodes the run left: a node that yielded is
        # "available" again seconds later and would else get the run back (and yield again)
        row_model = getattr(self.model, "row_model", None)
        s.model = await row_model(frozenset(s.left_nodes)) if row_model is not None else None
        await self._step(
            s.user_id,
            s.task_id,
            "note",
            {
                "text": f"{exc.node} cannot take work now (busy, gone, or its answer broke off): "
                "this run moves to another node of its row.",
                "moved_from": exc.node,
            },
        )
        return True

    async def _model_failed(
        self, s: "_Run", exc: ModelFailure, stop_reason: str | None = None
    ) -> None:
        """No model answered. The task says why — "not enough free RAM on node-amd" is an answer
        the operator can act on, "no model could answer" is not."""
        reason = exc.reason if exc.reason in MODEL_REASONS else ""
        await self._step(
            s.user_id, s.task_id, "note", {"text": f"The model could not be reached: {exc}"}
        )
        await self._finish(
            s.user_id,
            s.task_id,
            "failed",
            stop_reason=reason or stop_reason or "model_unavailable",
            error=str(exc),
        )

    async def _available(
        self, caller: Caller, scope: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        """What the task may use now: the capabilities the user may run, narrowed to the task's
        scope (the nodes and tool groups chosen in the conversation; it only ever removes)."""
        return tool_groups.apply_scope(await self.tools.available(caller), scope)

    async def _wait_for_tools(
        self, caller: Caller, lim: Limits, scope: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """After a hub restart the tool nodes take a moment to reconnect: wait for them."""
        waited = 0.0
        while True:
            tools = await self._available(caller, scope)
            if tools or waited >= lim.tools_wait_seconds:
                return tools
            await self._sleep(2.0)
            waited += 2.0

    # --- the model -------------------------------------------------------------------------

    async def _tool_mode(self, model: str | None) -> str:
        fn = getattr(self.model, "tool_mode", None)
        mode = await fn(model) if fn else "json"
        return mode if mode in prompts.TOOL_MODES else "auto"

    async def _to_json(self, s: "_Run", why: str) -> None:
        """This model cannot (or does not) make native tool calls: the prompt-based protocol for
        the rest of the run, and — where the port remembers — for the next ones."""
        s.mode, s.auto = "json", False
        remember = getattr(self.model, "prefer_json", None)
        if remember:
            await remember(s.model)
        await self._step(
            s.user_id,
            s.task_id,
            "note",
            {"text": f"Switching to the prompt-based JSON protocol for this model ({why})."},
        )

    def _messages(self, s: "_Run", tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        native = s.mode == "native"
        system = (
            prompts.system_prompt_native(tools, s.proposable, s.caller.application)
            if native
            else prompts.system_prompt(tools, s.proposable, s.caller.application)
        )
        if s.research_depth is not None:
            system = research_profile.personalise(system, s.research_depth)
        system += s.catalogue
        head = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": prompts.task_message(
                    s.prompt,
                    s.clock,
                    "\n\n".join(
                        h
                        for h in (
                            prompts.service_hint(s.prompt, tools),
                            prompts.tools_hint(s.prompt, tools),
                            prompts.workshop_hint(s.prompt, tools, s.repos),
                            prompts.wifi_hint(s.prompt, tools),
                            prompts.settings_change_hint(s.prompt, tools),
                            prompts.names_hint(s.name_notes),
                            s.machine_facts,
                        )
                        if h
                    ),
                ),
            },
        ]
        rendered = head + prompts.render_messages(s.transcript, native)
        fitted = prompts.fit_messages(rendered, s.limits.context_chars)
        # which results the model can no longer see: a repeat of one of them is shown again once
        s.dropped = {
            m.group(1)
            for msg in fitted
            if DROPPED_MARK in str(msg.get("content") or "")
            and (m := _REF_HEAD.match(str(msg.get("content") or "")))
        }
        return prompts.merge_roles(fitted)

    async def _ask(
        self, s: "_Run", tools: list[dict[str, Any]], deadline: float, extra: str | None = None
    ) -> Completion:
        messages = self._messages(s, tools)
        if extra:
            messages = prompts.merge_roles([*messages, {"role": "user", "content": extra}])
        defs: list[dict[str, Any]] | None = None
        if s.mode == "native":
            defs, s.tool_index = prompts.native_tools(tools, s.proposable)
            if defs and not s.measured:
                s.measured = True
                size = len(json.dumps(defs, ensure_ascii=False))
                s.tools_chars = size
                log.info(
                    "agent task %s: %d tool definitions, %d characters (about %d tokens)",
                    s.task_id,
                    len(defs),
                    size,
                    size // CHARS_PER_TOKEN,
                )
        s.sent_chars = len(json.dumps(messages, ensure_ascii=False)) + s.tools_chars
        if not s.prompt_parts:  # the base load before any result: what a run costs at its start
            system = sum(
                len(str(m.get("content") or "")) for m in messages if m["role"] == "system"
            )
            s.prompt_parts = {
                "system_chars": system,
                "tools_chars": s.tools_chars,
                "task_chars": s.sent_chars - system - s.tools_chars,
                "tools": len(defs) if defs else len(tools),
                "mode": s.mode,
            }
        max_tokens = s.limits.native_output_tokens if defs else s.limits.max_output_tokens
        completion = await self._complete(s, messages, defs, max_tokens)
        if not thought_out(completion):
            return completion
        s.thought_out += 1
        more = max_tokens + REASONING_ALLOWANCE_TOKENS
        if completion.context_length and completion.prompt_tokens:
            # inside the slot: the prompt as the model counted it, the answer, the margin
            room = completion.context_length - completion.prompt_tokens - CONTEXT_MARGIN_TOKENS
            more = min(more, room)
        if more <= max_tokens:
            return completion
        await self._step(
            s.user_id,
            s.task_id,
            "note",
            {
                "text": f"The model's thinking used the whole answer budget ({max_tokens} tokens) "
                f"and no answer came: asked once more with {more}.",
                "reason": "thought_out",
            },
        )
        return await self._complete(s, messages, defs, more)

    async def _complete(
        self,
        s: "_Run",
        messages: list[dict[str, Any]],
        defs: list[dict[str, Any]] | None,
        max_tokens: int,
    ) -> Completion:
        last = "no answer"
        for attempt in range(3):
            timeout = s.limits.model_timeout_seconds or None
            try:
                if defs:
                    call = self.model.complete(messages, s.model, max_tokens, tools=defs)
                else:
                    call = self.model.complete(messages, s.model, max_tokens)
                completion = await asyncio.wait_for(call, timeout)
            except TimeoutError:
                raise ModelFailure("the model did not answer in time") from None
            except NativeUnsupported:
                raise
            except ModelFailure as exc:
                last = str(exc)
                if attempt < 2 and exc.retry:
                    await self._sleep(s.limits.model_retry_seconds)
                    continue
                raise
            return completion
        raise ModelFailure(last)

    def _parse(
        self, s: "_Run", c: Completion
    ) -> tuple[prompts.ToolAction | prompts.Finish, dict[str, Any] | None]:
        """The action in a model's answer and, for a native call, the call as it will be stored
        (id, name, arguments). A native call comes first; a text answer that holds the JSON
        action is accepted in either mode. An answer cut off at the output limit is rescued
        when it is a finish whose summary is complete (a diagnosis without findings), else it
        is :class:`Truncated`."""
        try:
            return self._parse_whole(s, c)
        except prompts.ActionError as exc:
            if c.finish_reason != "length":
                raise
            call = exc.call if isinstance(exc, CallError) else None
            name = args = None
            if c.tool_calls:
                fn = c.tool_calls[0].get("function")
                fn = fn if isinstance(fn, dict) else {}
                name = str(fn.get("name") or "")
                raw = fn.get("arguments")
                args = raw if isinstance(raw, str) else json.dumps(raw or {})
            rescued = prompts.rescue_finish(args if args is not None else c.text, name)
            if rescued is not None:
                return rescued, call
            raise Truncated("the answer was cut off at the output limit", call) from exc

    def _parse_whole(
        self, s: "_Run", c: Completion
    ) -> tuple[prompts.ToolAction | prompts.Finish, dict[str, Any] | None]:
        if c.tool_calls:
            raw = c.tool_calls[0]
            fn = raw.get("function") if isinstance(raw.get("function"), dict) else {}
            args = fn.get("arguments")
            call = {
                "id": str(raw.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                "name": str(fn.get("name") or ""),
                "arguments": args if isinstance(args, str) else json.dumps(args or {}),
            }
            try:
                return prompts.parse_native(raw, s.tool_index), call
            except prompts.ActionError as exc:
                raise CallError(str(exc), call) from exc
        return prompts.parse_action(c.text), None

    async def _assistant(
        self,
        s: "_Run",
        c: Completion,
        call: dict[str, Any] | None = None,
        action: prompts.ToolAction | prompts.Finish | None = None,
    ) -> None:
        # the stored text of a native call is the JSON action the prompt-based protocol uses, so a
        # run can change tool mode and the GUI reads both alike
        content = prompts.action_text(action) if call and action else (c.text or "")
        if call and not action:
            content = f"{call['name']}({str(call['arguments'])[:CUT_CALL_SHOWN]})"
        if call:
            call = replayable_call(call)
        item: dict[str, Any] = {"role": "assistant", "content": content}
        data: dict[str, Any] = {"content": content, "tokens": c.tokens, "model": c.model}
        if call:
            item["call"] = call
            data["native"] = call
        s.transcript.append(item)
        s.pending_call = call["id"] if call else None
        await self._step(s.user_id, s.task_id, "assistant", data)

    async def _observe(
        self,
        s: "_Run",
        kind: str,
        text: str,
        evidence: str | None = None,
        tool: dict[str, Any] | None = None,
        reason: str | None = None,
    ) -> None:
        item: dict[str, Any] = {"role": "user", "content": text}
        data: dict[str, Any] = {"kind": kind, "text": text, "evidence": evidence, "tool": tool}
        if reason:  # a hub guard of its own kind, counted apart from the rest (live_cases.py)
            data["reason"] = reason
        if s.pending_call:  # the answer to a native call
            item["call_id"] = data["tool_call_id"] = s.pending_call
            s.pending_call = None
        s.transcript.append(item)
        await self._step(s.user_id, s.task_id, "observation", data)

    def _named_window(self, s: "_Run") -> question_time.Window | None:
        """The date or moment the person's question names, once per run (``None`` for none)."""
        if s.window is False:
            question = admin_checks.question_of(s.task_prompt or s.prompt)
            today = s.clock.astimezone(s.zone).date() if s.zone else s.clock.date()
            s.window = question_time.named_window(question, today, s.zone)
        return s.window if isinstance(s.window, question_time.Window) else None

    # --- a tool call -----------------------------------------------------------------------

    async def _load_group(
        self, s: "_Run", a: prompts.ToolAction, tools: list[dict[str, Any]]
    ) -> None:
        """A ``tools.load`` call: the hub answers it itself (tool_loading.py); no machine, no
        evidence, and it costs no call of the budget."""
        loaded = s.loaded_groups if s.loaded_groups is not None else set()
        added, text = tool_loading.load(
            (a.input or {}).get("group") if isinstance(a.input, dict) else None, tools, loaded
        )
        label = f"{tool_loading.LOAD_CAPABILITY} {json.dumps(a.input, ensure_ascii=False)[:80]}"
        await self._observe(
            s,
            "tool" if added else "error",
            prompts.observation(None, label, text),
            tool={"node": tool_loading.HUB_NODE, "capability": a.capability, "input": a.input,
                  "ok": added},
        )  # fmt: skip

    async def _same_tool_refused(
        self, s: "_Run", a: prompts.ToolAction, info: dict[str, Any]
    ) -> bool:
        """Refuse a machine tool's call on a node it was called on ``max_same_tool`` times
        (issue 2.75); True when it was refused and the step is told so."""
        tool_key = json.dumps([a.node, a.capability])
        if (
            a.node in (*tool_groups.HUB_VIEWS, tool_loading.HUB_NODE)
            or a.capability.startswith(SAME_TOOL_EXEMPT)
            or len(s.tool_calls_of.get(tool_key, [])) < s.limits.max_same_tool
        ):
            return False
        s.repeats += 1
        refs = ", ".join(f"[{r}]" for r in s.tool_calls_of[tool_key])
        s.same_results.append(f"another {a.capability} after {refs}")
        await self._observe(
            s,
            "error",
            f"You called {a.capability} on {a.node} {len(s.tool_calls_of[tool_key])} times "
            f"already: see {refs}. Another call of it will not show much more. Work with what "
            "you have, use another tool for what is still open (a measurement rather than a "
            "listing), or finish and name what stays open.",
            tool={**info, "ok": False, "code": "same_tool"},
        )
        return True

    async def _tool(self, s: "_Run", a: prompts.ToolAction, tools: list[dict[str, Any]]) -> None:
        if a.capability == tool_loading.LOAD_CAPABILITY:
            await self._load_group(s, a, tools)
            return
        tool_loading.note_call(a.capability, s.loaded_groups)
        notes: list[str] = []
        a.input, said_search = prompts.search_input(a.capability, a.input)
        if said_search:
            notes.append(said_search)
        label_in = json.dumps(a.input, ensure_ascii=False, separators=(",", ":"))[:120]
        if not a.node.strip():
            # no node named: the one node of the run that offers this capability is meant (the
            # project tools live on one node only; a model leaves it out)
            picked, said = pick_node(a.capability, tools)
            if picked is None and said:
                # several nodes offer it: the one where the inventory saw what the call names
                by_inventory = await self._pick_by_inventory(s, a, tools)
                if by_inventory is not None:
                    picked, a.capability, said = by_inventory
            if picked is None:
                said = said or unnamed_refusal(
                    a.capability, tools, await self.tools.available(s.caller)
                )
                if said:  # several nodes, or none of the run: name them, not every capability
                    await self._observe(
                        s,
                        "error",
                        prompts.observation(None, f"{a.capability} {label_in}", said),
                        tool={
                            "node": "",
                            "capability": a.capability,
                            "input": a.input,
                            "ok": False,
                            "code": "unknown_tool",
                        },
                    )
                    return
            else:
                a.node = picked
                notes.append(said)
        node, note = prompts.resolve_node(a.node, tools)
        if node is not None:
            if note:
                notes.append(note)
            cap, note = prompts.resolve_capability(
                a.capability, [t["capability"] for t in tools if t["node"] == node]
            )
            if cap is not None:
                if note:
                    notes.append(note)
                a.node, a.capability = node, cap
        moved = tool_inputs.logs_reroute(a.node, a.capability, a.input, tools)
        if moved is not None:
            a.capability, a.input, note = moved
            notes.append(note)
            label_in = json.dumps(a.input, ensure_ascii=False, separators=(",", ":"))[:120]
        label = f"{a.capability} on {a.node} {label_in}"
        info = {"node": a.node, "capability": a.capability, "input": a.input}
        match = next(
            (t for t in tools if t["node"] == a.node and t["capability"] == a.capability), None
        )
        if match is None:
            listing = "; ".join(
                f"{n}: {', '.join(sorted(t['capability'] for t in tools if t['node'] == n))}"
                for n in sorted({t["node"] for t in tools})
            )
            reason = refusal_reason(
                a.node, a.capability, tools, await self.tools.available(s.caller)
            )
            await self._observe(
                s,
                "error",
                prompts.observation(None, label, f"{reason} You can use — {listing}"),
                tool={**info, "ok": False, "code": "unknown_tool"},
            )
            return
        changed: list[str] = []  # what the hub changed in the call's input (said with a repeat)
        # the call as the model wrote it: sent again word for word, it is a real repeat, also
        # when the hub changed it (review of #748)
        raw_key = call_key(a.node, a.capability, a.input) if isinstance(a.input, dict) else None
        sent_before = raw_key is not None and raw_key in s.raw_calls
        if raw_key is not None:
            s.raw_calls.add(raw_key)
        if isinstance(a.input, dict):
            a.input, dropped = drop_stray_keys(
                a.node, a.capability, a.input, match.get("input_schema")
            )
            if dropped:
                changed.append(
                    f"left out the input {', '.join(repr(k) for k in dropped)}: it names the "
                    "tool, it is no input of it"
                )
                notes += changed
                info = {**info, "input": a.input}
            a.input, fitted = tool_inputs.fit_numbers(
                a.capability, a.input, match.get("input_schema")
            )
            a.input, events = tool_inputs.events_fix(a.capability, a.input)
            fitted += events
            a.input, wild = tool_inputs.wildcard_fix(
                a.capability, a.input, match.get("input_schema")
            )
            fitted += wild
            a.input, untils = tool_inputs.until_fix(
                a.capability, a.input, match.get("input_schema")
            )
            fitted += untils
            a.input, blanks = tool_inputs.blank_text(
                a.capability, a.input, match.get("input_schema")
            )
            fitted += blanks
            a.input, timed = tool_inputs.time_window(
                a.capability, a.input, match.get("input_schema"), self._named_window(s)
            )
            fitted += timed
            if fitted:
                notes += fitted
                info = {**info, "input": a.input}
            changed += fitted
        raw_input = json.dumps(a.input, ensure_ascii=False) if isinstance(a.input, dict) else ""
        if _ID_START.search(raw_input):
            seen = "\n".join(str(m.get("content") or "") for m in s.transcript)
            seen += "\n" + "\n".join(s.texts.values()) + "\n" + s.task_prompt
            a.input, id_notes = expand_short_ids(a.input, seen)
            if id_notes:
                notes += id_notes
                info = {**info, "input": a.input}
        if (wider := _more_hits(s.research_depth, a.capability, a.input)) is not None:
            a.input, info = wider, {**info, "input": wider}
        resolved = s.hits.resolve(a.capability, a.input)
        if resolved is not None:  # the read means a hit of the run's own search (agent_hits.py)
            a.input, hit_note = resolved
            notes.append(hit_note)
            info = {**info, "input": a.input}
        if isinstance(a.input, dict):
            # the last input fixer, after the hit and short-id mapping: a read named by its hit
            # ({"hit": 2}) gets its path only there (review of #810)
            a.input, filled, unsent = tool_inputs.missing_required(
                a.capability,
                a.input,
                match.get("input_schema"),
                _earlier_inputs(s, a.node),
                [str(t["capability"]) for t in tools if t["node"] == a.node],
                fill=not (writes(a.capability) or a.capability in WORKSHOP_CHANGES),
            )
            if filled:
                notes += filled
                changed += filled
                info = {**info, "input": a.input}
            if unsent is not None:
                # a required input stays missing: the node would refuse it (invalid_input) and
                # its words name no place to read (live U1 u-d08d: three calls, then no_progress)
                key = call_key(a.node, a.capability, a.input)
                if key in s.failed_keys:
                    s.repeats += 1
                    s.same_results.append("a repeat of a failed call")
                s.failed_keys[key] = f"invalid_input: {unsent[:200]}"
                await self._observe(
                    s,
                    "error",
                    prompts.observation(None, label, f"invalid_input: {unsent}"),
                    tool={**info, "ok": False, "code": "invalid_input"},
                )
                return
        polling = a.capability == agent_tests.STATUS
        if polling and isinstance(a.input, dict):
            # asking for a running test again and again is how one waits: the node holds the call
            # for up to 15 s, and the hub asks again (see _wait_for_rest)
            a.input = {
                **a.input,
                "wait_seconds": agent_tests.wait_seconds(a.input.get("wait_seconds")),
            }
        key = call_key(a.node, a.capability, a.input)
        if key in s.failed_keys and not polling:
            # the same call failed a moment ago; running it again gives the same error (live
            # 2026-11-08: twelve reads of one wrong path, each one a real call, until no_progress)
            s.repeats += 1
            s.same_results.append("a repeat of a failed call")  # the run had that error
            await self._observe(
                s,
                "error",
                f"This exact call failed a moment ago ({s.failed_keys[key]}). The same call "
                "gives the same answer: change the input or finish. "
                + _repeat_hint(a.capability, match.get("input_schema")),
                tool={**info, "ok": False, "code": "repeat"},
            )
            return
        if key in s.seen and not polling:
            ref = s.seen[key]
            kept = s.outputs.get(key)
            earlier = s.stages is not None and ref in list(s.tags)[: s.stage_refs]
            if earlier and kept and ref not in s.stage_shown:
                # a step starts with an empty transcript: what an earlier step saw is shown again,
                # not refused (live R4 2026-11-11: steps were refused their own earlier results)
                s.stage_shown.add(ref)
                await self._observe(
                    s,
                    "tool",
                    prompts.observation(ref, label, kept.first, note="from an earlier step"),
                    evidence=ref,
                    tool={**info, "ok": True, "code": "shown_again"},
                )
                return
            if (
                kept
                and a.capability in PAGED_LOGS
                and kept.left() > 0
                and (kept.parts >= LOG_PAGES_PER_CALL or s.log_pages >= LOG_PAGES_PER_RUN)
            ):
                # no next page: a search finds what paging would look for (#530)
                if key in s.log_capped:
                    s.repeats += 1  # asked again after being told: a real repeat
                    s.same_results.append(f"a repeat of [{ref}]")
                s.log_capped.add(key)
                await self._observe(
                    s,
                    "error",
                    log_page_cap(a.node, a.capability, a.input, ref, kept, s.log_pages, tools),
                    tool={**info, "ok": False, "code": "page_cap"},
                )
                return
            more = kept.next_part(s.limits.observation_chars) if kept else None
            if more is not None:
                # the result was cut for the prompt: asking again shows its next part instead of
                # a refusal (live: project.get asked three times for the rest it never got)
                text, note = more
                if a.capability in PAGED_LOGS:
                    s.log_pages += 1
                # reading on is progress (live 2026-11-17: three parts of a client list and one
                # repeat ended the run as no_progress before the phone in part four was seen);
                # a part read before the result left the prompt is shown again, not news
                if kept is not None and kept.last_new:
                    s.informative += 1
                    s.same_results.clear()
                else:
                    s.same_results.append(f"a part of [{ref}] again")
                await self._observe(
                    s,
                    "tool",
                    prompts.observation(ref, label, text, note=note),
                    evidence=ref,
                    tool={**info, "ok": True, "code": "continued"},
                )
                return
            if kept and ref in s.dropped and ref not in s.reshown:
                # the result was dropped from the prompt to save room: show it once more
                s.reshown.add(ref)
                s.same_results.append(f"[{ref}] shown again")  # the run had it: no news
                # its next parts can be asked for again: they left the prompt with it (live U1
                # r15: the second part of a media.probe was read, dropped, and then refused as a
                # repeat, so the subtitle tracks of the second file were out of reach)
                again = kept.rewind()
                note = "shown again"
                if again:
                    note += "; the same call again shows the next part"
                await self._observe(
                    s,
                    "tool",
                    prompts.observation(ref, label, kept.first, note=note),
                    evidence=ref,
                    tool={**info, "ok": True, "code": "shown_again"},
                )
                return
            if changed and kept and not sent_before and key not in s.changed_shown:
                # the hub changed the input (a field a preset sets itself, an empty value) and
                # what is left asks the same as an earlier call: the model did not ask the same,
                # so it gets that result again with the reason, once (live U12 2026-12-07: a
                # dropped `provider` made two "repeat" refusals the model could not understand,
                # then no_progress)
                s.changed_shown.add(key)
                s.same_results.append(f"[{ref}] shown again")  # the run had it: no news
                await self._observe(
                    s,
                    "tool",
                    prompts.observation(
                        ref,
                        label,
                        kept.first,
                        note=f"{'; '.join(changed)}: so this call asks the same as [{ref}], "
                        "and this is its result again. Answer from it, or change what you ask "
                        "for (another preset, other text, another time)",
                    ),
                    evidence=ref,
                    tool={**info, "ok": True, "code": "shown_again"},
                )
                return
            s.repeats += 1
            s.same_results.append(f"a repeat of [{s.seen[key]}]")
            why = (
                f"The hub changed your call ({'; '.join(changed)}), so it asks the same as "
                f"[{s.seen[key]}]. "
                if changed
                else ""
            )
            await self._observe(
                s,
                "error",
                f"{why}You already made this call: see [{s.seen[key]}]. A call that asks the same "
                f"counts as this one. {_repeat_hint(a.capability, match.get('input_schema'))}"
                + _asked_before(s.seen, a.node, a.capability),
                tool={**info, "ok": False, "code": "repeat"},
            )
            return
        if await self._same_tool_refused(s, a, info):
            return
        file_key = (
            file_read_key(a.node, a.capability, a.input) if isinstance(a.input, dict) else None
        )
        reads_on = (
            file_key is not None
            and isinstance(a.input, dict)
            and s.file_next.get(file_key) is not None
            and a.input.get("start_line") == s.file_next[file_key]
        )  # the next part the hub itself named: a long file read in order is no search
        if (
            file_key
            and not reads_on
            and len(s.file_reads.get(file_key, [])) >= s.limits.max_file_reads
            and not reads_unread_lines(
                a.input, s.file_shown.get(file_key, []), s.file_total.get(file_key)
            )
        ):
            s.repeats += 1
            refs = ", ".join(f"[{r}]" for r in s.file_reads[file_key])
            s.same_results.append(f"another read of {refs}")
            total = s.file_total.get(file_key)
            unread = unread_parts(s.file_shown.get(file_key, []), total) if total else []
            if unread:  # the lines asked for were shown; others were not
                read_hint = (
                    "Lines "
                    + ", ".join(f"{a_}-{b_}" if a_ != b_ else str(a_) for a_, b_ in unread[:5])
                    + (" and more" if len(unread) > 5 else "")
                    + f' are not read yet: read on with "start_line": {unread[0][0]}, or work '
                    "with what you have and finish."
                )
            else:
                read_hint = (
                    "Reading another range of it will not show more than that. Work with what "
                    "you have, say what is missing in your finding, or finish."
                )
            await self._observe(
                s,
                "error",
                f"You already read this file {len(s.file_reads[file_key])} times: see {refs}. "
                + read_hint,
                tool={**info, "ok": False, "code": "repeat"},
            )
            return
        rule = s.workshop.refusal(
            a.capability, a.input, {t["capability"] for t in tools if t["node"] == a.node}
        )
        if rule:  # the workshop's copy is shared and nothing in it is committed: the hub guards it
            await self._observe(
                s,
                "error",
                prompts.observation(None, label, f"workshop_rule: {rule}"),
                tool={**info, "ok": False, "code": "workshop_rule"},
            )
            return
        # a workshop run with a network, or a change that stays in the shared scratch copy (#477)
        networked = (
            screen_reads.leaves_network(a.capability)
            or screen_reads.may_leave_network(a.capability)
            or screen_reads.marks_worktree(a.capability)
        )
        if networked and not s.web.screen_read:
            # another task of this run (the coordinator, a sibling check) may have read the screen
            async with self.sessionmaker() as db:
                s.web.screen_read = await screen_reads.read_in_run(db, s.user_id, s.task_id)
        why_not = s.web.refusal(a.capability, a.input)
        if why_not:  # the internet is asked a little; a refused call costs nothing
            # and is no failure: the hub's own limit, not a page that could not be read (live
            # 2026-11-12: the answer opened with "could not read Wikipedia (status 202)")
            await self._observe(
                s,
                "error",
                prompts.observation(None, label, f"web_limit: {why_not}"),
                tool={**info, "ok": False, "code": "web_limit"},
            )
            return
        s.web.note_call(a.capability, a.input)
        if not polling:  # asking after a running test costs no call of the budget
            s.calls += 1
        s.used.add(a.capability)
        try:
            # finding 03: a page only from this run's hits or the person's message
            vouched = (
                a.capability == web_access.FETCH
                and isinstance(a.input, dict)
                and s.web.origins.is_person(str(a.input.get("url") or ""))
            )
            not_given = s.web.url_refusal(a.capability, a.input)
            # a workshop run with a network is refused by the tool service after a screen read,
            # and a change of the scratch copy marks it (#477)
            offline = {"offline": True} if s.web.screen_read and networked else {}
            result = await self.tools.invoke(
                s.caller,
                uuid.UUID(match["node_id"]),
                a.capability,
                _with_reason(match["node_id"], a),
                s.task_id,
                **({"person_url": True} if vouched else {}),
                **({"url_refusal": not_given} if not_given else {}),
                **offline,
            )
            if result.get("ok"):
                result = await self._wait_for_rest(s, match["node_id"], a, result, offline)
        except ToolError as exc:
            if exc.code in ("private_data", URL_NOT_GIVEN):
                # the refused input is not kept: it held private data, or may (a made-up URL)
                label, info = f"{a.capability} on {a.node}", {**info, "input": {}}
            s.web.note_failure(a.capability)
            s.web.note_refused(a.input, exc.message)
            self._failure(
                s,
                a,
                exc.code,
                "refused: it would send private data"
                if exc.code == "private_data"
                else exc.message,
            )
            notes += self._describe(s, a.capability, tools)
            notes += await self._hint(s, a, exc.code, exc.message, tools)
            await self._observe(
                s,
                "error",
                prompts.observation(
                    None, label, f"{exc.code}: {exc.message}", note=" · ".join(notes)
                )
                + (s.hits.listing(a.capability) if exc.code in MISSED_CODES else ""),
                tool={**info, "ok": False, "code": exc.code},
            )
            await self._step_check(s, a.capability, False, exc.code, exc.message, a.input)
            await self._count_call(s)
            return
        await self._count_call(s)
        if not result.get("ok"):
            err = dict(result.get("error") or {})
            if isinstance(err.get("message"), str):  # a Windows error as one line, not CLIXML
                err["message"] = prompts.plain_error(err["message"])
            if err.get("code") == "private_data":  # refused by the node: the input is not kept
                label, info = f"{a.capability} on {a.node}", {**info, "input": {}}
            if str(err.get("code", "error")) not in TRANSIENT_CODES and not polling:
                s.failed_keys[key] = (
                    f"{err.get('code', 'error')}: {str(err.get('message', ''))[:200]}"
                )
            end = _PAST_THE_END.search(str(err.get("message", "")))
            if end:
                # a range after the end of a file is the end, not a failure (live 2026-11-10: "has
                # only 67 lines" stood under "Not retrieved" and the run ended in no_progress)
                await self._observe(
                    s,
                    "error",
                    prompts.observation(
                        None,
                        label,
                        f"end of file: {end.group(1)} has {end.group(2)} lines, nothing comes "
                        "after them. You have read all of it.",
                    ),
                    tool={**info, "ok": False, "code": "end_of_file"},
                )
                return
            s.web.note_failure(a.capability)
            s.web.note_refused(a.input, str(err.get("message", "")))
            notes += self._describe(s, a.capability, tools)
            notes += await self._hint(
                s, a, str(err.get("code", "error")), str(err.get("message", "")), tools
            )
            self._failure(
                s,
                a,
                str(err.get("code", "error")),
                "refused: it would send private data"
                if err.get("code") == "private_data"
                else str(err.get("message", "")),
            )
            await self._observe(
                s,
                "error",
                prompts.observation(
                    None,
                    label,
                    f"{err.get('code', 'error')}: {err.get('message', '')}",
                    note=" · ".join(notes),
                )
                + (s.hits.listing(a.capability) if err.get("code") in MISSED_CODES else ""),
                tool={
                    **info,
                    "ok": False,
                    "code": err.get("code", "error"),
                    "call_id": result.get("call_id"),
                },
            )
            await self._step_check(
                s,
                a.capability,
                False,
                str(err.get("code", "error")),
                str(err.get("message", "")),
                a.input,
            )
            return
        s.refused_writes.pop(a.capability, None)  # it went through after all
        if answers_request(a.capability, a.input):
            s.answered = True
        if screen_reads.reads_screen(a.capability) and not s.screen_mark_stored:
            # the mark is stored on the task at the read itself, not only found in the audit
            # later (the audit is pruned after a year; maintainer, #462 review)
            async with self.sessionmaker() as db:
                await screen_reads.mark_task(db, s.user_id, s.task_id)
                await db.commit()
            s.screen_mark_stored = True
        if not s.web.screen_read and screen_reads.reads_stored(a.capability):
            # a stored result with screen text (a marked project's node, a marked report in the
            # knowledge base) is in this run now: nothing of it goes to the internet (#461)
            async with self.sessionmaker() as db:
                if await screen_reads.result_marked(
                    db, s.user_id, a.capability, a.input, result.get("output")
                ):
                    await screen_reads.mark_task(db, s.user_id, s.task_id)
                    await db.commit()
                    s.web.screen_read = True
        s.caller = _after_reading(s.caller, a.capability, result.get("output"))
        if writes(a.capability):
            s.wrote = True
        full = prompts.output_text(prompts.readable_sizes(result.get("output")), a.capability)
        window = (
            prompts.read_window(
                result.get("output"),
                max(s.limits.observation_chars, prompts.FILE_OBSERVATION_CHARS),
            )
            if a.capability in FILE_WINDOW_CAPABILITIES
            else None
        )
        if window is not None:
            # a file as lines with the exact next call; reading on from there is no repeat
            full, nxt = window[0], window[1]
            shown, was_cut = full, False
            if file_key:
                s.file_next[file_key] = nxt
                lines = window_lines(result.get("output"), nxt)
                if lines:
                    s.file_shown.setdefault(file_key, []).append(lines[0])
                    s.file_total[file_key] = lines[1]
        else:
            shown, was_cut = prompts.cut(
                full, s.limits.observation_chars, newest=a.capability in LOG_CAPABILITIES
            )
        if was_cut and a.capability == "shell.read":
            shown += range_hint(full, shown)
        excerpt, _ = prompts.cut(
            full, EVIDENCE_EXCERPT_CHARS, newest=a.capability in LOG_CAPABILITIES
        )
        async with self._store(s.user_id) as store:
            task = await store.get(s.task_id)
            if task is None:
                return
            # notes of the operator are documents ([doc]), pages of the internet are [web];
            # everything a machine showed is [live]
            tag = (
                "doc"
                if a.capability in (SEARCH_CAPABILITY, READ_CAPABILITY, GUIDE_CAPABILITY)
                else "web"
                if web_access.is_web(a.capability)
                else "live"
            )
            url = web_access.source_url(a.capability, result.get("output"))
            ev = await store.add_evidence(
                task,
                tag,
                {
                    **info,
                    **({"url": url} if url else {}),
                    "key": key,
                    "at": result.get("at") or utcnow().isoformat(),
                    "call_id": result.get("call_id"),
                    "node_id": match["node_id"],
                },
                excerpt,
                int(result.get("bytes") or len(full)),
            )
        s.tags[ev.ref] = tag
        s.texts[ev.ref] = full[:KEPT_OUTPUT_CHARS]  # what a finding's quote is checked against
        # logs.search is shown as lines (agent_prompts.search_text), and a files.search of the
        # hub's own checks can be longer than what a run keeps: the hub's parsers read the JSON
        if a.capability in ("logs.search", "files.search"):
            s.json_texts[ev.ref] = json.dumps(
                result.get("output"), ensure_ascii=False, separators=(",", ":")
            )
        # a result that brings nothing new (empty, or the same as an earlier one) is counted; after
        # a few in a row the model is told so (live 2026-11-09: the answer was in E2, the run went
        # on with eleven more variants of the same search until it was stopped for repeats)
        empty = says_nothing(result.get("output"))
        # two calls that both find nothing are no repeat of each other: they asked different
        # things (live U12: two event reads with other filters, both empty, were called "the
        # same result as [E1]")
        digest = result_digest(a.capability, result.get("output"), full)
        same_as = None if empty else s.digests.get(digest)
        if not empty:
            s.digests.setdefault(digest, ev.ref)
        if same_as:
            notes.append(f"the same result as [{same_as}]")
        nothing_new = bool(same_as) or empty
        s.nothing_new = s.nothing_new + 1 if nothing_new else 0
        if same_as and not empty:  # content the run already had: one more toward the wrap-up
            s.same_results.append(f"[{ev.ref}] = [{same_as}]")
        elif not nothing_new:  # something new: the count starts again
            s.same_results.clear()
        # an empty result is not news either, and it does not end the count (a search of another
        # log that finds nothing is a look of its own, not a repeat)
        # only a result with something new is progress for the progress guard (live 2026-11-20:
        # a Development check searched 49 steps for function names that do not exist; each empty
        # search counted as progress, so the guard never ended it)
        if a.capability not in NO_CONTENT_CAPABILITIES and not nothing_new:
            s.informative += 1
        s.test_runs.note(a.capability, result.get("output"))
        s.branches.note(a.capability, result.get("output"))
        s.workshop.note(a.capability, a.input, result.get("output"))
        if a.capability in WORKSHOP_CHANGES:
            # the workshop changed: a repeated repo.list, repo.status or repo.read now shows
            # something else, so it is not "the same call" any more
            prefix = json.dumps([a.node, "repo."])[:-2]
            s.seen = {k: v for k, v in s.seen.items() if not k.startswith(prefix)}
            reads = json.dumps([a.node, "repo.read"])[:-1]
            s.file_reads = {k: v for k, v in s.file_reads.items() if not k.startswith(reads)}
            s.file_shown = {k: v for k, v in s.file_shown.items() if not k.startswith(reads)}
            s.file_total = {k: v for k, v in s.file_total.items() if not k.startswith(reads)}
        # a step that goes on is no answer yet: the same call, with its job_id or without, is how
        # the model waits for the rest, never a repeat
        if agent_tests.next_ask(a.capability, a.input, result.get("output")) is None:
            s.seen[key] = ev.ref
        s.outputs[key] = KeptOutput.kept(full, shown, a.capability in LOG_CAPABILITIES)
        if file_key:
            s.file_reads.setdefault(file_key, []).append(ev.ref)
        s.tool_calls_of.setdefault(json.dumps([a.node, a.capability]), []).append(ev.ref)
        s.web.note_result(a.capability, result.get("output"), ev.ref, a.input)
        s.hits.note(a.capability, result.get("output"), ev.ref)
        notes += self._describe(s, a.capability, tools)
        await self._observe(
            s,
            "tool",
            prompts.observation(
                ev.ref,
                label,
                shown,
                note=f"{ev.bytes} bytes"
                + (
                    ""
                    if not was_cut
                    else ", cut for the prompt"
                    if a.capability == "shell.read"
                    else f", {CUT_NOTE}"
                )
                + "".join(f" · {n}" for n in notes),
            )
            + (
                NOTHING_NEW_HINT if s.nothing_new and s.nothing_new % NOTHING_NEW_AFTER == 0 else ""
            ),
            evidence=ev.ref,
            tool={**info, "ok": True, "call_id": result.get("call_id")},
        )
        await self._step_check(s, a.capability, True, "", full, a.input)

    async def _pick_by_inventory(
        self, s: "_Run", a: prompts.ToolAction, tools: list[dict[str, Any]]
    ) -> tuple[str, str, str] | None:
        """The node of a call without one, from the inventory (tool_hints.node_by_inventory)."""
        locate = getattr(self.tools, "locate", None)
        offering = _offering(a.capability, tools)
        if locate is None or not isinstance(a.input, dict) or len({c for _, c in offering}) != 1:
            return None  # a bare name that means several capabilities stays refused
        # the capability as the run names it (a model writes docker_logs)
        name = tool_hints.looked_for(offering[0][1], a.input)
        if not name:
            return None
        try:
            seen = list(await locate(s.caller, name))
        except Exception:
            log.exception("agent: the inventory could not be asked for a node")
            return None
        return tool_hints.node_by_inventory(a.capability, offering, seen)

    async def _hint(
        self,
        s: "_Run",
        a: prompts.ToolAction,
        code: str,
        message: str,
        tools: list[dict[str, Any]],
    ) -> list[str]:
        """A failed call's fix across nodes, from the hub's inventory (tool_hints.py, H2)."""
        name = tool_hints.looked_for(a.capability, a.input) if isinstance(a.input, dict) else None
        locate = getattr(self.tools, "locate", None)
        seen: list[dict[str, Any]] = []
        if name and locate is not None:
            try:
                seen = list(await locate(s.caller, name))
            except Exception:
                log.exception("agent: the inventory could not be asked for a hint")
        try:
            line = tool_hints.hint(a.capability, a.node, a.input or {}, code, message, seen, tools)
        except Exception:
            log.exception("agent: no hint for a failed call")
            return []
        return [line] if line else []

    def _describe(self, s: "_Run", capability: str, tools: list[dict[str, Any]]) -> list[str]:
        """The whole description of a capability, once per run, with its first result or refusal:
        the catalogue the model reads each step holds only the first sentence (H4)."""
        if capability in s.described:
            return []
        s.described.add(capability)
        rest = prompts.full_description(capability, tools)
        return [f"what {capability} does: {rest}"] if rest else []

    async def _step_check(
        self,
        s: "_Run",
        tool: str,
        ok: bool,
        code: str,
        output: str,
        tool_input: dict[str, Any],
    ) -> None:
        """Gründlich only: the notes on one tool step go into the run's steps while it goes on
        (step_check.py). A failed call gets its rule note; a result gets the small model's look."""
        model = s.limits.step_check_model
        if not model:
            return
        notes = step_check.rule_notes(tool, ok, code, output)
        if ok:

            async def complete(messages: list[dict[str, Any]], name: str, max_tokens: int) -> str:
                done = await asyncio.wait_for(
                    self.model.complete(messages, name, max_tokens), STEP_CHECK_SECONDS
                )
                return done.text

            note = await step_check.model_note(complete, model, s.prompt, tool, tool_input, output)
            if note:
                notes.append(note)
        for text in notes:
            await self._step(s.user_id, s.task_id, "step_check", {"tool": tool, "note": text})

    async def _wait_for_rest(
        self,
        s: "_Run",
        node_id: str,
        a: prompts.ToolAction,
        result: dict[str, Any],
        offline: dict[str, Any],
    ) -> dict[str, Any]:
        """A test run or a long step (a node build, a first fetch) that is still going: ask the
        node again (it holds each call for up to 15 s) until it is over, ``test_wait_seconds`` have
        passed or the task's time is nearly used up. The model gets one answer, not one turn per
        15 seconds."""
        until = min(time.monotonic() + s.limits.test_wait_seconds, s.deadline - 10)
        while time.monotonic() < until:
            ask = agent_tests.next_ask(a.capability, a.input, result.get("output"))
            if ask is None:
                break
            try:
                again = await self.tools.invoke(
                    s.caller, uuid.UUID(node_id), a.capability, ask, s.task_id, **offline
                )
            except ToolError:
                break
            if not again.get("ok"):
                break
            result = again
        return result

    @staticmethod
    def _failure(s: "_Run", a: prompts.ToolAction, code: str, message: str) -> None:
        """Remember a call that gave no result (at most 8, each call once)."""
        if writes(a.capability):  # a change the run wanted to prepare and did not
            s.refused_writes[a.capability] = " ".join(message.split())[:600]
            # a change made again with the refusal's fix is progress, not a stall (live
            # 2026-11-18: two corrected proposals in a row and the guard ended the run)
            s.informative += 1
        target = (
            str(a.input.get("url") or a.input.get("query") or a.input.get("path") or "")
            if isinstance(a.input, dict)
            else ""
        )
        entry = {
            "capability": a.capability,
            "node": a.node,
            "target": target[:200],
            "code": code[:40],
            "message": " ".join(message.split())[:200],
        }
        key = (entry["capability"], entry["node"], entry["target"])
        if len(s.failed) < 8 and all(
            (f["capability"], f["node"], f["target"]) != key for f in s.failed
        ):
            s.failed.append(entry)

    async def _count_call(self, s: "_Run") -> None:
        async with self._store(s.user_id) as store:
            task = await store.get(s.task_id)
            if task is not None:
                task.tool_calls += 1
                await store.db.commit()

    # --- the end ---------------------------------------------------------------------------

    async def _opened_pages(self, s: "_Run") -> dict[str, str]:
        """The web pages this run read, also before it was continued: address -> evidence."""
        async with self._store(s.user_id) as store:
            seen = [(e.ref, e.source) for e in await store.evidence(s.task_id)]
        return web_access.opened_pages(seen)

    async def _conclude(self, s: "_Run", f: prompts.Finish, stop_reason: str | None) -> None:
        if s.stages is not None and s.task_prompt:
            s.prompt = s.task_prompt  # the checks below read the task, not the last step's text
        # a quote may come from past what a run keeps of a long search (a hub note's example line
        # is read from the whole JSON): the quote check reads that JSON too
        quotable = {
            ref: f"{text}\n{s.json_texts[ref]}"
            if len(s.json_texts.get(ref, "")) > len(text)
            else text
            for ref, text in s.texts.items()
        }
        diagnosis = prompts.check_findings(f, s.tags, quotable, await self._opened_pages(s))
        task_text = s.task_prompt or s.prompt
        if (
            causes.applies(s.caller.application)
            and not any(c.startswith(("repo.", "github.", "project.")) for c in s.used)
            and len(s.texts) >= len(s.tags)  # a continued run may not have its first results
        ):
            causes.check_diagnosis(
                diagnosis,
                list(quotable.values()),
                admin_checks.question_of(task_text),
                language_of_task(task_text),
            )
        if "table" in diagnosis and not prompts.asks_for_table(s.prompt):
            # a table nobody asked for (live 2026-11-10: a one-column table with an empty row)
            diagnosis.pop("table")
        await self._scope(s, diagnosis)
        _not_confirmed_yet(s, diagnosis)
        diagnosis["notes"].extend(
            f"what a source can show: {n}" for n in prompts.source_notes(s.texts)
        )
        if not s.tags:
            diagnosis["notes"].append(
                "no tool result was collected: everything in this diagnosis is an assumption"
            )
        if stop_reason:
            diagnosis["notes"].append(f"the run stopped early: {stop_reason}")
        diagnosis["notes"].extend(s.hints)
        if s.prompt_parts:
            diagnosis["prompt_parts"] = s.prompt_parts
        if s.failed:
            diagnosis["failed_calls"] = s.failed
        others = await self._propose_sets(s, f.proposals or [], diagnosis)
        if others and self.proposals is not None:
            diagnosis["notes"].extend(
                await self.proposals.create_from_finish(
                    s.caller, s.task_id, others, s.tags, allowed=s.proposable
                )
            )
        await self._step(s.user_id, s.task_id, "note", {"text": "diagnosis written"})
        await self._finish(
            s.user_id,
            s.task_id,
            "done",
            summary=diagnosis["summary"],
            diagnosis=diagnosis,
            stop_reason=stop_reason,
        )

    async def _propose_sets(
        self, s: "_Run", proposals: list[dict[str, Any]], diagnosis: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """A change set the model put into its finish instead of calling the tool is proposed now,
        with the same checks as the call (it only prepares; the person applies it). Live
        2026-11-14: a finished set with three task texts stood in the finish and was dropped
        as "not an action you may confirm", because the finish takes only actions of real nodes.
        The same for a batch or a plan of the project. Returns the other proposals, for the usual
        path."""
        if (s.scope or {}).get("read_only"):  # a look before an order prepares nothing
            return proposals
        others: list[dict[str, Any]] = []
        for item in proposals:
            cap = str(item.get("capability") or "").replace("_", ".")
            data = item.get("input")
            if cap in PREPARING_TOOLS and cap in s.used:
                continue  # prepared by a call of this run already: the finish only repeats it
            if cap not in PROJECT_PROPOSALS or not isinstance(data, dict):
                others.append(item)
                continue
            # the fields of a proposal (why, who notices) are not fields of the set
            data = {k: v for k, v in data.items() if k not in PROPOSAL_FIELDS}
            try:
                result = await self.tools.invoke(s.caller, PROJECT_NODE_ID, cap, data, s.task_id)
            except ToolError as exc:
                diagnosis["notes"].append(f"the {cap} of the finish was refused: {exc.message}")
                continue
            except Exception:  # a finish must be written whatever its proposal holds
                log.exception("agent task %s: the change set of the finish failed", s.task_id)
                diagnosis["notes"].append(f"the {cap} of the finish could not be prepared")
                continue
            if result.get("ok") is False:
                message = str((result.get("error") or {}).get("message") or "refused")
                diagnosis["notes"].append(f"the {cap} of the finish was refused: {message}")
            elif cap == CHANGESET_PROPOSE:
                diagnosis["notes"].append("the change set of the finish was prepared")
            else:
                diagnosis["notes"].append(f"the {cap} of the finish was prepared")
        return others

    async def _scope(self, s: "_Run", diagnosis: dict[str, Any]) -> None:
        """What the findings hold for (E3-07 D4): the machines that were asked and the ones the task
        could have asked and did not. A claim that something is absent names the first group."""
        try:
            tools = [t for t in await self._available(s.caller, s.scope) if not _virtual(t)]
            async with self._store(s.user_id) as store:
                evidence = list(await store.evidence(s.task_id))
        except Exception:
            log.exception("agent: could not work out which machines were asked")
            return
        asked, not_asked = coverage(tools, [(e.tag, e.source or {}) for e in evidence])
        language = language_of_task(s.prompt)
        prompts.scope_findings(diagnosis, asked, not_asked, language)

    @staticmethod
    def _fit_to_context(s: "_Run", c: Completion) -> None:
        """The prompt budget never exceeds what the loaded model can hold: the setting
        (``context_chars``) is a wish, the slot of the model (say 16384 tokens on an 8 GB card) is a
        fact. Prompt + tool definitions + the room for the answer must fit into it, or the gateway
        answers "context full" in the middle of a run and the run is lost."""
        if c.prompt_tokens and s.sent_chars:
            # the tokenizer decides, not a rule of thumb: JSON and German text cost ~2.2 characters
            # per token, prose in English ~4
            s.chars_per_token = min(max(s.sent_chars / c.prompt_tokens, 1.5), 4.0)
        if not c.context_length:
            return
        per = s.chars_per_token
        # the answer may take at most an eighth of the slot; a section of 400 words is ~700 tokens
        cap = max(c.context_length // 8, 1024)
        if s.limits.native_output_tokens > cap or s.limits.max_output_tokens > cap:
            s.limits = replace(
                s.limits,
                native_output_tokens=min(s.limits.native_output_tokens, cap),
                max_output_tokens=min(s.limits.max_output_tokens, cap),
            )
        answer = s.limits.native_output_tokens if s.mode == "native" else s.limits.max_output_tokens
        room = c.context_length - answer - int(s.tools_chars / per) - CONTEXT_MARGIN_TOKENS
        chars = max(int(room * per), MIN_PROMPT_CHARS)
        if chars < s.limits.context_chars:
            log.info(
                "agent task %s: prompt budget %d -> %d characters (context %d tokens)",
                s.task_id,
                s.limits.context_chars,
                chars,
                c.context_length,
            )
            s.limits = replace(s.limits, context_chars=chars)

    async def _note_context(self, s: "_Run", c: Completion) -> None:
        """Once per run: the model is loaded with less context than an agent with tools needs.
        The hub asks a node for ``agent_min_context`` when it loads for an agent, but a model
        that is already running keeps what it was loaded with."""
        self._fit_to_context(s, c)
        floor = s.limits.min_context
        if s.context_noted or not floor or c.context_length is None or c.context_length >= floor:
            return
        s.context_noted = True
        text = (
            f"Note: {c.model} is loaded{f' on {c.node}' if c.node else ''} with a context of "
            f"{c.context_length} tokens; an agent with tools needs at least {floor} (tool "
            "results and the diagnosis must fit). Raise runner.model_context_lengths (or "
            "default_context_length) in that node's config and load the model again."
        )
        s.hints.append(text.removeprefix("Note: "))
        await self._step(s.user_id, s.task_id, "note", {"text": text})

    async def _wrap_up(self, s: "_Run", reason: str, deadline: float) -> None:
        """A limit was hit: one more question — write the diagnosis with what you have."""
        ask = (
            f"LIMIT reached ({reason}). You can look at nothing more in this run. Reply now "
            'with a "finish" action: summary, findings (tag what you did not see as '
            '"assumption") and advice.'
        )
        if reason == ANSWERED:
            ask = (
                "Your answer was delivered to the request; it cannot be sent again or changed. "
                'Reply now with a "finish" action: the summary you sent, your findings and advice.'
            )
        if reason == SAME_RESULTS:
            refs = ", ".join(s.same_results)
            ask = (
                f"(hub) Your last {len(s.same_results)} calls brought back what you already "
                f"had ({refs}). Another variant of the same look will not show more. Reply now "
                'with a "finish" action from the results you have: summary, findings (tag what '
                'you did not see as "assumption") and advice, and name plainly what is still '
                "unknown and which different look would show it."
            )
            await self._step(
                s.user_id,
                s.task_id,
                "note",
                {
                    "text": f"The hub asked for the answer: {len(s.same_results)} calls in a row "
                    f"brought back what the run had ({refs})."
                },
            )
        if reason == "repeated_calls":
            ask += (
                " You asked the same thing again, so do not ask it a third time: say what the "
                "results you already have show, even if they are incomplete, and name plainly "
                "what is missing. Do not answer only that you could not do it."
            )
        try:
            # only "finish" is offered: a model offered its tools calls one more of them (live
            # 2026-11-18: gpt-oss searched again at the stop, and the run ended without findings)
            completion = await self._ask(s, [], max(deadline, time.monotonic()), extra=ask)
        except ModelFailure as exc:
            # "same_results" is no stop code of the card (stop_reasons.py): the run had stalled
            stop = "no_progress" if reason == SAME_RESULTS else reason
            await self._model_failed(s, exc, stop_reason=stop)
            return
        await self._observe(s, "note", ask)
        try:
            action, call = self._parse(s, completion)
        except prompts.ActionError as exc:
            action = None
            await self._assistant(
                s, completion, exc.call if isinstance(exc, (CallError, Truncated)) else None, None
            )
        else:
            await self._assistant(s, completion, call, action)
        # an answer step that used its calls and a delivered answer are no early stop
        # nor is an answer the hub asked for after repeats: the run had what it found
        quiet = reason in (STAGE_ANSWER, ANSWERED, SAME_RESULTS)
        if isinstance(action, prompts.Finish):
            await self._conclude(s, action, None if quiet else reason)
            return
        written = (completion.text or "").strip() if action is None else ""
        if s.research_depth is not None and len(written) >= WRITE_UP_MIN_CHARS:
            # Research: the model answered the stop with a text of its own instead of the action
            # that was asked for. That is the work of the run, and it is kept: as a section of
            # the report (research_profile.py), never as a diagnosis the hub vouches for.
            await self._step(
                s.user_id,
                s.task_id,
                "note",
                {
                    "text": "The model wrote up what it had read after the stop.",
                    REPORT_SECTION: {"title": WRITE_UP_KEY, "text": written[:WRITE_UP_MAX_CHARS]},
                },
            )
        # no answer after the hub asked for one: that is a stall, and the card says so
        early = "no_progress" if reason == SAME_RESULTS else reason
        fallback = prompts.Finish(
            "The answer was delivered to the request; the run wrote no closing summary of it."
            if reason == ANSWERED
            else f"The run stopped ({early}) before a diagnosis was written. The evidence "
            "collected so far is listed with the task; Continue starts a new run with fresh "
            "limits.",
            [],
            "",
        )
        await self._conclude(s, fallback, None if reason in (STAGE_ANSWER, ANSWERED) else early)


PLAN_TOKENS = 700  # the plan is a short JSON object
TITLE_TOKENS = 1500  # a report title: a reasoning model thinks first (400 were used up live)
STAGE_ANSWER = "stage_answer"  # the answer step of a check in steps used its calls (no stop)
ANSWERED = "answered"  # the run's request got its answer (no stop)
# a server check's last calls brought back what it had: it was asked for its answer (no stop)
SAME_RESULTS = "same_results"


def enough_seen(s: "_Run") -> bool:
    """A server check whose last ``max_same_results`` calls (in a row; empty results neither count
    nor break it) brought back what it had (a result the same as an earlier one, a result or part
    shown again, a refused repeat): its looks are used up, its answer is due. Live: after the
    hub's own search the model searched variants of it, each marked "the same result", until the
    time budget ended the run; the answer was right, the time was lost."""
    limit = s.limits.max_same_results
    return bool(limit) and (
        s.caller.application not in CHECKLESS_APPLICATIONS
        and s.research_depth is None
        and s.stages is None  # a check in steps has its own budget per step
        and len(s.same_results) >= limit
    )


# the kinds of ``<app>.message.send`` that answer the request a run was started for; a
# request, a changelog or a proposal is sent on the way and the run goes on
ANSWER_KINDS = ("result", "failure", "clarification")


def answers_request(capability: str, tool_input: Any) -> bool:
    """A call that went through and answered the run's request (``<app>.message.send``)."""
    return (
        capability.endswith(".message.send")
        and isinstance(tool_input, dict)
        and tool_input.get("kind") in ANSWER_KINDS
    )


BUDGET_NOTE_AT = 3  # from this many calls or turns left the model is told how much is left


def writes(capability: str) -> bool:
    """A capability that prepares or makes a change of the person's data (a proposal, a write)."""
    return capability.endswith(".propose") or capability in project_write_tools.WRITE_NAMES


def budget_note(s: "_Run") -> str | None:
    """Tell the model what is left of its budget once little is: a limit is the safety net, not
    how a run should end. A model that knows it has two calls left answers with what it has
    instead of being cut off in the middle of a look. Said only near the end and only for a
    budget that can be planned (a run without counts, like Research, never gets it); the note is
    part of that one request and is not stored."""
    lim = s.limits
    calls = lim.max_tool_calls - s.calls
    turns = lim.max_turns - s.turns
    if lim.max_tool_calls < 5 or min(calls, turns) > BUDGET_NOTE_AT:
        return None
    return (
        f"Budget: {max(calls, 0)} tool call(s) and {max(turns, 0)} turn(s) are left in this run. "
        "Do not spend them on what you already know. If you can answer now, reply with a "
        '"finish" action and tag what you did not see as "assumption"; if one more look is '
        "essential, make it count."
    )


def _asks_for_access(f: prompts.Finish) -> bool:
    """A finish whose proposal is the way to the result: a folder release (D137). Nothing can be
    read before the person's click, so the no-result guard must not send it back to look again
    (live D137: the guard turned a correct release into a second, broken finish)."""
    # the spelling the proposal check accepts (``files_release``, ``_same_action``) counts too
    return any(
        str(p.get("capability") or "").replace("_", ".") == folder_releases.CAPABILITY
        for p in f.proposals
        if isinstance(p, dict)
    )


# the node's refusal of a read outside every released folder (cap_files.go: errFilesNotAvailable,
# and the one for a node with no lasting folder); a refused release root is another text
_NOT_RELEASED = re.compile(
    r"not inside a folder released for reading|no folder is released for reading", re.I
)


def _unreleased_read(s: "_Run", f: prompts.Finish) -> tuple[str, str] | None:
    """``(node, path)`` of a files.* read this run made that the node refused because no release
    covers it, when the run may propose a release on that node and its finish proposes none."""
    if _asks_for_access(f):
        return None
    releasable = {
        str(t.get("node")).lower()
        for t in s.proposable
        if t.get("kind") == folder_releases.FOLDER_RELEASE
    }
    for e in s.failed:
        if (
            e.get("capability") in folder_releases.READS
            and str(e.get("node")).lower() in releasable
            and e.get("target")
            and _NOT_RELEASED.search(str(e.get("message") or ""))
        ):
            return str(e["node"]), str(e["target"])
    return None


def _plain_proposals(proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The proposals of a finish that go the ordinary way (not a project's change set, batch or
    plan, which ``_propose_sets`` prepares with its own checks)."""
    return [
        p
        for p in proposals
        if isinstance(p, dict)
        and str(p.get("capability") or "").replace("_", ".") not in PROJECT_PROPOSALS
    ]


@dataclass
class _Run:
    """What one run carries between its steps."""

    task_id: uuid.UUID
    user_id: uuid.UUID
    caller: Caller
    prompt: str
    model: str | None
    transcript: list[dict[str, Any]]
    tags: dict[str, str]
    seen: dict[str, str]
    limits: Limits
    # The time the task message shows. Taken once per run: a clock read at every step changes the
    # second message of the prompt each minute and the model server then computes the whole
    # transcript behind it again (llama-server only reuses a byte-identical start of the prompt).
    clock: datetime = field(default_factory=lambda: utcnow())
    turns: int = 0
    calls: int = 0
    repeats: int = 0
    thought_out: int = 0  # turns whose thinking used the whole answer budget (no answer came)
    file_reads: dict[str, list[str]] = field(default_factory=dict)  # file key -> refs of its reads
    # [node, capability] -> refs of its calls (Limits.max_same_tool)
    tool_calls_of: dict[str, list[str]] = field(default_factory=dict)
    changed_shown: set[str] = field(default_factory=set)  # repeats made by a hub input change
    raw_calls: set[str] = field(default_factory=set)  # call keys of inputs as the model wrote
    file_next: dict[str, int | None] = field(default_factory=dict)  # file key -> next start line
    file_shown: dict[str, list[tuple[int, int]]] = field(default_factory=dict)  # lines shown
    file_total: dict[str, int] = field(default_factory=dict)  # file key -> its number of lines
    failed_keys: dict[str, str] = field(default_factory=dict)  # call key -> "code: message"
    outputs: dict[str, "KeptOutput"] = field(default_factory=dict)  # call key -> its output
    dropped: set[str] = field(default_factory=set)  # refs whose output left the prompt
    reshown: set[str] = field(default_factory=set)  # refs shown again after they left it
    digests: dict[str, str] = field(default_factory=dict)  # output hash -> first ref
    texts: dict[str, str] = field(default_factory=dict)  # ref -> its output (for quotes)
    # ref -> the output as JSON where it is shown otherwise (a log search), for the hub's checks
    json_texts: dict[str, str] = field(default_factory=dict)
    nothing_new: int = 0  # results in a row that were empty or the same as an earlier one
    # calls since the last new result that brought back what the run had (a result the same as
    # an earlier one, a result or part shown again, a refused repeat), each as a short text for
    # the ask; enough_seen() asks for the answer once there are enough
    same_results: list[str] = field(default_factory=list)
    nudged: bool = False
    # capability -> why its change was refused; a change that went through later is removed
    refused_writes: dict[str, str] = field(default_factory=dict)
    write_nudged: bool = False
    can_write: bool = False  # a tool that prepares or makes a change is offered
    catalogue: str = ""  # Projekte: the applications a task can run in, and what they can use
    # the tool groups offered so far (tool_loading.py); None = every tool, the run has few
    loaded_groups: set[str] | None = None
    wrote: bool = False  # such a call went through in this run
    # the request of the run is answered (``<app>.message.send``); nothing more can be sent
    answered: bool = False
    change_nudged: bool = False
    cut_replies: int = 0  # answers in a row that hit the output limit
    context_noted: bool = False
    measured: bool = False  # the size of the tool definitions was logged once
    tools_chars: int = 0  # the size of the tool definitions sent with every request
    sent_chars: int = 0  # characters of the last request (messages and tool definitions)
    prompt_parts: dict[str, Any] = field(default_factory=dict)  # the first request, in parts
    hits: agent_hits.Hits = field(default_factory=lambda: agent_hits.Hits())
    stages: agent_stages.Stages | None = None  # the plan of a check in steps (Phase 1)
    task_prompt: str = ""  # the task as asked, while ``prompt`` is the current step's text
    window: Any = (
        False  # the time the question names (question_time.Window), None, False = not read
    )
    zone: tzinfo | None = None  # the person's time zone (their own, else the hub's)
    stage_refs: int = 0  # how many evidence marks there were when the current step began
    stage_shown: set[str] = field(default_factory=set)  # earlier steps' results shown again
    chars_per_token: float = CHARS_PER_TOKEN  # measured from the model's own count, see _fit
    hints: list[str] = field(default_factory=list)  # remarks that end up in the diagnosis' notes
    # what this task saw of test runs, the tools it used, and whether the draft was already sent
    # back once for a claim the runs do not back / for the second model's finding
    test_runs: agent_tests.TestRuns = field(default_factory=agent_tests.TestRuns)
    used: set[str] = field(default_factory=set)
    test_nudged: bool = False
    branches: agent_done.Branches = field(default_factory=agent_done.Branches)
    workshop: agent_workshop.Workshop = field(default_factory=agent_workshop.Workshop)
    repos: list[tuple[str, str]] = field(default_factory=list)  # (name, mode) the user registered
    # the person's notes about names the question quotes ("Orbit" -> which device that is)
    name_notes: dict[str, list[str]] = field(default_factory=dict)
    # Research: what the nodes report about the person's machines, read first (#551)
    machine_facts: str = ""
    branch_nudged: bool = False
    log_pages: int = 0  # next parts of logs shown in this run (LOG_PAGES_PER_RUN)
    log_capped: set[str] = field(default_factory=set)  # log calls told to search instead
    source_nudged: bool = False  # a draft citing a read of another source was sent back once
    scope_nudged: bool = False  # a "nothing found" from another time range was sent back once
    fleet_nudged: bool = False  # an "all my machines" draft from some of them was sent back once
    announce_nudged: bool = False
    blanket_nudged: bool = False  # a draft citing everything it read was sent back once
    order_nudged: bool = False  # an order to Sheets without its change was sent back once
    proposal_nudged: bool = False  # a draft whose proposal the hub would drop was sent back once
    release_nudged: bool = False  # a finish after a read refused as not released was sent back once
    prechecked: bool = False
    pages_nudged: int = 0  # a thorough research sent back for too few pages read
    author: str | None = None  # the model that wrote the answers of this run
    row_model: bool = False  # no model was named for the run: the row's resolver chose it
    left_nodes: set[str] = field(default_factory=set)  # nodes a part moved away from (#354)
    deadline: float = 0.0
    # how this run talks to the model: native tool calls or the JSON protocol; ``auto`` = fall back
    # to JSON when the model cannot do native calls
    mode: str = "json"
    auto: bool = False
    tool_index: dict[str, str] = field(default_factory=dict)
    pending_call: str | None = None  # the id of a native call that still wants its answer
    scope: dict[str, Any] | None = None  # nodes / tool groups the task may use (E3-04)
    proposable: list[dict[str, Any]] = field(default_factory=list)  # E3-01b
    # the capabilities whose whole description the model has read (the catalogue holds only the
    # first sentence; the rest comes with the first result or refusal of each, H4)
    described: set[str] = field(default_factory=set)
    # after a check of a known shape (admin_checks): the tools of the one short turn that words
    # its results; ``None`` once that turn was asked (then every tool of the run again)
    check_offer: list[dict[str, Any]] | None = None
    web: web_access.WebBudget = field(default_factory=web_access.WebBudget)
    # the screen-read mark is stored on this task already (a desktop.* call answered, #462)
    screen_mark_stored: bool = False
    # Research: its frame (quick, default, thorough) and the progress guard (a model turn that
    # brings no new evidence counts as stalled)
    research_depth: str | None = None
    progress_mark: int = 0
    informative: int = 0  # results that carry content: what the progress guard counts
    counted_turns: int = 0
    stalled: int = 0
    # calls that did not deliver a result (a link that did not load, a refused or failed tool):
    # the diagnosis, the card and the answer say so instead of passing over them
    failed: list[dict[str, Any]] = field(default_factory=list)


def _not_confirmed_yet(s: "_Run", diagnosis: dict[str, Any]) -> None:
    """#224: the person changed a setting a moment ago and the run read the event log: a summary
    or finding that says the setting is off becomes "not confirmed yet" (missing new events show
    nothing that soon), and the notes say why."""
    if recent_change.EVENTS_LOG not in s.used or not recent_change.just_changed_in_task(s.prompt):
        return
    language = language_of_task(s.prompt)
    changed = False
    for f in diagnosis.get("findings") or []:
        claim = str(f.get("claim") or "")
        text = recent_change.qualify_claim(claim, language)
        if text != claim:
            f["claim"], changed = text, True
    summary = str(diagnosis.get("summary") or "")
    guarded, removed = recent_change.guard(summary, language)
    if removed:
        diagnosis["summary"], changed = guarded, True
    if changed:
        diagnosis.setdefault("notes", []).append(
            "the person changed the setting a moment ago: no new event yet is not confirmed, "
            "not off"
        )


def _with_reason(node_id: str, a: prompts.ToolAction) -> dict[str, Any]:
    """The input of a call, with the call's reason for the project tools: the native protocol takes
    ``reason`` out of the arguments as the call's own (parse_native), but a project write needs it
    as the reason of its Verlauf line under an Akten scope (D146), and close/reopen/merge as their
    own field. The project tools drop it again where the schema has no such field."""
    if node_id != str(PROJECT_NODE_ID) or not a.reason or not isinstance(a.input, dict):
        return a.input
    if "reason" in a.input:
        return a.input
    return {**a.input, "reason": a.reason}
