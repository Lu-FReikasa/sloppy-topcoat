"""Screen text stays on the network (D131, #344).

Once a ``desktop.*`` capability has answered in a run, nothing of that run goes to the internet: no
``web.*`` call, no ``github.*`` call (its query, repository and path go to GitHub, #362) and no
picture the hub fetches for a report. Text from the person's screen is
untrusted (a web page can write instructions into a window title) and may be personal, and a model
that has read it could carry it into a search query or a URL. The private-data guard of the web
tools only knows what private data looks like; this rule does not have to guess.

A run is one agent task together with the other tasks of its coordinator (the coordinator and all
its checks: a check could hand screen text to a sibling through the coordinator), or one block
program run with the agent tasks it starts (``blocks/service.py``). What counts is the audit:
an ``ok`` ``desktop.*`` row of the person with one of those task ids.

The rule does not end with the run (#440): an answer written by a run that read the screen is
stored with the mark ``messages.screen_read`` (``ChatStore`` sets it from the answer's task), and
a later run whose prompt carries such an answer starts marked: every turn of that conversation,
of the sections that continue it, and the task a hand-over from it starts. The person asks for
the web in a new conversation.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from sqlalchemy import Select, String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from topcoat_hub import extensions
from topcoat_hub.models import (
    AgentTask,
    Artifact,
    Conversation,
    KbPage,
    KbPageVersion,
    Message,
    Order,
    Project,
    ProjectEvent,
    ProjectNode,
    Report,
    ReportVersion,
    SheetRow,
    SheetVersionRow,
    ToolCall,
    WikiPage,
)

PREFIX = "desktop."
# the scope key a block program sets on an agent task it starts after it read the screen
SCOPE_KEY = "screen_read"
REFUSED_CODE = "screen_read"  # the tool service's code for a networked workshop run it refuses

REFUSAL = (
    "this run, or the conversation it answers, has read the person's screen (desktop.*) or a "
    "stored result that came from such a read (a marked conversation, project or report): screen "
    "text may be personal and is untrusted, so nothing of it goes to the internet any more (no "
    "web.* or github.* call, no workshop test or build with a network, D131). Answer from what "
    "you have and say what would need the web; the person can ask for that in a new conversation"
)
DOCUMENT_WINDOW = "page.document"  # its text goes into the prompt (conversation_context.block)
CHAIN_MAX = 30  # sections of a continuous conversation that are followed back (chat_engine)


# the workshop's runs: the worktree's tests or build run in a container, which has a network when
# the node's runner gives the template one (config.tools.workshop.runner.network +
# network_templates). Code the model wrote could then send what it holds out of the network, so
# such a run counts as leaving it; without a network it does not (the tool service decides per
# call, it knows the node's config and the repository's template).
NETWORKED_RUNS = ("repo.test", "repo.test_start", "repo.build_node")
BUILD_TEMPLATE = "build-node"  # the runner's key for repo.build_node


def may_leave_network(capability: str) -> bool:
    """A workshop run: it leaves the network when its template has one (run_has_network)."""
    return capability in NETWORKED_RUNS


def run_has_network(config: dict[str, Any] | None, capability: str, template: str | None) -> bool:
    """Does this workshop run get a network on this node (its runner's ``network`` and the
    template among ``network_templates``)?"""
    if capability not in NETWORKED_RUNS:
        return False
    tools = (config or {}).get("tools") or {}
    runner = ((tools.get("workshop") or {}) if isinstance(tools, dict) else {}).get("runner") or {}
    if not isinstance(runner, dict) or not runner.get("network"):
        return False
    key = BUILD_TEMPLATE if capability == "repo.build_node" else template
    return bool(key) and key in (runner.get("network_templates") or [])


# The workshop's scratch copy of a repository is shared by every run (#477, option a): a marked
# run that changes it leaves code that may carry screen text, and a later unmarked run's test with
# a network would run that code. The hub keeps a mark per copy, that is per node and repository
# name (``dev_worktrees.screen_read``): ``changed`` (uncommitted changes of a marked run),
# ``branches`` (work branches a marked run committed to), ``current`` (the branch the copy is on,
# when known) and ``kept`` (branches the copy no longer has that work on, while the repository's
# branch does).
WORKTREE_CHANGES = ("repo.write", "repo.edit", "repo.apply_patch", "repo.commit")
# the runs of an agent or a program refused on a marked copy when their template has a network
# (``repo.build_node`` is not: it fetches modules only for the default branch's files, then builds
# without a network)
WORKTREE_TEST_RUNS = ("repo.test", "repo.test_start")
WORKTREE_REFUSED_CODE = "screen_read_worktree"
WORKTREE_REFUSAL = (
    "the workshop's copy of this repository holds changes that a run made after reading the "
    "person's screen (D131): its tests could send screen text out, and this template has a "
    "network. Tests with a network run again once the copy is clean: a repo.reset that throws the "
    "changes away, or a repo.start of a new work branch. Say so to the person; do not discard "
    "work on your own"
)


def marks_worktree(capability: str) -> bool:
    """A call of a marked run that leaves its text in the shared scratch copy."""
    return capability in WORKTREE_CHANGES


def worktree_marked(state: dict[str, Any] | None) -> bool:
    """Does the scratch copy hold code of a marked run (uncommitted, or on the branch it is on)?
    A copy whose branch is unknown counts as marked while any branch is."""
    if not state:
        return False
    branches = state.get("branches") or []
    current = state.get("current")
    return bool(state.get("changed")) or (current in branches if current else bool(branches))


def worktree_before(state: dict[str, Any] | None, capability: str) -> dict[str, Any]:
    """The mark before a marked run's change goes to the node (a failed call may still have
    written part of it: fail closed)."""
    out = dict(state or {})
    if capability in WORKTREE_CHANGES:
        out["changed"] = True
    return out


def worktree_pushed(state: dict[str, Any] | None, branch: str) -> dict[str, Any] | None:
    """The mark when a confirmed ``repo.push`` goes to the node: it commits every change of the
    copy on ``branch`` first, so marked changes mark that branch, as with ``repo.commit``. Noted
    before the call (the commit stays when the push after it fails); ``changed`` stays until the
    next ``repo.start`` or ``repo.reset``."""
    if not state or not state.get("changed"):
        return state
    branches = [b for b in state.get("branches") or [] if isinstance(b, str) and b != branch]
    return {**state, "branches": [*branches, branch]}


def _held(state: dict[str, Any] | None) -> set[str]:
    """The branches the hub knows to hold work of a marked run."""
    st = state or {}
    names = [*(st.get("branches") or []), *(st.get("kept") or [])]
    return {b for b in names if isinstance(b, str)}


def branch_marked(state: dict[str, Any] | None, branch: str) -> bool:
    """Does ``branch`` of the repository hold work of a marked run (D131)? Marked changes that the
    hub saw no commit of count for the work branch the copy is on (any, when that is unknown): the
    commit's answer may have been lost."""
    if not state:
        return False
    if branch in _held(state):
        return True
    on_it = branch.startswith("topcoat/") and state.get("current") in (None, branch)
    return bool(state.get("changed")) and on_it


