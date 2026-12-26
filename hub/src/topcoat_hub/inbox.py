"""The inbox (docs/PLATFORM.md, 3.7): what happened and wants to be read.

An item belongs to a person (D20) and to an application. Reading an item opens it and it leaves
the inbox; the thing it is about stays in its application. An **urgent** item needs an action or
attention and stays in the inbox until the matter is settled. There is nothing to file, pin or
mark (D111). The list comes in three groups (:func:`group_of`): what waits for a decision, what
went wrong, and results.

Most items are not pushed by the code that causes them. :func:`sync` looks at the places that
already hold such things (open questions of the memory, proposals waiting for a click, findings of
the second look, background tasks that ended) and makes one item per thing; an item whose thing is
settled is resolved. So nothing in those services had to learn about the inbox, and a missed event
is made good by the next look. Producers that have no place of their own (a hand-over, a trigger)
call :meth:`InboxStore.add`."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import String, and_, case, cast, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import task_titles, work_repo
from topcoat_hub.handover_akte import filed_in
from topcoat_hub.memory_store import MemoryStore
from topcoat_hub.models import (
    AgentTask,
    Conversation,
    Handover,
    InboxItem,
    IssueFix,
    Message,
    Order,
    Project,
    ProjectEvent,
    ProjectNode,
    TurnFiling,
)
from topcoat_hub.project_messages import RETRIED_KEY
from topcoat_hub.review_store import ReviewStore

DEFAULT_APPLICATION = "chat"
# the groups of the list, in the order they are shown (D111)
GROUPS = ("decide", "errors", "results")
# the end of a research a person started on its page (research_notice.py)
KIND_RESEARCH_DONE, KIND_RESEARCH_FAILED = "research_done", "research_failed"
# kinds that report something that went wrong; they are errors whether or not they are urgent
ERROR_KINDS = frozenset(
    # lab_finding: the lab digest's rules found something new (D133 stage 3)
    {
        "task_failed",
        "handover_failed",
        "review_error",
        "review_hint",
        "lab_finding",
        "order_failed",
        KIND_RESEARCH_FAILED,
    }
)
RECENT_TASKS = timedelta(days=14)
# the tasks a person started are told from here on (#1009): without it the first look would list
# every task of the two weeks before it at once
TASKS_TOLD_SINCE = datetime(2026, 12, 22, 20, 0, tzinfo=UTC)
TASKS_SHOWN = 60
BATCH_ORIGIN = "batch"  # a run of a task of an Akte (agent_service.ORIGIN_BATCH)
TASK_KINDS = ("task_failed", "task_done")
KIND_RESUMED = "tasks_resumed"  # tasks go on because a node came online (resume_stuck.py)
HANDOVER_KINDS = ("handover_result", "handover_failed")  # handover.py
KIND_DIGEST = "project_digest"  # the day's overdue tasks (project_tick.py)
KIND_SPOKEN = "voice_answer"  # an answer that came after the talk had ended (voice.py)
# a mistake the second look found is worth an item while it is fresh (2026-11-13: the inbox held
# 150 notes of the second look, most about answers of days ago)
RECENT_REVIEWS = timedelta(days=7)
# kinds that no longer make an item: their open items are read and settled on the next look. A
# note of the second look is shown at the answer; it asks nothing of the person.
RETIRED_KINDS = ("review_hint",)
# kinds whose item is resolved when the thing it is about is gone (most are urgent while it is
# open; a mistake of the second look is not urgent, but settles itself once it was seen)
AUTO_RESOLVED = (
    "memory_question",
    "proposal",
    "instruction_proposal",
    "review_error",
    "task_failed",
    # an order of an Akte that has a question back for the person: always told (D138), settled
    # once the order goes on
    "order_waiting",
)
# the kinds of an Akte's orders (D138 step 5): each item carries its Akte (ref["akte"]) and opens it
ORDER_KINDS = ("order_waiting", "order_done", "order_failed")


# the automatic work on an issue stopped and the person decides how it goes on: its drafts kept
# failing (issue_fixes.py), or it is a sub-task its large task could not go on with (vorhaben.py)
KIND_BLOCKED = "fix_blocked"

# kinds that stand for something with a click of its own (an answer, a card): only that decides them
DECIDED_AT_SOURCE = frozenset({"memory_question", "proposal", "instruction_proposal"})
# in an item's ``ref``: the person settled it, its source did not
SEEN = "seen_by_person"


@dataclass
class Candidate:
    kind: str
    source_type: str | None
    source_ref: str | None
    title: str
    summary: str = ""
    application: str = DEFAULT_APPLICATION
    urgent: bool = False
    ref: dict[str, Any] = field(default_factory=dict)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def item_view(i: InboxItem) -> dict[str, Any]:
    return {
        "id": str(i.id),
        "application": i.application,
        "kind": i.kind,
        "title": i.title,
        "summary": i.summary,
        "ref": i.ref or {},
        "urgent": i.urgent,
        "unresolved": i.urgent and i.resolved_at is None,
        "read": i.read_at is not None,
        "group": group_of(i),
        "created_at": _iso(i.created_at),
        "read_at": _iso(i.read_at),
        "resolved_at": _iso(i.resolved_at),
    }


def _holds(i: InboxItem) -> bool:
    """An urgent item that is not resolved stays in the inbox although it was read."""
    return i.urgent and i.resolved_at is None


def group_of(i: InboxItem) -> str:
    """Where an item stands in the list: an error, else a decision while it waits for one, else a
    result."""
    if i.kind in ERROR_KINDS:
        return "errors"
    return "decide" if _holds(i) else "results"


class InboxStore:
    """Everything the inbox keeps, scoped to one person."""

    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db, self.user_id = db, user_id

    def _mine(self) -> Any:
        return InboxItem.user_id == self.user_id

    async def get(self, item_id: uuid.UUID) -> InboxItem | None:
        return await self.db.scalar(select(InboxItem).where(self._mine(), InboxItem.id == item_id))

    async def add(self, c: Candidate) -> tuple[InboxItem, bool]:
        """One item per source: the item that exists is refreshed (while it is unread), a new one is
        made otherwise. Returns the item and whether it is new."""
        found = None
        if c.source_type is not None and c.source_ref is not None:
            found = await self.db.scalar(
                select(InboxItem).where(
                    self._mine(),
                    InboxItem.kind == c.kind,
                    InboxItem.source_type == c.source_type,
                    InboxItem.source_ref == c.source_ref,
                )
            )
        if found is not None:
            if found.read_at is None:
                found.title, found.summary = c.title[:200], c.summary[:600]
            if c.urgent and found.resolved_at is not None and not (found.ref or {}).get(SEEN):
                found.resolved_at = None  # the thing is open again
                found.read_at = None
            return found, False
        item = InboxItem(
            user_id=self.user_id,
            application=c.application,
            kind=c.kind,
            source_type=c.source_type,
            source_ref=c.source_ref,
            title=c.title[:200],
            summary=c.summary[:600],
            ref=c.ref,
            urgent=c.urgent,
        )
        self.db.add(item)
        await self.db.flush()
        return item, True

    async def _stopped(self, node_id: str | None = None) -> list[InboxItem]:
        """The notices of stopped issues (:data:`KIND_BLOCKED`; only of ``node_id`` when given),
        the settled ones too, newest first."""
        where = [self._mine(), InboxItem.kind == KIND_BLOCKED]
        if node_id is not None:
            where.append(InboxItem.ref["node_id"].astext == node_id)
        rows = await self.db.scalars(
            select(InboxItem).where(*where).order_by(InboxItem.created_at.desc(), InboxItem.id)
        )
        return list(rows)

    async def tell_stopped(self, c: Candidate) -> InboxItem:
        """The automatic work on the issue ``c.ref["node_id"]`` stopped (:data:`KIND_BLOCKED`): one
        open notice per issue. The notices of its earlier stops are settled and a new one is made,
        never the old one rewritten: a card that stands open still shows the earlier stop, and its
        "seen" must not settle a stop the person has not read."""
        await _one_look(self.db, self.user_id)
        for old in await self._stopped(str(c.ref["node_id"])):
            self._resolve(old, handled_elsewhere=True)
            if (old.source_type, old.source_ref) == (c.source_type, c.source_ref):
                old.source_ref = None  # a sub-task blocked once more: the new notice has its place
        await self.db.flush()
        return (await self.add(c))[0]

    async def settle_stopped(self) -> int:
        """Settle the notices of issues that moved on: closed or in the trash, a newer draft than
        the failed one, the draft discarded by the person, a sub-task that is no longer blocked.
        Of several notices of one issue (from before there was one per issue) only the newest can
        stay, and none when the person has read that one."""
        n = 0
        told: set[uuid.UUID] = set()
        for item in await self._stopped():
            try:
                node_id = uuid.UUID(str((item.ref or {}).get("node_id")))
            except ValueError:
                continue  # about no issue: it stays until it is read
            is_open = item.resolved_at is None and (item.read_at is None or item.urgent)
            if is_open and (node_id in told or not await self._still_stopped(item, node_id)):
                self._resolve(item, handled_elsewhere=True)
                n += 1
            told.add(node_id)
        return n

    async def _still_stopped(self, item: InboxItem, node_id: uuid.UUID) -> bool:
        node = await self.db.get(ProjectNode, node_id)
        if node is None or node.user_id != self.user_id or node.trashed_at is not None:
            return False
        if node.status in ("done", "dropped"):
            return False
        if item.source_type == "large_task":
            return node.status == "blocked"
        drafts = await self.db.execute(
            # not the whole code of each
            select(IssueFix.id, IssueFix.state, IssueFix.error, IssueFix.tests)
            .where(IssueFix.user_id == self.user_id, IssueFix.issue_id == node_id)
            .order_by(IssueFix.created_at.desc())
        )
        for fix_id, state, error, tests in drafts:
            # one the hub set aside unapplied, for a newer one, says nothing (as in next_draft)
            if state != "discarded" or error or work_repo.tested(tests):
                # a newer draft that failed, too, is not this stop: the hub is at the next one, or
                # it stops again and says so
                return bool(state == "failed" and str(fix_id) == item.source_ref)
        return False

    async def listing(self, application: str | None = None, limit: int = 200) -> list[InboxItem]:
        """The inbox: unread items and urgent ones that are not settled, in their groups
        (:data:`GROUPS`), the newest first within a group."""
        where = [
            self._mine(),
            or_(
                InboxItem.read_at.is_(None),
                and_(InboxItem.urgent.is_(True), InboxItem.resolved_at.is_(None)),
            ),
        ]
        if application:
            where.append(InboxItem.application == application)
        # the groups are ordered in SQL, before the limit: an old item that waits for a decision
        # must not drop out behind many newer results (the same rule as group_of)
        group = case(
            (InboxItem.kind.in_(sorted(ERROR_KINDS)), GROUPS.index("errors")),
            (
                and_(InboxItem.urgent.is_(True), InboxItem.resolved_at.is_(None)),
                GROUPS.index("decide"),
            ),
            else_=GROUPS.index("results"),
        )
        rows = await self.db.scalars(
            select(InboxItem)
            .where(*where)
            .order_by(group, InboxItem.created_at.desc())
            .limit(limit)
        )
        return list(rows.all())

    async def open_items(self) -> list[InboxItem]:
        """Every item that is unread or waits for the person and is not settled, the newest first;
        not cut to a page (the Overview counts what it lists, #946)."""
        rows = await self.db.scalars(
            select(InboxItem)
            .where(
                self._mine(),
                # one settled before "settled means read" (see ``resolve``) is still unread
                InboxItem.resolved_at.is_(None),
                or_(InboxItem.read_at.is_(None), InboxItem.urgent.is_(True)),
            )
            .order_by(InboxItem.created_at.desc(), InboxItem.id)
        )
        return list(rows)

    async def counts(self) -> dict[str, Any]:
        rows = await self.db.execute(
            select(InboxItem.application, func.count())
            .where(self._mine(), InboxItem.read_at.is_(None))
            .group_by(InboxItem.application)
        )
        per_app = {app: n for app, n in rows}
        urgent = await self.db.scalar(
            select(func.count()).where(
                self._mine(), InboxItem.urgent.is_(True), InboxItem.resolved_at.is_(None)
            )
        )
        return {"unread": sum(per_app.values()), "urgent": urgent or 0, "applications": per_app}

    async def open(self, item_id: uuid.UUID) -> InboxItem | None:
        """Read it: it leaves the inbox unless it is urgent and not settled."""
        item = await self.get(item_id)
        if item is None:
            return None
        if item.read_at is None:
            item.read_at = _now()
        return item

    async def resolve(self, item_id: uuid.UUID) -> InboxItem | None:
        item = await self.get(item_id)
        if item is None:
            return None
        self._resolve(item)
        # settled means read; and "seen" is said once: a failure whose source still stands (the
        # failed task stays a failed task) must not come back with the next look (#946). A question
        # or a proposal does come back: it still waits for its own click
        item.read_at = item.read_at or item.resolved_at
        if item.kind not in DECIDED_AT_SOURCE:
            item.ref = {**(item.ref or {}), SEEN: True}
        return item

    @staticmethod
    def _resolve(item: InboxItem, handled_elsewhere: bool = False) -> None:
        """Settled. An item whose matter was settled somewhere else (the question answered on the
        memory page) counts as read, too."""
        now = _now()
        if item.resolved_at is None:
            item.resolved_at = now
        if handled_elsewhere and item.read_at is None:
            item.read_at = now

    async def delete(self, item_id: uuid.UUID) -> bool:
        result = await self.db.execute(
            delete(InboxItem).where(self._mine(), InboxItem.id == item_id)
        )
        return bool(result.rowcount)

    async def read_all(self, application: str | None = None) -> int:
        """Mark every unread item read, except what still waits for an action (an urgent item not
        yet settled). Returns how many were read."""
        where = [self._mine(), InboxItem.read_at.is_(None)]
        if application:
            where.append(InboxItem.application == application)
        n = 0
        now = _now()
        for item in await self.db.scalars(select(InboxItem).where(*where)):
            if _holds(item):
                continue
            item.read_at = now
            n += 1
        return n

    async def retire(self, kinds: Sequence[str]) -> int:
        """Put away the open items of kinds that make no item any more (read and settled)."""
        n = 0
        rows = await self.db.scalars(
            select(InboxItem).where(
                self._mine(),
                InboxItem.kind.in_(list(kinds)),
                or_(InboxItem.read_at.is_(None), InboxItem.resolved_at.is_(None)),
            )
        )
        for item in rows:
            self._resolve(item, handled_elsewhere=True)
            n += 1
        return n

    async def settle(self, kind: str, live: set[str]) -> int:
        """Resolve the open items of ``kind`` whose source is no longer in ``live``. An item the
        person settled forgets that when its source is gone: the same source failing again later
        (a task that was run once more) is news."""
        rows = await self.db.scalars(
            select(InboxItem).where(
                self._mine(),
                InboxItem.kind == kind,
                InboxItem.resolved_at.is_(None),
            )
        )
        n = 0
        for item in rows:
            if item.source_ref not in live:
                self._resolve(item, handled_elsewhere=True)
                n += 1
        seen = await self.db.scalars(
            select(InboxItem).where(
                self._mine(), InboxItem.kind == kind, InboxItem.ref[SEEN].as_boolean().is_(True)
            )
        )
        for item in seen:
            if item.source_ref not in live:
                item.ref = {k: v for k, v in item.ref.items() if k != SEEN}
        return n


# --- looking at the sources -------------------------------------------------------------------


async def _applications(
    db: AsyncSession, user_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Conversation.id, Conversation.application).where(
            Conversation.user_id == user_id, Conversation.id.in_(ids)
        )
    )
    return {cid: app or DEFAULT_APPLICATION for cid, app in rows}


