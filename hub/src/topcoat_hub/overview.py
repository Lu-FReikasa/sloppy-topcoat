"""The Overview's read model (#946): everything that is open for the person, whatever part of the
hub holds it, then what is done and what the machines reported.

A thing that waits is read from where it lives: an agent's proposal, a message between the
applications that needs a release, a change set, a fix that passed the workshop, a question or a
proposal of the memory, a question an employee left in an Akte. Nothing is copied, so a decided
thing is gone with the next look. Failures and reminders have no place of their own; they come from
the inbox's table (``inbox.py``) and wait until the person says "seen".

Only what holds work up waits for the person: a card to decide, a question back, a finished change.
A failure or a reminder is told, a new Akte or a memory is suggested; both stand in groups of their
own without a number; for a failure or a reminder the navigation has a dot.

:func:`open_things` is the only list: the Overview, the Akten page and the number in the navigation
(the length of its group ``waiting``) with its dot (``notices``) all read it, so they cannot
disagree. It decides nothing. Each entry carries the thing as its own card shows it, and the click
goes to the route that always took it, with that route's checks (D15, D83).
Everything is the person's own (D20).

An entry of a confidential Akte is told by the Akte's title only (D65 as D138 amends it): the title
and summary are what stands open on the screen; the card opens on a click.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import build_info, extensions, kb_proposals, sheet_proposals, sheet_scope
from topcoat_hub import overview_titles as titles
from topcoat_hub.db import release
from topcoat_hub.inbox import (
    DECIDED_AT_SOURCE,
    ERROR_KINDS,
    ORDER_KINDS,
    InboxStore,
    akten_of,
    item_view,
)
from topcoat_hub.memory_store import MemoryStore
from topcoat_hub.models import (
    AgentTask,
    InboxItem,
    IssueFix,
    Order,
    Project,
    ProjectChangeSet,
    ProjectEvent,
    ProjectNode,
)
from topcoat_hub.project_base import owned
from topcoat_hub.project_changesets import call_of, is_call

LAB_FINDING = "lab_finding"
# what the inbox holds that asks for the person's attention: a failure, a stop, a reminder
NOTICES = (ERROR_KINDS - {LAB_FINDING, "review_hint"}) | {
    "fix_blocked",
    "order_waiting",
    "project_reminder",
    "project_digest",
}
SUMMARY = 300
# the groups, by their names in ``OverviewOut``; only WAITING is counted
WAITING, NOTICE, SUGGESTION = "waiting", "notices", "suggestions"
GROUPS = (WAITING, NOTICE, SUGGESTION)


@dataclass
class Waiting:
    """One open thing. ``kind`` names the card, ``ref_id`` the row the click is about."""

    kind: str
    ref_id: str
    title: str
    summary: str = ""
    application: str = "chat"
    created_at: datetime | None = None
    expires_at: str | None = None
    akte: dict[str, str] | None = None
    open: dict[str, Any] = field(default_factory=dict)
    # the thing itself, under the name of its kind's field in ``WaitingItem``
    card: Any = None
    group: str = WAITING


@dataclass
class Fix:
    row: IssueFix
    issue: ProjectNode
    refusal: tuple[str, str] | None  # why it cannot be rolled out on the code that runs


async def passed_fixes(db: AsyncSession, fixes: Any, user_id: uuid.UUID) -> list[Fix]:
    """The fixes that passed the workshop and are still a question: not when another fix of the
    issue runs (live 2026-12-18: 2.65, 2.66 and 2.48 showed beside their live fixes) and not when
    the issue is closed or gone."""
    from topcoat_hub.issue_fixes import base_refusal

    await release(db)  # the fixes are read in sessions of their own
    rows = await fixes.waiting(user_id)
    if not rows:
        return []
    settled = {f.issue_id for f in await fixes.live_fixes(user_id)}
    issues = {
        n.id: n
        for n in await db.scalars(
            select(ProjectNode).where(
                owned(ProjectNode, user_id), ProjectNode.id.in_({f.issue_id for f in rows})
            )
        )
    }
    out = []
    for f in rows:
        issue = issues.get(f.issue_id)
        if issue is None or f.issue_id in settled or issue.status in ("done", "dropped"):
            continue
        if any(str(e.get("path", "")).startswith("node/") for e in [*f.edits, *f.files]):
            continue  # no roll-out click: it leaves through a pull request (D155)
        refusal = base_refusal(build_info.BUILD, f.base_commit or "", f"fix-{issue.number}")
        out.append(Fix(f, issue, refusal))
    return out


def _place(project: Project, node: ProjectNode | None = None) -> dict[str, Any]:
    props = {"project": str(project.id)}
    if node is not None:
        props["node"] = str(node.id)
    return {"module": "page.project", "props": props}


def _in_akte(entry: Waiting, project: Project | None, lang: str) -> Waiting:
    """Names the Akte; a confidential one is all the entry says."""
    if project is not None:
        entry.akte = {"id": str(project.id), "title": titles.akte(project, lang)}
        if project.confidential:
            entry.title, entry.summary = titles.confidential(titles.akte(project, lang), lang), ""
    return entry


def _proposal_app(p: dict[str, Any]) -> str:
    if p["kind"] in (sheet_proposals.SHEET_EDIT, sheet_scope.SHEET_SCOPE):
        return "sheets"
    if extensions.is_card(p["kind"]):  # D156: the extension's name is its cards' place
        return str(p.get("node") or "")
    if p["kind"] == kb_proposals.KB_CHANGE:
        return "admin"
    return "dev" if str(p["capability"]).startswith("repo.") else "admin"


async def _task_akten(
    db: AsyncSession, user_id: uuid.UUID, task_ids: set[str]
) -> dict[str, Project]:
    """The Akte each of these runs works for (``inbox.akten_of``)."""
    if not task_ids:
        return {}
    tasks = await db.scalars(
        select(AgentTask).where(
            AgentTask.user_id == user_id, AgentTask.id.in_([uuid.UUID(t) for t in task_ids])
        )
    )
    return {str(task): akte for task, akte in (await akten_of(db, user_id, tasks.all())).items()}


async def _proposals(
    db: AsyncSession,
    proposals: Any,
    user_id: uuid.UUID,
    lang: str,
    kept: Sequence[InboxItem],
    named: dict[str, Project],
) -> list[Waiting]:
    """The proposals that wait. ``kept`` and ``named`` as in :func:`open_things`: the inbox item
    of a proposal still names its Akte when nothing else ties the two any more."""
    if proposals is None:
        return []
    rows = await proposals.pending_in(db, user_id)
    akten = await _task_akten(db, user_id, {p["task_id"] for p in rows if p["task_id"]})
    places = {i.source_ref: _project_of(i) for i in kept if i.kind == "proposal"}
    out = []
    for p in rows:
        place = places.get(p["id"])
        akte = akten.get(p["task_id"] or "") or named.get(place or "")
        entry = Waiting(
            "proposal",
            p["id"],
            titles.proposal(p, lang),
            # the Akte was deleted for good, and the proposal still waits (as in closed_view)
            "" if akte is None and place else titles.clip(p["reason"], SUMMARY),
            application=_proposal_app(p),
            created_at=datetime.fromisoformat(p["created_at"]) if p["created_at"] else None,
            expires_at=p["expires_at"],
            open={"module": "page.tasks", "props": {"id": p["task_id"]}} if p["task_id"] else {},
            card=p,
        )
        out.append(_in_akte(entry, akte, lang))
    return out


async def _memory(db: AsyncSession, user_id: uuid.UUID, lang: str) -> list[Waiting]:
    store = MemoryStore(db, user_id)
    out = [
        Waiting(
            "memory_question",
            str(q.id),
            titles.memory_question(q.origin, q.context or {}, lang),
            created_at=q.created_at,
            open={"module": "page.memory"},
            card=q,
            group=SUGGESTION,
        )
        for q in await store.questions("open")
    ]
    for p in await store.proposals("proposed"):
        out.append(
            Waiting(
                "memory_proposal",
                str(p.id),
                titles.memory_proposal(p, lang),
                titles.clip(p.reason, SUMMARY),
                created_at=p.created_at,
                open={"module": "page.instructions"},
                card=p,
                group=SUGGESTION,
            )
        )
    return out


def _offers_akte(row: ProjectChangeSet) -> bool:
    """Whether the card is the offer of a new Akte and nothing else: no work waits for it."""
    return is_call(row) and call_of(row)[0] == "project.create"


async def _change_sets(db: AsyncSession, user_id: uuid.UUID, lang: str) -> list[Waiting]:
    rows = await db.execute(
        select(ProjectChangeSet, Project)
        .outerjoin(
            Project, and_(Project.id == ProjectChangeSet.project_id, owned(Project, user_id))
        )
        .where(
            owned(ProjectChangeSet, user_id),
            ProjectChangeSet.status == "pending",
            Project.trashed_at.is_(None),
        )
    )
    return [
        _in_akte(
            Waiting(
                "change_set",
                str(row.id),
                titles.change_set(row, titles.akte(project, lang) if project else None, lang),
                titles.clip(row.summary, SUMMARY),
                application="project",
                created_at=row.created_at,
                open=_place(project) if project else {"module": "page.project"},
                card=row,
                group=SUGGESTION if _offers_akte(row) else WAITING,
            ),
            project,
            lang,
        )
        for row, project in rows.all()
    ]


async def _reviews(
    db: AsyncSession, user_id: uuid.UUID, lang: str, found: Sequence[Waiting]
) -> list[Waiting]:
    """Tasks whose work is done and waits for the person's look (``in_review``): the board's
    "Your turn" counts them, so this list does too. Not a task that already has a card here
    (its fix, a release or a question under it), nor one a machine works on."""
    carded = {uuid.UUID(e.ref_id) for e in found if e.kind in ("release", "question")}
    taken: set[uuid.UUID] = set()
    if carded:
        rows = await db.execute(
            select(ProjectNode.parent_id, ProjectNode.in_reply_to).where(
                owned(ProjectNode, user_id), ProjectNode.id.in_(carded)
            )
        )
        taken = {i for pair in rows.all() for i in pair if i is not None}
    fix_cards = [uuid.UUID(e.ref_id) for e in found if e.kind == "fix"]
    busy = select(IssueFix.issue_id).where(
        IssueFix.user_id == user_id,
        or_(
            IssueFix.state.in_(("applying", "testing", "queued", "waiting")),
            IssueFix.id.in_(fix_cards),
        ),
    )
    found_rows = await db.execute(
        select(ProjectNode, Project)
        .join(Project, and_(Project.id == ProjectNode.project_id, owned(Project, user_id)))
        .where(
            owned(ProjectNode, user_id),
            ProjectNode.kind == "task",
            ProjectNode.status == "in_review",
            ProjectNode.trashed_at.is_(None),
            ProjectNode.next_iteration.is_(None),
            ProjectNode.id.not_in(busy),
            Project.trashed_at.is_(None),
            Project.status == "active",
        )
    )
    return [
        _in_akte(
            Waiting(
                "review",
                str(node.id),
                f"{node.number} {node.title}",
                application="project",
                created_at=node.updated_at,
                open=_place(project, node),
            ),
            project,
            lang,
        )
        for node, project in found_rows.all()
        if node.id not in taken
    ]


async def _messages(db: AsyncSession, user_id: uuid.UUID, lang: str) -> list[Waiting]:
    """Messages that need the person's release, and open questions an employee asked. A question
    the person noted down themselves is a note of theirs, not something that waits for them."""
    asked = exists().where(
        ProjectEvent.user_id == user_id,
        ProjectEvent.node_id == ProjectNode.id,
        ProjectEvent.kind == "report.added",
        ProjectEvent.actor_kind != "person",
    )
    rows = await db.execute(
        select(ProjectNode, Project)
        .join(Project, Project.id == ProjectNode.project_id)
        .where(
            owned(ProjectNode, user_id),
            owned(Project, user_id),
            Project.trashed_at.is_(None),
            Project.status != "closed",  # read-only until it is opened again
            ProjectNode.trashed_at.is_(None),
            or_(
                and_(
                    ProjectNode.msg_state == "awaiting_click",
                    or_(
                        ProjectNode.message_type == "project.order",
                        ProjectNode.message_type.like("%.request"),
                        ProjectNode.message_type.like("%.proposal"),
                    ),
                ),
                and_(
                    ProjectNode.report_kind == "question",
                    ProjectNode.answer.is_(None),
                    ProjectNode.current.is_(True),
                    or_(ProjectNode.message_type == "project.question", asked),
                ),
            ),
        )
    )
    out = []
    for node, project in rows.all():
        if node.msg_state == "awaiting_click":
            entry = Waiting("release", str(node.id), titles.message(node, lang))
            if (node.message_type or "").endswith(".proposal"):
                entry.summary = titles.clip((node.payload or {}).get("why"), SUMMARY)
            entry.application = node.source_app or "project"
        else:
            entry = Waiting("question", str(node.id), titles.clip(node.title))
            body = titles.clip(node.body, SUMMARY)
            entry.summary = "" if body == entry.title else body
            entry.application = "project"
        entry.created_at, entry.open, entry.card = node.created_at, _place(project, node), node
        out.append(_in_akte(entry, project, lang))
    return out


async def _fixes(db: AsyncSession, fixes: Any, user_id: uuid.UUID, lang: str) -> list[Waiting]:
    """Only what the click can roll out: not a fix made on other code, and not one the roll-out
    refuses for what it changes (the security core); its issue shows those."""
    from topcoat_hub.issue_fixes import rollout_refusal

    if fixes is None:
        return []
    found = [
        f
        for f in await passed_fixes(db, fixes, user_id)
        if f.refusal is None and rollout_refusal(f.row) is None
    ]
    projects = {
        p.id: p
        for p in await db.scalars(
            select(Project).where(
                owned(Project, user_id), Project.id.in_({f.issue.project_id for f in found})
            )
        )
    }
    out = []
    for f in found:
        project = projects.get(f.issue.project_id)
        if project is None or project.trashed_at is not None:
            continue
        entry = Waiting(
            "fix",
            str(f.row.id),
            titles.fix(f.issue.number, f.issue.title, lang),
            titles.clip(f.row.summary, SUMMARY),
            application="dev",
            created_at=f.row.updated_at or f.row.created_at,
            open=_place(project, f.issue),
            card=f,
        )
        out.append(_in_akte(entry, project, lang))
    return out


async def _asked_back(db: AsyncSession, user_id: uuid.UUID, order_ids: set[str]) -> set[str]:
    """The orders among ``order_ids`` whose question back is filed in an Akte (answered or not):
    the question itself is the entry, the order's own item would say it twice."""
    ids = [uuid.UUID(i) for i in order_ids]
    if not ids:
        return set()
    rows = await db.scalars(
        select(Order.id)
        .join(ProjectNode, ProjectNode.in_reply_to == Order.message_id)
        .where(
            Order.user_id == user_id,
            Order.id.in_(ids),
            ProjectNode.user_id == user_id,
            ProjectNode.message_type == "project.question",
        )
    )
    return {str(i) for i in rows}


