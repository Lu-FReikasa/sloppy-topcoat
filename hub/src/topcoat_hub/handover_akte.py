"""Which Akte a hand-over belongs to: that of the chat turns its dossier was written from. Every
turn that was read counts, and of several Akten a confidential one (D138).

While the filings stand they say it. A filing goes with its message or chat, and what it says goes
with its Akte, so the hand-over remembers them right before (``Handover.akten``)."""

import uuid
from collections.abc import Collection, Sequence
from datetime import timedelta
from typing import NamedTuple

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.models import VOICE_ORIGIN, Handover, Message, Project, TurnFiling

CONTEXT_MESSAGES = 8  # how much of the conversation the draft is made from


class Filed(NamedTuple):
    message_id: int  # the answer whose filing says so
    akte: Project | None  # None: it was deleted for good
    was_confidential: bool = False  # as remembered; counts for an Akte that is gone

    @property
    def closed(self) -> bool:
        return self.akte.confidential if self.akte is not None else self.was_confidential


async def _read(db: AsyncSession, h: Handover) -> Sequence[int]:
    """The messages the dossier was written from, the newest first: the last ones that stood in
    the conversation when it was prepared (``created_at``). An answer that was still being written
    then may have been read or not: it is one of them, beside the others. So is one after the last
    question that does not say how long it took (the hub worded it, or it was stopped)."""
    rows = await db.execute(
        select(
            Message.id,
            Message.role,
            Message.created_at,
            Message.duration_ms,
            Message.status,
            Message.origin,
        )
        .where(
            Message.user_id == h.user_id,
            Message.conversation_id == h.conversation_id,
            Message.role.in_(("user", "assistant")),
            Message.content.regexp_match(r"\S"),
            Message.created_at <= h.created_at,
        )
        .order_by(Message.id.desc())
        .limit(CONTEXT_MESSAGES + 1)
    )
    out, whole, asked_later = [], 0, False
    for message, role, begun, took, status, origin in rows.all():
        if whole == CONTEXT_MESSAGES:
            break
        out.append(message)
        if role == "user":
            written = asked_later = True
        elif status == "running":
            written = False
        elif took is None:  # a line of the live voice is stored when it was said
            written = asked_later or origin == VOICE_ORIGIN
        else:
            written = begun + timedelta(milliseconds=took) <= h.created_at
        whole += written
    return out


async def _filings(
    db: AsyncSession, h: Handover, kept: Collection[int]
) -> dict[int, tuple[str, Project | None]]:
    """The filings there are now, by answer, of the turns that were read and of the answers
    ``kept``: the state, and the Akte (None when it was deleted for good)."""
    wanted: list[ColumnElement[bool]] = [TurnFiling.message_id.in_(kept)]
    if h.conversation_id is not None and (read := await _read(db, h)):
        questions = (
            Message.user_id == h.user_id,
            Message.conversation_id == h.conversation_id,
            Message.role == "user",
        )
        # a turn is filed by its answer, which may stand outside of what was read
        first = await db.scalar(
            select(func.max(Message.id)).where(*questions, Message.id <= read[-1])
        )
        after = await db.scalar(
            select(func.min(Message.id)).where(*questions, Message.id > read[0])
        )
        within = [TurnFiling.message_id >= (first or read[-1])]
        if after is not None:
            within.append(TurnFiling.message_id < after)
        wanted.append(and_(TurnFiling.conversation_id == h.conversation_id, *within))
    rows = await db.execute(
        select(TurnFiling.message_id, TurnFiling.state, Project)
        .outerjoin(Project, and_(Project.id == TurnFiling.project_id, Project.user_id == h.user_id))
        .where(TurnFiling.user_id == h.user_id, or_(*wanted))
    )
    return {message: (state, akte) for message, state, akte in rows.all()}


async def filed(db: AsyncSession, h: Handover) -> list[Filed]:
    """Every Akte the turns lie in that the hand-over ``h`` was written from. The filings say so;
    where one is gone, or its Akte, what the hand-over remembers (:func:`remember`)."""
    kept = {int(k["message"]): k for k in h.akten or []}
    filings = await _filings(db, h, kept)
    out = [Filed(m, akte) for m, (state, akte) in filings.items() if state == "filed" and akte]
    # deleted for good and never remembered
    out += [
        Filed(m, None)
        for m, (state, akte) in filings.items()
        if state == "filed" and akte is None and m not in kept
    ]
    held = {m: k for m, k in kept.items() if m not in filings or filings[m] == ("filed", None)}
    ids = {uuid.UUID(k["project"]) for k in held.values() if k["project"]}
    rows = await db.scalars(
        select(Project).where(Project.user_id == h.user_id, Project.id.in_(ids))
    )
    akten = {str(p.id): p for p in rows}
    return out + [Filed(m, akten.get(k["project"]), k["confidential"]) for m, k in held.items()]


async def filed_in(db: AsyncSession, h: Handover) -> Filed | None:
    """Where the hand-over ``h`` belongs: in a confidential Akte if one of its turns is, else where
    the last filed one is; one that was deleted for good counts only alone, or when it was
    confidential. None when no turn is filed."""

    def counts(f: Filed) -> tuple[bool, bool, int]:
        return f.closed, f.akte is not None, f.message_id

    return max(await filed(db, h), key=counts, default=None)


async def remember(db: AsyncSession, h: Handover) -> None:
    """Store with the hand-over where its turns are filed now: called before a filing goes."""
    h.akten = [
        {
            "message": f.message_id,
            "project": str(f.akte.id) if f.akte is not None else None,
            "confidential": f.closed,
        }
        for f in sorted(await filed(db, h), key=lambda f: f.message_id)
    ] or None


async def before_messages_go(
    db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> None:
    """A chat, or a message of it, is about to be deleted, and its filings with it."""
    rows = await db.scalars(
        select(Handover).where(
            Handover.user_id == user_id, Handover.conversation_id == conversation_id
        )
    )
    for h in rows.all():
        await remember(db, h)
    await db.flush()


async def before_akte_goes(db: AsyncSession, akte: Project) -> None:
    """An Akte is about to be deleted for good: whether it was confidential is kept."""
    chats = select(TurnFiling.conversation_id).where(
        TurnFiling.user_id == akte.user_id, TurnFiling.project_id == akte.id
    )
    rows = await db.scalars(
        select(Handover).where(
            Handover.user_id == akte.user_id,
            or_(
                Handover.conversation_id.in_(chats),
                Handover.akten.contains([{"project": str(akte.id)}]),
            ),
        )
    )
    for h in rows.all():
        await remember(db, h)
    await db.flush()


async def of_tasks(
    db: AsyncSession, user_id: uuid.UUID, tasks: Collection[uuid.UUID]
) -> dict[uuid.UUID, Filed | None]:
    """The hand-overs among these tasks, by the task that does the work, with where they belong."""
    rows = await db.scalars(
        select(Handover).where(Handover.user_id == user_id, Handover.task_id.in_(tasks))
    )
    return {h.task_id: await filed_in(db, h) for h in rows.all() if h.task_id is not None}