def _unconfirmed_note(origin: str, context: dict[str, Any]) -> str:
    """#945: a question about a stale assumption shows the note it asks about."""
    candidates = context.get("candidates") or []
    if origin != "unconfirmed" or not candidates:
        return ""
    return str(candidates[0].get("text") or "")


async def sources(
    db: AsyncSession, user_id: uuid.UUID, proposals: Any | None
) -> dict[str, list[Candidate]]:
    """What is open or recent in the places the inbox looks at, by kind."""
    out: dict[str, list[Candidate]] = {k: [] for k in AUTO_RESOLVED}
    out["task_done"] = []

    for q in await MemoryStore(db, user_id).questions("open"):
        context = q.context or {}
        out["memory_question"].append(
            Candidate(
                "memory_question",
                "memory_question",
                str(q.id),
                q.topic or "Question",
                str(context.get("question") or _unconfirmed_note(q.origin, context)),
                urgent=True,
                ref={"module": "page.memory"},
            )
        )

    for p in await MemoryStore(db, user_id).proposals("proposed"):
        out["instruction_proposal"].append(
            Candidate(
                "instruction_proposal",
                "memory_proposal",
                str(p.id),
                (p.text or p.action or "Proposal")[:120],
                p.reason or "",
                urgent=True,
                ref={"module": "page.instructions"},
            )
        )

    if proposals is not None:
        for p in await proposals.pending_in(db, user_id):
            out["proposal"].append(
                Candidate(
                    "proposal",
                    "agent_proposal",
                    p["id"],
                    f"{p.get('capability') or 'Action'} @ {p.get('node') or '?'}",
                    p.get("effect") or p.get("reason") or "",
                    application="admin",
                    urgent=True,
                    ref={"module": "page.tasks", "props": {"id": p.get("task_id") or ""}},
                )
            )

    reviews = list(await ReviewStore(db, user_id).unseen())
    task_rows = await _own_tasks(db, user_id)
    apps = await _applications(
        db,
        user_id,
        {r.conversation_id for r in reviews}
        | {t.conversation_id for t in task_rows if t.conversation_id},
    )
    filed = await _filed_in(db, user_id, {r.message_id for r in reviews})
    fresh = _now() - RECENT_REVIEWS
    for r in reviews:
        # only a fresh mistake makes an item; a note is shown at the answer (RETIRED_KINDS)
        if r.verdict != "error" or (r.created_at is not None and r.created_at < fresh):
            continue
        finding = (r.findings or [{}])[0] if r.findings else {}
        claim = str(finding.get("claim") or "")
        if r.message_id in filed:
            akte = filed[r.message_id]
            if akte is None or akte.confidential:  # told by the Akte's title only (D65)
                claim = akte.title if akte is not None else ""
        c = Candidate(
            "review_error",
            "chat_review",
            str(r.id),
            "A second look found a mistake",
            claim[:300],
            application=apps.get(r.conversation_id, DEFAULT_APPLICATION),
            urgent=False,
            ref={"module": "page.chat", "props": {"id": str(r.conversation_id)}},
        )
        out.setdefault(c.kind, []).append(c)
    places, akten = await _task_akten(db, user_id, task_rows)
    for t in task_rows:
        failed = t.status == "failed"
        ref: dict[str, Any] = {"module": "page.tasks", "props": {"id": str(t.id)}}
        title, text = t.title or "Task", (t.error if failed else t.summary) or ""
        if t.id in places:
            akte = akten.get(places[t.id])
            if akte is None:
                continue  # deleted for good
            ref["akte"] = {"id": str(akte.id), "title": akte.title}
            if akte.confidential:  # told by the Akte's title only (D65)
                title, text = akte.title, ""
        c = Candidate(
            "task_failed" if failed else "task_done",
            "agent_task",
            str(t.id),
            title,
            text,
            application=apps.get(t.conversation_id, "admin") if t.conversation_id else "admin",
            urgent=failed,
            ref=ref,
        )
        out[c.kind].append(c)
    out.update(await _akte_orders(db, user_id))
    return out