def _project_of(i: InboxItem) -> str | None:
    """The id of the Akte an inbox item leads to or, for a run on its page, belongs to."""
    ref = i.ref or {}
    for place, key in (("props", "project"), ("akte", "id")):
        if isinstance(inner := ref.get(place), dict) and inner.get(key):
            return str(inner[key])
    return None


async def kept_items(db: AsyncSession, user_id: uuid.UUID) -> list[InboxItem]:
    """What the inbox's table keeps open, without what belongs to a deleted Akte."""
    items = await InboxStore(db, user_id).open_items()
    return without_deleted(items, await item_akten(db, user_id, items))


def without_deleted(items: Sequence[InboxItem], akten: dict[str, Project]) -> list[InboxItem]:
    """The items without those of an Akte that is in the trash or deleted for good. What still
    waits for its own click stays: only that decides it."""
    return [
        i
        for i in items
        if (key := _project_of(i)) is None
        or i.kind in DECIDED_AT_SOURCE
        or (key in akten and akten[key].trashed_at is None)
    ]


async def item_akten(
    db: AsyncSession, user_id: uuid.UUID, items: Sequence[InboxItem]
) -> dict[str, Project]:
    ids = {uuid.UUID(key) for i in items if (key := _project_of(i))}
    if not ids:
        return {}
    rows = await db.scalars(select(Project).where(owned(Project, user_id), Project.id.in_(ids)))
    return {str(p.id): p for p in rows}