def listed_marked(state: dict[str, Any] | None, listed: list[dict[str, Any]]) -> set[str]:
    """The marked ones (:func:`branch_marked`) of a repository's branches as its node lists them.
    The counts against the default branch say more than the hub may have seen, a step whose answer
    was lost for example: a marked branch that is not ahead was taken into the default branch, and
    a branch that is not behind holds everything of a marked default branch."""
    marked = {n for b in listed if branch_marked(state, n := str(b.get("name") or ""))}
    known = _held(state)
    default = next((str(b.get("name") or "") for b in listed if b.get("default")), "")
    others = [b for b in listed if not b.get("default")]
    if default and any(b.get("ahead") == 0 and b.get("name") in known for b in others):
        marked.add(default)
    if default in marked:
        marked |= {str(b.get("name") or "") for b in others if b.get("behind") == 0}
    return marked


def branch_carried(state: dict[str, Any] | None, source: str, target: str) -> dict[str, Any] | None:
    """The mark once ``target`` holds everything of ``source`` (taken into it, or started from
    it): what marks the one marks the other."""
    if not state or not branch_marked(state, source):
        return state
    branches = [b for b in state.get("branches") or [] if isinstance(b, str) and b != target]
    return {**state, "branches": [*branches, target]}


def repository_new(state: dict[str, Any] | None) -> dict[str, Any] | None:
    """The mark once a new local repository takes a name (D76): it has none of an old one's
    branches; a marked copy the node may still hold stays marked until ``repo.start``."""
    return {"changed": True} if worktree_marked(state) else None