async def _own_tasks(db: AsyncSession, user_id: uuid.UUID) -> list[AgentTask]:
    """The ended tasks nothing else tells of (#1009): the person started them, or a chat handed them
    to the queue (origin ``tasks``; a check of an answer, a step of a program and the hub's own
    work have other origins, and a canceled task is neither done nor failed). Left out is what is
    told where it belongs: a task of an Akte's node or message, a hand-over."""
    rows = (
        await db.scalars(
            select(AgentTask)
            .where(
                AgentTask.user_id == user_id,
                AgentTask.origin == "tasks",
                AgentTask.parent_id.is_(None),
                AgentTask.status.in_(("done", "failed")),
                AgentTask.finished_at >= max(_now() - RECENT_TASKS, TASKS_TOLD_SINCE),
                ~exists().where(ProjectNode.task_id == AgentTask.id),
                ~exists().where(Handover.task_id == AgentTask.id),
            )
            .order_by(AgentTask.finished_at.desc(), AgentTask.id)
        )
    ).all()
    if not rows:
        return []
    # a node names its last try only: the ones before it stand in the Akte's lines (a run) or in
    # the message's own record (an order that was started again)
    ids = [str(t.id) for t in rows]
    task_of_line = ProjectEvent.payload["task_id"].astext
    earlier = set(
        await db.scalars(
            select(task_of_line).where(ProjectEvent.user_id == user_id, task_of_line.in_(ids))
        )
    )
    for retried in await db.scalars(
        select(ProjectNode.stats[RETRIED_KEY]).where(
            ProjectNode.user_id == user_id, ProjectNode.stats.has_key(RETRIED_KEY)
        )
    ):
        earlier |= {retried.get("auto"), *retried.get("manual", [])}
    # the hub's own header says it as well, and still does when the node and its lines were deleted
    # for good: what an Akte's order did must not come back then
    own = [t for t in rows if str(t.id) not in earlier and not task_titles.is_request(t.prompt)]
    # the failed ones first: one must not drop out behind many newer results, or its item would be
    # settled unread (as in _akte_orders)
    own.sort(key=lambda t: t.status != "failed")
    return own[:TASKS_SHOWN]