def _closed(i: InboxItem, akte: Project | None) -> bool:
    """Whether the item's own words must not stand open: it belongs to a confidential Akte. The
    items of an Akte's orders name only the Akte already (``inbox._order_title``)."""
    return akte is not None and akte.confidential and i.kind not in ORDER_KINDS


def closed_view(i: InboxItem, akten: dict[str, Project]) -> dict[str, Any]:
    """:func:`inbox.item_view` for a list: one of a confidential Akte says the Akte's title only."""
    key = _project_of(i)
    akte = akten.get(key or "")
    if akte is None and key is not None:  # deleted for good, and the item still waits
        return {**item_view(i), "summary": ""}
    if akte is None or not _closed(i, akte):
        return item_view(i)
    return {**item_view(i), "title": akte.title, "summary": ""}


def _item_title(i: InboxItem, akte: Project | None, lang: str) -> str:
    """An item's own title; one that only names its Akte names it as the Akten page does."""
    named = akte is not None and i.title == akte.title
    return titles.inbox_item(
        i.kind, titles.akte(akte, lang) if akte and named else i.title, i.application, lang
    )


def _notice(i: InboxItem, project: Project | None, lang: str) -> Waiting:
    ref = i.ref or {}
    akte = (
        {"id": str(project.id), "title": titles.akte(project, lang)}
        if project is not None
        else None
    )
    entry = Waiting(
        "notice",
        str(i.id),
        _item_title(i, project, lang),
        # the overdue tasks stand one per line; every other text is a line or two
        i.summary if i.kind == "project_digest" else titles.clip(i.summary, SUMMARY),
        application=i.application,
        created_at=i.created_at,
        akte=akte,
        open={k: ref[k] for k in ("module", "props") if k in ref},
        card=i,
        group=WAITING if i.kind == "order_waiting" else NOTICE,  # an order's question back
    )
    return _in_akte(entry, project, lang) if _closed(i, project) else entry