def worktree_after(
    state: dict[str, Any] | None,
    capability: str,
    call_input: dict[str, Any],
    output: Any,
    marked_run: bool,
) -> dict[str, Any] | None:
    """The mark after a call that succeeded. ``repo.start`` puts the copy on a branch (a new one
    starts from the default branch and is no longer a marked one in the copy; the repository's own
    branch of that name stays as it was, so it is ``kept``, as is a new one from a marked default
    branch; ``continue`` keeps the branch as it is), ``repo.reset`` throws uncommitted changes away
    (a branch that may have got them in a commit whose answer was lost is ``kept`` as well),
    and a ``repo.commit`` of a marked run, or of a copy with marked changes, keeps them on the
    branch it names. None when nothing is marked any more."""
    out = dict(state or {})
    branches = [b for b in out.get("branches") or [] if isinstance(b, str)]
    got = output if isinstance(output, dict) else {}
    branch = got.get("branch") if isinstance(got.get("branch"), str) else None
    if capability in ("repo.start", "repo.reset") and out.get("changed") and out.get("current"):
        # a commit of the changes may have reached the branch, its answer lost
        out["kept"] = [*(b for b in out.get("kept") or [] if b != out["current"]), out["current"]]
    if capability == "repo.start":
        out["changed"] = False
        if branch and not got.get("continued"):
            base = str(got.get("based_on") or "").removeprefix("origin/")
            if _held(out) & {branch, base}:
                kept = [b for b in out.get("kept") or [] if isinstance(b, str) and b != branch]
                out["kept"] = [*kept, branch]
            branches = [b for b in branches if b != branch]
        out["current"] = branch
    elif capability == "repo.reset":
        out["changed"] = False
    elif capability == "repo.commit" and branch and (marked_run or out.get("changed")):
        # the commit keeps every change of the copy (``git add -A``) on that branch: a marked
        # run's, and a marked change an unmarked run or the person commits (without a branch in
        # the answer the copy stays marked as changed)
        branches = [*[b for b in branches if b != branch], branch]
        out["current"] = branch
        out["changed"] = False
    out["branches"] = branches
    if not out.get("changed") and not branches and not out.get("kept"):
        return None
    return out


def reads_screen(capability: str) -> bool:
    return capability.startswith(PREFIX)


def leaves_network(capability: str) -> bool:
    """A call whose input goes to the internet: every ``web.*`` and ``github.*`` capability, and
    the hub's fetch of a report picture (``research.report.image``)."""
    return capability.startswith(("web.", "github.")) or capability == "research.report.image"


async def read_in_run(db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID) -> bool:
    """Has this task's run (the task, its coordinator, and the coordinator's other checks) read
    the screen: a ``desktop.*`` call answered in it, or one of its tasks carries the mark
    (``scope["screen_read"]``: it started marked, or it read a stored result with screen text,
    :func:`mark_task`)?"""
    task = await db.get(AgentTask, task_id)
    if task is None or task.user_id != user_id:
        return False
    tasks = select(AgentTask.id).where(AgentTask.user_id == user_id, AgentTask.id == task_id)
    return await _tree_read(db, user_id, tasks)


async def mark_task(db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID) -> None:
    """The task read a stored result that carries screen text (#461): it keeps the mark from now
    on (the hub sets it, nothing takes it back), and so do the coordinator and its other checks
    through :func:`read_in_run`."""
    task = await db.get(AgentTask, task_id)
    if task is None or task.user_id != user_id:
        return
    if not (task.scope or {}).get(SCOPE_KEY):
        task.scope = {**(task.scope or {}), SCOPE_KEY: True}


# hub tools whose results carry stored text of the person's projects, knowledge base, chats,
# tasks (``topcoat.state`` shows a conversation's messages and a task's summary), infrastructure
# pages (``kb.*``), sheets or wiki
READ_PREFIXES = ("project.", "knowledge.", "topcoat.", "kb.", "sheets.", "wiki.")
# the file names of the knowledge sources "Berichte" (report_knowledge) and "Projekte"
# (project_knowledge): the first eight hex digits of the report's or project's id
_REPORT_FILE = re.compile(r"\breport-([0-9a-f]{8})-")
_PROJECT_FILE = re.compile(r"\bproject-([0-9a-f]{8})-")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# ids looked at per result; a result that names more counts as marked (it is not looked through,
# so it is not let through either)
IDS_MAX = 5000


def reads_stored(capability: str) -> bool:
    """Whether a result of this tool may carry stored screen text (:func:`result_marked`): the
    hub's own reads and every installed extension's (D156)."""
    return capability.startswith(READ_PREFIXES) or extensions.of_capability(capability) is not None


class _TooMany(Exception):
    pass