async def _filed_in(
    db: AsyncSession, user_id: uuid.UUID, message_ids: set[int]
) -> dict[int, Project | None]:
    """The Akte each of these answers is filed in, for the filed ones; None for one that was
    deleted for good."""
    if not message_ids:
        return {}
    rows = await db.execute(
        select(TurnFiling.message_id, Project)
        .outerjoin(Project, and_(Project.id == TurnFiling.project_id, Project.user_id == user_id))
        .where(
            TurnFiling.user_id == user_id,
            TurnFiling.state == "filed",
            TurnFiling.message_id.in_(message_ids),
        )
    )
    return {message: akte for message, akte in rows.all()}


def _run_akte(task: AgentTask) -> uuid.UUID | None:
    """The Akte a run was started on (``agent_service.start``, ``project_scope``)."""
    try:
        return uuid.UUID(str((task.scope or {}).get("project")))
    except ValueError:
        return None


async def _task_akten(
    db: AsyncSession, user_id: uuid.UUID, tasks: Sequence[AgentTask]
) -> tuple[dict[uuid.UUID, uuid.UUID | None], dict[uuid.UUID | None, Project]]:
    """The Akte each task belongs to, for those that belong to one, and these Akten by id: the one
    whose page a run was started on, or the one the turn is filed in that handed the task to the
    queue. An Akte that was deleted for good is missing among the Akten."""
    places: dict[uuid.UUID, uuid.UUID | None] = {
        t.id: akte for t in tasks if (akte := _run_akte(t)) is not None
    }
    chats = {t.id: t.conversation_id for t in tasks if t.id not in places}
    if of_chat := {c for c in chats.values() if c is not None}:
        filed = await db.execute(
            select(Message.agent_task_id, TurnFiling.project_id)
            .join(TurnFiling, TurnFiling.message_id == Message.id)
            .outerjoin(Project, Project.id == TurnFiling.project_id)
            .where(
                Message.user_id == user_id,
                Message.conversation_id.in_(of_chat),
                Message.agent_task_id.in_(list(chats)),
                TurnFiling.user_id == user_id,
                TurnFiling.state == "filed",
            )
            # a task of two turns: the confidential Akte counts, one deleted for good only alone
            .order_by(Project.confidential.asc().nulls_first())
        )
        # no project any more: the filing outlives an Akte that was deleted for good
        places |= {task: akte for task, akte in filed if task is not None}
    if left := [str(t) for t, chat in chats.items() if chat is None]:
        # the filing goes with a deleted chat: what the item already names still holds
        kept = await db.execute(
            select(InboxItem.source_ref, InboxItem.ref["akte"]["id"].astext).where(
                InboxItem.user_id == user_id,
                InboxItem.source_type == "agent_task",
                InboxItem.source_ref.in_(left),
                InboxItem.ref.has_key("akte"),
            )
        )
        places |= {uuid.UUID(task): uuid.UUID(akte) for task, akte in kept if task and akte}
    ids = {akte for akte in places.values() if akte is not None}
    if not ids:
        return places, {}
    rows = await db.scalars(select(Project).where(Project.user_id == user_id, Project.id.in_(ids)))
    return places, {p.id: p for p in rows}