async def open_things(
    db: AsyncSession,
    user_id: uuid.UUID,
    lang: str,
    kept: Sequence[InboxItem],
    akten: dict[str, Project],
    *,
    proposals: Any | None = None,
    fixes: Any | None = None,
) -> dict[str, list[Waiting]]:
    """Everything open, by group (``GROUPS``), the newest first in each. Never cut: a count of a
    cut list would be wrong. ``kept`` and ``akten`` are :func:`kept_items` and their Akten
    (:func:`item_akten`)."""
    found = [
        *await _proposals(db, proposals, user_id, lang, kept, akten),
        *await _messages(db, user_id, lang),
        *await _change_sets(db, user_id, lang),
        *await _fixes(db, fixes, user_id, lang),
        *await _memory(db, user_id, lang),
    ]
    found += await _reviews(db, user_id, lang, found)
    items = [i for i in kept if i.kind in NOTICES]
    told = await _asked_back(
        db, user_id, {i.source_ref for i in items if i.kind == "order_waiting" and i.source_ref}
    )
    found += [
        _notice(i, akten.get(_project_of(i) or ""), lang)
        for i in items
        if not (i.kind == "order_waiting" and i.source_ref in told)
    ]

    def newest(entry: Waiting) -> float:
        return entry.created_at.timestamp() if entry.created_at else 0.0

    found.sort(key=newest, reverse=True)
    return {group: [e for e in found if e.group == group] for group in GROUPS}