def _ids(value: Any, out: set[str], keys: tuple[str, ...]) -> None:
    """Every UUID under one of ``keys`` in a JSON value."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k in keys and isinstance(v, str) and _UUID.match(v.lower()):
                out.add(v.lower())
                if len(out) > IDS_MAX:
                    raise _TooMany
            else:
                _ids(v, out, keys)
    elif isinstance(value, list):
        for v in value:
            _ids(v, out, keys)


async def result_marked(
    db: AsyncSession, user_id: uuid.UUID, capability: str, call_input: Any, output: Any
) -> bool:
    """Does the result of this hub tool carry screen text (#461): it shows a node or the text of a
    project that holds a result of a marked run (``project.*``: a node's ``project_id``, a
    project's or node's ``id``, the node a call names), a file of the knowledge base written from a
    marked report or project (``knowledge.*``), a marked chat's messages or task summary
    (``topcoat.state``), or a marked version of a page or sheet (:func:`_text_marked`)? Own rows."""
    if not reads_stored(capability):
        return False
    own = ("topcoat.", "kb.", "sheets.", "wiki.")
    if capability.startswith(own) or extensions.of_capability(capability) is not None:
        return await _text_marked(db, user_id, capability, call_input, output)
    if capability == "project.list":
        # the list shows each project's title and description only: it carries screen text only
        # where a marked run wrote one of them (maintainer on the #462 review)
        listed: set[str] = set()
        try:
            _ids(output, listed, ("id",))
        except _TooMany:
            return True
        return await titles_marked(db, user_id, {uuid.UUID(i) for i in listed})
    if capability.startswith("project."):
        ids: set[str] = set()
        try:
            _ids(call_input, ids, ("project_id", "node_id", "id"))
            _ids(output, ids, ("id", "project_id"))
        except _TooMany:
            return True
        uids = [uuid.UUID(i) for i in ids]
        if not uids:
            return False
        projects = set(
            await db.scalars(
                select(ProjectNode.project_id).where(
                    ProjectNode.user_id == user_id, ProjectNode.id.in_(uids)
                )
            )
        )
        projects |= set(
            await db.scalars(
                select(Project.id).where(Project.user_id == user_id, Project.id.in_(uids))
            )
        )
        return await projects_marked(db, user_id, projects)
    text = json.dumps(output, ensure_ascii=False) if not isinstance(output, str) else output
    reports = set(_REPORT_FILE.findall(text))
    for prefix in sorted(reports)[:IDS_MAX]:
        for report in await db.scalars(
            select(Report).where(
                Report.user_id == user_id, cast(Report.id, String).startswith(prefix)
            )
        ):
            if await report_marked(db, user_id, report):
                return True
    found: set[uuid.UUID] = set()
    for prefix in sorted(set(_PROJECT_FILE.findall(text)))[:IDS_MAX]:
        found |= set(
            await db.scalars(
                select(Project.id).where(
                    Project.user_id == user_id, cast(Project.id, String).startswith(prefix)
                )
            )
        )
    return await projects_marked(db, user_id, found)


def _named(rows: Any, key: str) -> list[str]:
    """The texts under ``key`` in a result's list of rows."""
    found = rows if isinstance(rows, list) else []
    return [r[key] for r in found if isinstance(r, dict) and isinstance(r.get(key), str)]


async def kb_marked(
    db: AsyncSession, user_id: uuid.UUID, names: list[str], *, history: bool = False
) -> set[str]:
    """Those of the infrastructure pages whose current text carries the mark
    (``kb_page_versions.screen_read``); with ``history`` the ones with any marked version (their
    diffs show it)."""
    stmt = (
        select(KbPage.name)
        .join(KbPageVersion, KbPageVersion.page_id == KbPage.id)
        .where(
            KbPage.user_id == user_id,
            KbPage.name.in_(names),
            KbPageVersion.screen_read.is_(True),
        )
    )
    if not history:
        stmt = stmt.where(KbPageVersion.number == KbPage.version)
    return set(await db.scalars(stmt))


async def _text_marked(
    db: AsyncSession, user_id: uuid.UUID, capability: str, call_input: Any, output: Any
) -> bool:
    """A result of ``topcoat.state``, ``kb.*``, ``sheets.*`` or ``wiki.*``: does it show a marked
    conversation, task or version? An extension's result goes to its own check (D156)."""
    if (ext := extensions.of_capability(capability)) is not None:
        # install() refuses read tools without one
        check = ext.screen_marked
        return check is not None and await check(db, user_id, capability, call_input, output)
    if capability.startswith("topcoat."):
        return capability == "topcoat.state" and await _topcoat_marked(db, user_id, call_input)
    given = call_input if isinstance(call_input, dict) else {}
    got = output if isinstance(output, dict) else {}
    if capability.startswith("kb."):
        return await _kb_result_marked(db, user_id, capability, got)
    if capability.startswith("sheets."):
        return await _sheets_result_marked(db, user_id, capability, given, got)
    return await _wiki_result_marked(db, user_id, capability, given, got)


async def _kb_result_marked(
    db: AsyncSession, user_id: uuid.UUID, capability: str, output: dict[str, Any]
) -> bool:
    """``kb.lookup`` and ``kb.history`` show the page they name, ``kb.search`` a piece of each."""
    names = _named([output], "name") + _named(output.get("pages"), "name")
    return bool(await kb_marked(db, user_id, names, history=capability == "kb.history"))


async def _sheets_result_marked(
    db: AsyncSession,
    user_id: uuid.UUID,
    capability: str,
    call_input: dict[str, Any],
    output: dict[str, Any],
) -> bool:
    """``sheets.read`` shows a sheet's current text. ``sheets.list`` shows titles and artists only:
    a marked sheet counts there when no unmarked version of it has the same ones."""
    listed = capability != "sheets.read"
    raw = _named(output.get("sheets"), "id") if listed else [str(call_input.get("id"))]
    try:
        ids = [uuid.UUID(i) for i in raw]
    except ValueError:
        return False  # the tool answers no such id
    stmt = (
        select(SheetVersionRow.id)
        .join(SheetRow, SheetRow.id == SheetVersionRow.sheet_id)
        .where(
            SheetRow.user_id == user_id,
            SheetRow.id.in_(ids),
            SheetVersionRow.number == SheetRow.version,
            SheetVersionRow.screen_read.is_(True),
        )
        .limit(1)
    )
    if listed:
        plain = aliased(SheetVersionRow)
        stmt = stmt.where(
            ~select(plain.id)
            .where(
                plain.sheet_id == SheetRow.id,
                plain.screen_read.is_(False),
                plain.title == SheetRow.title,
                plain.artist == SheetRow.artist,
            )
            .exists()
        )
    return await db.scalar(stmt) is not None


async def wiki_marked(
    db: AsyncSession, user_id: uuid.UUID, paths: list[str], *, first: bool = False
) -> set[str]:
    """Those of the wiki pages whose current version was taken from a marked document
    (``report_versions.meta["screen_read"]``, wiki_store.py); with ``first`` the ones whose first
    version was: that one gave the page its title."""
    number = ReportVersion.version == (1 if first else Report.current_version)
    return set(
        await db.scalars(
            select(WikiPage.path)
            .join(Report, Report.id == WikiPage.report_id)
            .join(ReportVersion, (ReportVersion.report_id == Report.id) & number)
            .where(
                WikiPage.user_id == user_id,
                Report.user_id == user_id,
                WikiPage.path.in_(paths),
                ReportVersion.meta[SCOPE_KEY].as_boolean().is_(True),
            )
        )
    )


async def _wiki_result_marked(
    db: AsyncSession,
    user_id: uuid.UUID,
    capability: str,
    call_input: dict[str, Any],
    output: dict[str, Any],
) -> bool:
    """``wiki.read`` shows a page, ``wiki.list`` with a query a piece of each page it names;
    without one it shows the titles only."""
    paths = _named([output], "path") + _named(output.get("pages"), "path")
    if await wiki_marked(db, user_id, paths, first=True):
        return True
    if capability == "wiki.list" and not str(call_input.get("query") or "").strip():
        return False
    return bool(await wiki_marked(db, user_id, paths))


async def _topcoat_marked(db: AsyncSession, user_id: uuid.UUID, call_input: Any) -> bool:
    """``topcoat.state`` with ``what=chat`` shows a conversation's messages, ``what=task`` a
    task's question and summary: the mark of that conversation or task comes along."""
    if not isinstance(call_input, dict):
        return False
    what, raw = call_input.get("what"), call_input.get("id")
    try:
        ref = uuid.UUID(str(raw))
    except ValueError:
        return False
    if what == "chat":
        return await conversation_marked(db, user_id, ref)
    if what == "task":
        return await task_marked(db, user_id, ref)
    return False


async def task_marked(db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID) -> bool:
    """Does this task's run carry screen text: it started marked (``scope["screen_read"]``, on the
    task or its coordinator), or a ``desktop.*`` call answered in it?"""
    task = await db.get(AgentTask, task_id)
    if task is None or task.user_id != user_id:
        return False
    if (task.scope or {}).get(SCOPE_KEY):
        return True
    if task.parent_id is not None:
        parent = await db.get(AgentTask, task.parent_id)
        if parent is not None and parent.user_id == user_id and (parent.scope or {}).get(SCOPE_KEY):
            return True
    return await read_in_run(db, user_id, task_id)


async def conversation_marked(
    db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> bool:
    """Does the conversation, or a section it continues, hold a message with the mark? Its
    history goes into the next turn's prompt. So does the text of the document whose window it was
    started at (``conversation_context.block``): a marked document counts, and the conversation the
    document came from is looked at like a section."""
    chain: list[uuid.UUID] = []
    pending: list[uuid.UUID | None] = [conversation_id]
    while pending and len(chain) <= CHAIN_MAX:
        cur = pending.pop(0)
        conv = await db.get(Conversation, cur) if cur is not None and cur not in chain else None
        if conv is None or conv.user_id != user_id:
            continue
        chain.append(conv.id)
        pending.append(conv.continues_id)
        if (conv.context or {}).get(SCOPE_KEY) is True:
            return True  # its document was marked when it started, also when that is gone now
        document = await _open_document(db, user_id, conv.context)
        if document is not None:
            if await _document_run_marked(db, user_id, document):
                return True
            pending.append(document.conversation_id)
    if not chain:
        return False
    marked = await db.scalar(
        select(Message.id)
        .where(
            Message.user_id == user_id,
            Message.conversation_id.in_(chain),
            Message.screen_read.is_(True),
        )
        .limit(1)
    )
    if marked is not None:
        return True
    # an answer that reached the conversation by another way (a hand-off's result, a report)
    # may carry no mark: the audit of the conversation's own tasks decides as well
    tasks = select(AgentTask.id).where(
        AgentTask.user_id == user_id,
        or_(
            AgentTask.conversation_id.in_(chain),
            AgentTask.id.in_(
                select(Message.agent_task_id).where(
                    Message.user_id == user_id,
                    Message.conversation_id.in_(chain),
                    Message.agent_task_id.is_not(None),
                )
            ),
        ),
    )
    return await _tree_read(db, user_id, tasks, started_marked=False)


async def _tree_read(
    db: AsyncSession, user_id: uuid.UUID, tasks: Select[Any], *, started_marked: bool = True
) -> bool:
    """Did the run of one of ``tasks`` (each task with its coordinator and the coordinator's other
    checks) read the screen: a ``desktop.*`` call answered in it, or (``started_marked``) one of
    its tasks started marked (``scope["screen_read"]``)?"""
    roots = select(func.coalesce(AgentTask.parent_id, AgentTask.id)).where(
        AgentTask.user_id == user_id, AgentTask.id.in_(tasks)
    )
    tree = select(AgentTask.id).where(
        AgentTask.user_id == user_id,
        or_(AgentTask.id.in_(roots), AgentTask.parent_id.in_(roots)),
    )
    if started_marked:
        flagged = await db.scalar(
            select(AgentTask.id)
            .where(
                AgentTask.user_id == user_id,
                AgentTask.id.in_(tree),
                AgentTask.scope[SCOPE_KEY].as_boolean().is_(True),
            )
            .limit(1)
        )
        if flagged is not None:
            return True
    found = await db.scalar(
        select(ToolCall.id)
        .where(
            ToolCall.user_id == user_id,
            ToolCall.ok.is_(True),
            ToolCall.capability.startswith(PREFIX, autoescape=True),
            ToolCall.task_id.in_(tree),
        )
        .limit(1)
    )
    return found is not None


async def _open_document(
    db: AsyncSession, user_id: uuid.UUID, context: dict[str, Any] | None
) -> Report | Artifact | None:
    """The person's own document whose window a conversation was started at, if there is one."""
    if not context or context.get("module") != DOCUMENT_WINDOW:
        return None
    props = context.get("props") or {}
    try:
        ref = uuid.UUID(str(props.get("id")))
    except ValueError:
        return None
    found: Report | Artifact | None = (
        await db.get(Report, ref) if props.get("kind") == "report" else await db.get(Artifact, ref)
    )
    return found if found is not None and found.user_id == user_id else None


async def _document_run_marked(
    db: AsyncSession, user_id: uuid.UUID, document: Report | Artifact
) -> bool:
    """Does the run that made the document carry the mark: its task, or for a report a run that
    filed one of its versions (``meta["screen_read"]``)?"""
    if isinstance(document, Report):
        version = await db.scalar(
            select(ReportVersion.version)
            .where(
                ReportVersion.report_id == document.id,
                ReportVersion.meta[SCOPE_KEY].as_boolean().is_(True),
            )
            .limit(1)
        )
        if version is not None:
            return True
    return document.task_id is not None and await task_marked(db, user_id, document.task_id)


async def context_marked(
    db: AsyncSession, user_id: uuid.UUID, context: dict[str, Any] | None
) -> bool:
    """Does the window a conversation starts at show a marked document of the Ablage?"""
    document = await _open_document(db, user_id, context)
    return document is not None and await document_marked(db, user_id, document)


async def keep_document_mark(
    db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> None:
    """A turn has the text of the conversation's document in its prompt: a document that got the
    mark after the conversation started leaves it on the conversation, as at its start."""
    conv = await db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user_id or (conv.context or {}).get(SCOPE_KEY) is True:
        return
    if await context_marked(db, user_id, conv.context):
        conv.context = {**(conv.context or {}), SCOPE_KEY: True}
        await db.commit()


async def document_marked(
    db: AsyncSession, user_id: uuid.UUID, document: Report | Artifact
) -> bool:
    """Does a document of the Ablage carry the mark: the run that made it, or the conversation it
    was asked from (:func:`report_marked`)?"""
    if document.user_id != user_id:
        return False
    if await _document_run_marked(db, user_id, document):
        return True
    return document.conversation_id is not None and await conversation_marked(
        db, user_id, document.conversation_id
    )


async def report_marked(db: AsyncSession, user_id: uuid.UUID, report: Report) -> bool:
    """Does a report carry screen text (#456): the task that filed it ran marked or read the
    screen, the conversation it was asked from holds the mark, or a marked run filed one of its
    versions (``meta["screen_read"]``: a block program's report names no task, a revision's names
    the first one)? A run started from the report (a revision) has its text in the prompt, so it
    starts marked."""
    return await document_marked(db, user_id, report)


async def project_marked(db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    """Does a project hold a result of a run that read the screen (#456): a request, a review or
    a run of one of its nodes (``task_id``, ``run_id``), or a run started on its page
    (``scope["project"]``), that started marked or made an ``ok`` ``desktop.*`` call? A run of
    the project reads its results (the project tools, the results of the tasks it waits for), so
    it starts marked, like a turn of a marked conversation."""
    return await projects_marked(db, user_id, {project_id})


async def projects_marked(
    db: AsyncSession, user_id: uuid.UUID, project_ids: set[uuid.UUID] | list[uuid.UUID]
) -> bool:
    """:func:`project_marked` for any of several projects, in a few queries. Besides the runs of
    a project's nodes and page, a run that wrote into the project counts (its line in the Akte
    names the agent task: a node it made or changed, a change set the person applied, a message
    it filed, #461), so a marked run cannot carry its text into an unmarked project. The lines of
    the nodes it holds now count too, also the ones in the Akte a node lay in before."""
    found = await with_sources(db, user_id, project_ids)
    if found is None or await from_marked_template(db, user_id, found):
        return True
    ids = list(found)
    if not ids:
        return False
    nodes = select(ProjectNode).where(
        ProjectNode.user_id == user_id, ProjectNode.project_id.in_(ids)
    )
    # a request written from a marked conversation carries the mark itself, also when no task
    # took it (the queue refused it, message_service.queue, #461)
    flagged = await db.scalar(
        nodes.with_only_columns(ProjectNode.id)
        .where(ProjectNode.stats[SCOPE_KEY].as_boolean().is_(True))
        .limit(1)
    )
    if flagged is not None:
        return True
    writers = select(ProjectEvent.agent_task_id).where(
        ProjectEvent.user_id == user_id,
        # by node as well: an order that joins an Akte brings its nodes along, their lines stay
        # in the project they were written in
        or_(
            ProjectEvent.project_id.in_(ids),
            ProjectEvent.node_id.in_(nodes.with_only_columns(ProjectNode.id)),
        ),
        ProjectEvent.agent_task_id.is_not(None),
    )
    tasks = select(AgentTask.id).where(
        AgentTask.user_id == user_id,
        or_(
            AgentTask.id.in_(nodes.with_only_columns(ProjectNode.task_id)),
            AgentTask.id.in_(nodes.with_only_columns(ProjectNode.run_id)),
            AgentTask.id.in_(writers),
            AgentTask.scope["project"].astext.in_([str(p) for p in ids]),
        ),
    )
    return await _tree_read(db, user_id, tasks)


# the lines of a project's Akte that write its title or description (``project.archived`` is an
# update that drops the project, and may change the title or description in the same call)
TITLE_EVENTS = ("project.created", "project.updated", "project.archived", "project.from_template")
# copies of copies followed back to their first source; a longer chain counts as marked
COPY_DEPTH = 16


async def with_sources(
    db: AsyncSession, user_id: uuid.UUID, project_ids: set[uuid.UUID] | list[uuid.UUID]
) -> set[uuid.UUID] | None:
    """The projects and every project they were duplicated from (``project.duplicate`` copies the
    description and the nodes; the copy's Akte names the run that copied, not the one that wrote
    the text). None when the chain is longer than :data:`COPY_DEPTH` (it counts as marked)."""
    found = set(project_ids)
    frontier = set(found)
    for _ in range(COPY_DEPTH):
        if not frontier:
            return found
        sources = await db.scalars(
            select(ProjectEvent.payload["duplicate_of"].astext).where(
                ProjectEvent.user_id == user_id,
                ProjectEvent.project_id.in_(list(frontier)),
                ProjectEvent.kind == "project.from_template",
                ProjectEvent.payload["duplicate_of"].astext.is_not(None),
            )
        )
        new: set[uuid.UUID] = set()
        for source in sources:
            try:
                new.add(uuid.UUID(str(source)))
            except ValueError:
                continue
        frontier = new - found
        found |= frontier
    return found if not frontier else None


async def from_marked_template(
    db: AsyncSession, user_id: uuid.UUID, project_ids: set[uuid.UUID] | list[uuid.UUID]
) -> bool:
    """Was one of these projects created from a template saved from a marked project (#472)?
    Its ``project.from_template`` line says so; the template keeps no pointer to its source."""
    ids = list(project_ids)
    if not ids:
        return False
    hit = await db.scalar(
        select(ProjectEvent.id)
        .where(
            ProjectEvent.user_id == user_id,
            ProjectEvent.project_id.in_(ids),
            ProjectEvent.kind == "project.from_template",
            ProjectEvent.payload["screen_read"].as_boolean().is_(True),
        )
        .limit(1)
    )
    return hit is not None


async def titles_marked(
    db: AsyncSession, user_id: uuid.UUID, project_ids: set[uuid.UUID] | list[uuid.UUID]
) -> bool:
    """Did a run that read the screen (or started marked) write the title or description of one
    of these projects? Its Akte names the run that created or changed the project."""
    found = await with_sources(db, user_id, project_ids)
    # a project made from a marked template has the template's description
    if found is None or await from_marked_template(db, user_id, found):
        return True
    ids = list(found)
    if not ids:
        return False
    writers = select(ProjectEvent.agent_task_id).where(
        ProjectEvent.user_id == user_id,
        ProjectEvent.project_id.in_(ids),
        ProjectEvent.kind.in_(TITLE_EVENTS),
        ProjectEvent.agent_task_id.is_not(None),
    )
    tasks = select(AgentTask.id).where(AgentTask.user_id == user_id, AgentTask.id.in_(writers))
    return await _tree_read(db, user_id, tasks)


async def tasks_marked(
    db: AsyncSession, user_id: uuid.UUID, task_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """Those of the tasks that ran marked, as :func:`task_marked` says for one, in two queries."""
    if not task_ids:
        return set()
    root = func.coalesce(AgentTask.parent_id, AgentTask.id)
    rows = await db.execute(
        select(AgentTask.id, root).where(AgentTask.user_id == user_id, AgentTask.id.in_(task_ids))
    )
    roots = {task: top for task, top in rows}
    marked = set(
        await db.scalars(
            select(root)
            .where(
                AgentTask.user_id == user_id,
                root.in_(set(roots.values())),
                or_(
                    AgentTask.scope[SCOPE_KEY].as_boolean().is_(True),
                    AgentTask.id.in_(
                        select(ToolCall.task_id).where(
                            ToolCall.user_id == user_id,
                            ToolCall.ok.is_(True),
                            ToolCall.task_id.is_not(None),
                            ToolCall.capability.startswith(PREFIX, autoescape=True),
                        )
                    ),
                ),
            )
            .distinct()
        )
    )
    return {task for task, top in roots.items() if top in marked}


async def _writers(
    db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Each node of the project with the tasks its lines name. By node, not by project: an order
    that joins an Akte brings its nodes along, their lines stay where they were written."""
    rows = await db.execute(
        select(ProjectEvent.node_id, ProjectEvent.agent_task_id)
        .where(
            ProjectEvent.user_id == user_id,
            ProjectEvent.node_id.in_(
                select(ProjectNode.id).where(
                    ProjectNode.user_id == user_id, ProjectNode.project_id == project_id
                )
            ),
            ProjectEvent.agent_task_id.is_not(None),
        )
        .distinct()
    )
    return [(node, task) for node, task in rows if node is not None and task is not None]


async def nodes_marked(
    db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID
) -> set[uuid.UUID] | None:
    """The nodes of a project whose text may come from the screen: a marked run worked on the node
    or wrote it (its line in an Akte names the task, also the Akte the node lay in before), its
    request came from a marked conversation, it answers such a node, or it lies below such a task
    (the hub files what a run brings below its task, not every page of it names the run). None:
    the project is a copy of a marked one, or was made from a marked template, so every node
    counts."""
    found = await with_sources(db, user_id, {project_id})
    if found is None or await from_marked_template(db, user_id, found):
        return None
    if await projects_marked(db, user_id, found - {project_id}):
        return None
    rows = (
        await db.execute(
            select(
                ProjectNode.id,
                ProjectNode.task_id,
                ProjectNode.run_id,
                ProjectNode.in_reply_to,
                ProjectNode.stats[SCOPE_KEY].as_boolean(),
                ProjectNode.parent_id,
                ProjectNode.kind,
            ).where(ProjectNode.user_id == user_id, ProjectNode.project_id == project_id)
        )
    ).all()
    writers = await _writers(db, user_id, project_id)
    tasks = await tasks_marked(
        db, user_id, {t for r in rows for t in (r[1], r[2]) if t} | {t for _, t in writers}
    )
    marked = {r[0] for r in rows if r[4] or r[1] in tasks or r[2] in tasks}
    marked |= {node for node, task in writers if task in tasks}
    handed = (
        await db.execute(
            select(Order.message_id, Order.conversation_id).where(
                Order.user_id == user_id,
                Order.project_id == project_id,
                Order.message_id.is_not(None),
                Order.conversation_id.is_not(None),
            )
        )
    ).all()
    for conversation in {c for _, c in handed if c is not None}:
        if await conversation_marked(db, user_id, conversation):
            marked |= {m for m, c in handed if c == conversation and m is not None}
    # a run's result names its run; the task it lies below was that run's, also when the task was
    # put back into the queue since (its task_id is empty then)
    works = {r[0] for r in rows if r[6] == "task"}
    marked |= {r[5] for r in rows if r[2] in tasks and r[5] in works}
    while more := {r[0] for r in rows if r[3] in marked or r[5] in marked & works} - marked:
        marked |= more
    return marked