async def akten_of(
    db: AsyncSession, user_id: uuid.UUID, tasks: Sequence[AgentTask]
) -> dict[uuid.UUID, Project]:
    """The Akte each task belongs to, whatever ties them: a node or message of the Akte, the page a
    run was started on, or the turn that handed the task on (:func:`_task_akten`). An earlier try
    belongs where its node or message lies, a check where its coordinator does. Of several Akten a
    confidential one counts."""
    known = {t.id: t for t in tasks}
    if above := {t.parent_id for t in tasks if t.parent_id is not None} - known.keys():
        parents = await db.scalars(
            select(AgentTask).where(AgentTask.user_id == user_id, AgentTask.id.in_(above))
        )
        known |= {t.id: t for t in parents}
    if not known:
        return {}
    places, akten = await _task_akten(db, user_id, list(known.values()))
    found = {task: akten[akte] for task, akte in places.items() if akte in akten}
    nodes = await db.execute(
        select(ProjectNode.task_id, Project)
        .join(Project, Project.id == ProjectNode.project_id)
        .where(
            ProjectNode.user_id == user_id,
            Project.user_id == user_id,
            ProjectNode.task_id.in_(list(known)),
        )
        .order_by(Project.confidential)
    )
    for task, akte in nodes.all():
        if task is not None and (akte.confidential or not _is_confidential(found.get(task))):
            found[task] = akte
    found |= await _earlier_tries(db, user_id, [t for t in known.values() if t.id not in found])
    out = {}
    for t in tasks:
        own, above_it = found.get(t.id), found.get(t.parent_id) if t.parent_id else None
        told = above_it if own is None or _is_confidential(above_it) else own
        if told is not None:
            out[t.id] = told
    return out


async def _earlier_tries(
    db: AsyncSession, user_id: uuid.UUID, tasks: Sequence[AgentTask]
) -> dict[uuid.UUID, Project]:
    """The Akte of tasks whose node or message was started again: it names its last try only. A run
    before it stands in the Akte's lines, an order's in the message's own record."""
    found: dict[uuid.UUID, Project] = {}
    if runs := [str(t.id) for t in tasks if t.origin == BATCH_ORIGIN]:
        task_of_line = ProjectEvent.payload["task_id"].astext
        lines = await db.execute(
            select(task_of_line, Project)
            .outerjoin(ProjectNode, ProjectNode.id == ProjectEvent.node_id)
            # a node that moved: the Akte it lies in now
            .join(
                Project,
                Project.id == func.coalesce(ProjectNode.project_id, ProjectEvent.project_id),
            )
            .where(
                ProjectEvent.user_id == user_id,
                Project.user_id == user_id,
                task_of_line.in_(runs),
            )
            .order_by(Project.confidential)
        )
        found |= {uuid.UUID(task): akte for task, akte in lines.all()}
    if orders := {str(t.id): t.id for t in tasks if task_titles.is_request(t.prompt)}:
        retried = await db.execute(
            select(ProjectNode.stats[RETRIED_KEY], Project)
            .join(Project, Project.id == ProjectNode.project_id)
            .where(
                ProjectNode.user_id == user_id,
                Project.user_id == user_id,
                ProjectNode.stats.has_key(RETRIED_KEY),
            )
        )
        for tries, akte in retried.all():
            for task in (tries.get("auto"), *tries.get("manual", [])):
                if task in orders:
                    found[orders[task]] = akte
    return found