def done(kept: Sequence[InboxItem], akten: dict[str, Project], lang: str) -> list[dict[str, Any]]:
    """What ended and was not looked at yet, the newest first (``kept`` is in that order)."""

    def told(i: InboxItem) -> dict[str, Any]:
        akte = akten.get(_project_of(i) or "")
        if akte is None:
            return {"title": _item_title(i, None, lang)}
        name = titles.akte(akte, lang)
        ref = dict(i.ref or {})
        if isinstance(ref.get("akte"), dict):
            ref["akte"] = {**ref["akte"], "title": name}
        if _closed(i, akte):
            return {"title": name, "summary": "", "ref": ref}
        return {"title": _item_title(i, akte, lang), "ref": ref}

    return [
        {**item_view(i), **told(i)}
        for i in kept
        if i.kind not in NOTICES and i.kind not in DECIDED_AT_SOURCE and i.kind != LAB_FINDING
    ]


def reports(kept: Sequence[InboxItem]) -> list[dict[str, Any]]:
    """The findings of the machines' digests, one entry per topic (the finding's kind; ``other``
    for an item from before findings were kept). The same finding of several runs is one line that
    counts them. The web words topic and line from ``kind`` and ``params`` (#695)."""
    topics: dict[str, dict[str, Any]] = {}
    lines: dict[tuple[str, str, str], dict[str, Any]] = {}
    for i in kept:
        if i.kind != LAB_FINDING:
            continue
        found = [f for f in ((i.ref or {}).get("findings") or []) if isinstance(f, dict)]
        for f in found or [{"kind": "other", "text": i.title}]:
            kind, node, text = (str(f.get(k) or "") for k in ("kind", "node", "text"))
            topic = topics.setdefault(
                kind, {"topic": kind, "nodes": [], "items": [], "findings": []}
            )
            if str(i.id) not in topic["items"]:
                topic["items"].append(str(i.id))
            if node and node not in topic["nodes"]:
                topic["nodes"].append(node)
            key = (kind, node, str(f.get("fingerprint") or text))
            if key in lines:
                lines[key]["times"] += 1
                continue
            lines[key] = {
                "node": node,
                "text": text,
                "params": f.get("params") if isinstance(f.get("params"), dict) else {},
                "times": 1,
                "item": str(i.id),
                "at": i.created_at.isoformat() if i.created_at else None,
            }
            topic["findings"].append(lines[key])
    return list(topics.values())