def _is_confidential(akte: Project | None) -> bool:
    return akte is not None and akte.confidential


async def _refresh_task_items(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Keep the open items of ended tasks in step with their Akte: a turn that is filed (or filed
    elsewhere) after its task ended, an Akte that is made confidential, renamed or deleted for good
    later. ``add`` renews neither where an item belongs nor one that was read. True when an item
    changed."""
    items = {
        uuid.UUID(i.source_ref): i
        for i in await db.scalars(
            select(InboxItem).where(
                InboxItem.user_id == user_id,
                InboxItem.kind.in_(TASK_KINDS),
                InboxItem.source_type == "agent_task",
                InboxItem.source_ref.is_not(None),
                InboxItem.resolved_at.is_(None),
                or_(InboxItem.read_at.is_(None), InboxItem.urgent.is_(True)),
            )
        )
        if i.source_ref
    }
    if not items:
        return False
    tasks = await db.scalars(
        select(AgentTask).where(AgentTask.user_id == user_id, AgentTask.id.in_(list(items)))
    )
    places, akten = await _task_akten(db, user_id, tasks.all())
    changed = False
    for task_id, item in items.items():
        title, summary = item.title, item.summary
        ref = {k: v for k, v in (item.ref or {}).items() if k != "akte"}
        if task_id in places:
            akte = akten.get(places[task_id])
            if akte is None:
                InboxStore._resolve(item, handled_elsewhere=True)
                changed = True
                continue
            ref["akte"] = {"id": str(akte.id), "title": akte.title}
            if akte.confidential:
                title, summary = akte.title[:200], ""
        if (item.title, item.summary, item.ref) != (title, summary, ref):
            item.title, item.summary, item.ref = title, summary, ref
            changed = True
    return changed


async def resumed_tasks(
    db: AsyncSession,
    user_id: uuid.UUID,
    tasks: Sequence[AgentTask],
    before: Mapping[str, Mapping[str, str]],
) -> list[dict[str, str]]:
    """What a note about continued tasks says of each (``ref["tasks"]``): its title, or the Akte's
    title only when that is confidential (D65), and the id of its Akte. ``before`` is what the note
    says now, by task id. A title that gave way comes back only when the same Akte is open again:
    once that Akte is deleted for good, nothing says any more that the task belonged to it."""
    akten = await akten_of(db, user_id, tasks)
    # the filing goes with a deleted chat: the Akte the note already names still holds
    left = {
        t.id: uuid.UUID(named)
        for t in tasks
        if t.id not in akten
        and t.conversation_id is None
        and (named := before.get(str(t.id), {}).get("akte"))
    }
    if left:
        rows = await db.scalars(
            select(Project).where(Project.user_id == user_id, Project.id.in_(left.values()))
        )
        named_akten = {p.id: p for p in rows}
        akten |= {task: named_akten[akte] for task, akte in left.items() if akte in named_akten}
    out = []
    for t in tasks:
        said, akte = before.get(str(t.id), {}), akten.get(t.id)
        title = t.title or t.prompt[:60]
        if akte is not None and akte.confidential:
            title = akte.title
        elif said and (akte is None or said.get("akte") != str(akte.id)):
            title = said["title"]
        out.append({"id": str(t.id), "title": title, **({"akte": str(akte.id)} if akte else {})})
    return out


def resumed_summary(tasks: Sequence[dict[str, str]]) -> str:
    return "; ".join(t["title"] for t in tasks)[:500]


async def _unread(
    db: AsyncSession, user_id: uuid.UUID, kind: str, key: str | None = None
) -> list[InboxItem]:
    """The unread items of ``kind`` (whose ``ref`` has ``key``)."""
    where = [
        InboxItem.user_id == user_id,
        InboxItem.kind == kind,
        InboxItem.read_at.is_(None),
        InboxItem.resolved_at.is_(None),
    ]
    if key is not None:
        where.append(InboxItem.ref.has_key(key))
    return list(await db.scalars(select(InboxItem).where(*where)))


async def _refresh_resumed_items(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Keep the notes about continued tasks in step with their Akten (:func:`resumed_tasks`). A
    task that was deleted keeps its line. True when an item changed."""
    items = await _unread(db, user_id, KIND_RESUMED, "tasks")
    if not items:
        return False
    ids = {uuid.UUID(t["id"]) for i in items for t in i.ref["tasks"]}
    rows = await db.scalars(
        select(AgentTask).where(AgentTask.user_id == user_id, AgentTask.id.in_(ids))
    )
    tasks = {str(t.id): t for t in rows}
    changed = False
    for item in items:
        before = {t["id"]: t for t in item.ref["tasks"]}
        there = [tasks[i] for i in before if i in tasks]
        now = {t["id"]: t for t in await resumed_tasks(db, user_id, there, before)}
        listed = [now.get(i, said) for i, said in before.items()]
        if listed != item.ref["tasks"]:
            item.ref = {**item.ref, "tasks": listed}
            item.summary = resumed_summary(listed)
            changed = True
    return changed


async def _refresh_spoken_items(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Name the Akte the turn of a late spoken answer is filed in (``ref["akte"]``): who lists the
    items tells one of a confidential Akte by its title only. An answer whose Akte was deleted for
    good is settled; one whose chat was deleted keeps its Akte. True when an item changed."""
    items = {i.ref["message_id"]: i for i in await _unread(db, user_id, KIND_SPOKEN, "message_id")}
    if not items:
        return False
    there = await db.scalars(
        select(Message.id).where(Message.user_id == user_id, Message.id.in_(list(items)))
    )
    filed = await _filed_in(db, user_id, set(items))
    changed = False
    for message_id in there.all():
        item = items[message_id]
        ref = {k: v for k, v in item.ref.items() if k != "akte"}
        if message_id in filed:
            akte = filed[message_id]
            if akte is None:
                InboxStore._resolve(item, handled_elsewhere=True)
                changed = True
                continue
            ref["akte"] = {"id": str(akte.id), "title": akte.title}
        if item.ref != ref:
            item.ref = ref
            changed = True
    return changed


async def overdue_digest(
    db: AsyncSession, user_id: uuid.UUID, tasks: Sequence[dict[str, str]], more: int
) -> tuple[str, str] | None:
    """Title and text of a digest of overdue tasks (``ref["overdue"]``: the task and the day it was
    due), one line per task and how many ``more`` there were. A task of a confidential Akte is told
    by its number (D65, D138). One that was deleted, or whose Akte was, is left out; None when
    nothing is left."""
    rows = await db.execute(
        select(ProjectNode, Project)
        .join(Project, Project.id == ProjectNode.project_id)
        .where(
            ProjectNode.user_id == user_id,
            Project.user_id == user_id,
            ProjectNode.id.in_([uuid.UUID(t["node"]) for t in tasks]),
            ProjectNode.trashed_at.is_(None),
            Project.trashed_at.is_(None),
        )
    )
    found = {str(node.id): (node, akte) for node, akte in rows.all()}
    lines = []
    for t in tasks:
        if t["node"] not in found:
            continue
        node, akte = found[t["node"]]
        name = f"{akte.title} {node.number}"
        name = name if akte.confidential else f"{name}: {node.title}"
        lines.append(f"{name} (due {t['due']})")
    count = len(lines) + more
    if not count:
        return None
    if more:
        lines.append(f"… and {more} more")
    title = f"{count} overdue task{'s' if count != 1 else ''}"
    return title, "\n".join(lines)[:600]


async def _refresh_digest_items(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Keep the digests of overdue tasks in step with the Akten of their tasks
    (:func:`overdue_digest`). One that does not name its tasks (from before digests did) cannot
    follow them: it is settled, the next day's says what is still overdue. True when an item
    changed."""
    changed = False
    for item in await _unread(db, user_id, KIND_DIGEST):
        ref, told = item.ref or {}, None
        if "overdue" in ref:
            told = await overdue_digest(db, user_id, ref["overdue"], ref.get("more", 0))
        if told is None:
            InboxStore._resolve(item, handled_elsewhere=True)
            changed = True
        elif told != (item.title, item.summary):
            item.title, item.summary = told
            changed = True
    return changed


async def _filed_nowhere(
    db: AsyncSession, user_id: uuid.UUID, tasks: Sequence[AgentTask]
) -> set[uuid.UUID]:
    """The tasks whose turn (a check's: its coordinator's) has a filing that names no Akte."""
    turn_of = {t.id: t.parent_id or t.id for t in tasks}
    rows = await db.scalars(
        select(Message.agent_task_id)
        .join(TurnFiling, TurnFiling.message_id == Message.id)
        .where(
            Message.user_id == user_id,
            Message.agent_task_id.in_({*turn_of, *turn_of.values()}),
            TurnFiling.user_id == user_id,
            TurnFiling.state != "filed",
        )
    )
    outside = set(rows)
    return {task for task, above in turn_of.items() if task in outside or above in outside}


async def _refresh_proposal_items(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Name the Akte the task of a waiting proposal belongs to (``ref["akte"]``), also when the
    item was read. True when an item changed."""
    rows = await db.scalars(
        select(InboxItem).where(
            InboxItem.user_id == user_id,
            InboxItem.kind == "proposal",
            InboxItem.resolved_at.is_(None),
        )
    )
    asked = [(i, t) for i in rows if (t := ((i.ref or {}).get("props") or {}).get("id"))]
    if not asked:
        return False
    tasks = {
        str(t.id): t
        for t in await db.scalars(
            select(AgentTask).where(
                AgentTask.user_id == user_id, AgentTask.id.in_({uuid.UUID(t) for _, t in asked})
            )
        )
    }
    akten = await akten_of(db, user_id, list(tasks.values()))
    named = {uuid.UUID(i.ref["akte"]["id"]) for i, _ in asked if "akte" in i.ref}
    there = await db.scalars(
        select(Project.id).where(Project.user_id == user_id, Project.id.in_(named))
    )
    still = {str(akte) for akte in there}
    outside = await _filed_nowhere(db, user_id, list(tasks.values())) if named else set()
    changed = False
    for item, task_id in asked:
        task = tasks.get(task_id)
        akte = akten.get(task.id) if task is not None else None
        ref = {k: v for k, v in item.ref.items() if k != "akte"}
        if akte is not None:
            ref["akte"] = {"id": str(akte.id), "title": akte.title}
        elif "akte" in item.ref and (
            task is None or task.id not in outside or item.ref["akte"]["id"] not in still
        ):
            # the chat, the message, the node or the Akte that tied them was deleted: what is
            # named holds. Only a turn that was taken out of its Akte takes the name away
            continue
        if item.ref != ref:
            item.ref = ref
            changed = True
    return changed


async def _refresh_handover_items(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Name the Akte a hand-over that ended belongs to (:func:`handover_akte.filed_in`):
    ``ref["akte"]``, and in ``ref["filed"]`` the answer whose filing says so. When that answer was
    deleted, or its chat, what is named holds. One whose Akte was deleted for good is settled. True
    when an item changed."""
    rows = await db.execute(
        select(InboxItem, Handover)
        .join(Handover, cast(Handover.id, String) == InboxItem.source_ref)
        .where(
            InboxItem.user_id == user_id,
            Handover.user_id == user_id,
            InboxItem.kind.in_(HANDOVER_KINDS),
            InboxItem.source_type == "handover",
            InboxItem.resolved_at.is_(None),
            or_(InboxItem.read_at.is_(None), InboxItem.urgent.is_(True)),
        )
    )
    changed = False
    for item, handover in rows.all():
        filed = await filed_in(db, handover)
        akte, by = (filed.akte, filed.message_id) if filed else (None, None)
        gone = filed is not None and akte is None
        if "akte" in item.ref:
            named = await db.scalar(
                select(Project).where(
                    Project.user_id == user_id, Project.id == uuid.UUID(item.ref["akte"]["id"])
                )
            )
            said_by = item.ref["filed"]
            stands = await db.scalar(
                select(TurnFiling.id).where(
                    TurnFiling.user_id == user_id, TurnFiling.message_id == said_by
                )
            )
            gone = named is None
            if stands is None and not _is_confidential(akte):
                akte, by = named, said_by
        if gone:
            InboxStore._resolve(item, handled_elsewhere=True)
            changed = True
            continue
        ref = {k: v for k, v in item.ref.items() if k not in ("akte", "filed")}
        if akte is not None:
            ref |= {"akte": {"id": str(akte.id), "title": akte.title}, "filed": by}
        if item.ref != ref:
            item.ref = ref
            changed = True
    return changed


def _akte_ref(akte: Project) -> dict[str, Any]:
    """Where an item about an Akte leads: the Akte's page, and the Akte it belongs to (D111 as
    D138 amends it: inbox items carry their Akte)."""
    return {
        "module": "page.project",
        "props": {"project": str(akte.id)},
        "akte": {"id": str(akte.id), "title": akte.title},
    }


async def _akte_orders(db: AsyncSession, user_id: uuid.UUID) -> dict[str, list[Candidate]]:
    """The orders of the person's Akten that the inbox tells (D138): one that waits for the person
    always, a finished or failed one while it is fresh and unless the Akte's report switch is off.
    An order of a confidential Akte is told by the Akte's title only, never by its topic or result
    (D65 as D138 amends it)."""
    out: dict[str, list[Candidate]] = {k: [] for k in ORDER_KINDS}
    rows = await db.execute(
        select(Order, Project)
        .join(Project, Project.id == Order.project_id)
        .where(
            Order.user_id == user_id,
            Project.user_id == user_id,
            Project.trashed_at.is_(None),
            or_(
                Order.status == "waiting",
                and_(
                    Order.status.in_(("done", "failed")),
                    Order.updated_at >= _now() - RECENT_TASKS,
                    Project.report_orders.is_(True),
                ),
            ),
        )
        # the waiting ones first: one must not drop out behind many newer results, or its item
        # would be settled while it still waits (and come back with the next look)
        .order_by((Order.status == "waiting").desc(), Order.updated_at.desc())
        .limit(60)
    )
    for order, akte in rows.all():
        kind = {"waiting": "order_waiting", "failed": "order_failed"}.get(
            order.status, "order_done"
        )
        out[kind].append(
            Candidate(
                kind,
                "order",
                str(order.id),
                _order_title(order, akte),
                "",
                urgent=kind == "order_waiting",
                ref=_akte_ref(akte),
            )
        )
    return out


def _order_title(order: Order, akte: Project) -> str:
    return akte.title if akte.confidential else (order.topic or akte.title)


async def _refresh_order_items(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Keep the open items of an Akte's orders in step with their Akte: an Akte made confidential
    after its item was made (also a read one that still waits, or one the report switch or the 14
    days no longer renew) shows only the Akte's title from then on, and a renamed Akte its new
    title. True when an item changed."""
    rows = await db.execute(
        select(InboxItem, Order, Project)
        .join(Order, cast(Order.id, String) == InboxItem.source_ref)
        .join(Project, Project.id == Order.project_id)
        .where(
            InboxItem.user_id == user_id,
            Order.user_id == user_id,
            Project.user_id == user_id,
            InboxItem.kind.in_(ORDER_KINDS),
            InboxItem.source_type == "order",
            or_(InboxItem.read_at.is_(None), InboxItem.resolved_at.is_(None)),
        )
    )
    changed = False
    for item, order, akte in rows.all():
        title, ref = _order_title(order, akte)[:200], _akte_ref(akte)
        if (item.title, item.summary, item.ref) != (title, "", ref):
            item.title, item.summary, item.ref = title, "", ref
            changed = True
    return changed


async def _one_look(db: AsyncSession, user_id: uuid.UUID) -> None:
    """One look of a person at a time: a page asks for the list and the number together, and two
    looks that both find a new thing would insert its item twice (uq_inbox_source). Held until the
    transaction ends."""
    await db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"inbox:{user_id}", 0)))
    )


async def sync(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: uuid.UUID, proposals: Any | None = None
) -> bool:
    """Bring the person's items in line with the sources. True when something changed."""
    changed = False
    async with sessionmaker() as db:
        store = InboxStore(db, user_id)
        await _one_look(db, user_id)
        found = await sources(db, user_id, proposals)
        for candidates in found.values():
            for c in candidates:
                _, new = await store.add(c)
                changed = changed or new
        for kind in AUTO_RESOLVED:
            live = {c.source_ref for c in found.get(kind, []) if c.source_ref}
            changed = bool(await store.settle(kind, live)) or changed
        changed = bool(await store.retire(RETIRED_KINDS)) or changed
        changed = bool(await store.settle_stopped()) or changed
        changed = await _refresh_order_items(db, user_id) or changed
        changed = await _refresh_task_items(db, user_id) or changed
        changed = await _refresh_resumed_items(db, user_id) or changed
        changed = await _refresh_spoken_items(db, user_id) or changed
        changed = await _refresh_digest_items(db, user_id) or changed
        changed = await _refresh_proposal_items(db, user_id) or changed
        changed = await _refresh_handover_items(db, user_id) or changed
        await db.commit()
    return changed
