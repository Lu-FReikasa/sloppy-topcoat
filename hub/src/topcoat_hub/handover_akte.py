"""Which Akte a hand-over belongs to: that of the chat turns its dossier was written from. Every
turn that was read counts, and of several Akten a confidential one (D138)."""

from collections.abc import Sequence
from datetime import timedelta
from typing import NamedTuple

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.models import Handover, Message, Project, TurnFiling

CONTEXT_MESSAGES = 8  # how much of the conversation the draft is made from


class Filed(NamedTuple):
    message_id: int  # the answer whose filing says so
    akte: Project | None  # None: it was deleted for good


async def _read(db: AsyncSession, h: Handover) -> Sequence[int]:
    """The messages the dossier was written from, the newest first: the last ones that stood in
    the conversation when it was prepared (``created_at``). An answer that was still being written
    then may have been read or not: it is one of them, beside the others."""
    rows = await db.execute(
        select(Message.id, Message.created_at, Message.duration_ms, Message.status)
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
    out, whole = [], 0
    for message, begun, took, status in rows.all():
        if whole == CONTEXT_MESSAGES:
            break
        out.append(message)
        written = status != "running" and begun + timedelta(milliseconds=took or 0) <= h.created_at
        whole += written
    return out


async def filed_in(db: AsyncSession, h: Handover) -> Filed | None:
    """Where the turns are filed now that the hand-over ``h`` was written from: in a confidential
    Akte if one of them is, else where the last filed one is; one that was deleted for good counts
    only alone. None when no turn is filed."""
    if h.conversation_id is None or not (read := await _read(db, h)):
        return None
    questions = (
        Message.user_id == h.user_id,
        Message.conversation_id == h.conversation_id,
        Message.role == "user",
    )
    # a turn is filed by its answer, which may stand outside of what was read
    first = await db.scalar(select(func.max(Message.id)).where(*questions, Message.id <= read[-1]))
    after = await db.scalar(select(func.min(Message.id)).where(*questions, Message.id > read[0]))
    rows = await db.execute(
        select(TurnFiling.message_id, Project)
        .outerjoin(Project, and_(Project.id == TurnFiling.project_id, Project.user_id == h.user_id))
        .where(
            TurnFiling.user_id == h.user_id,
            TurnFiling.conversation_id == h.conversation_id,
            TurnFiling.state == "filed",
            TurnFiling.message_id >= (first or read[-1]),
            *([TurnFiling.message_id < after] if after is not None else []),
        )
    )
    filed = [Filed(message, akte) for message, akte in rows.all()]

    def counts(f: Filed) -> tuple[bool, bool, int]:
        return f.akte is not None and f.akte.confidential, f.akte is not None, f.message_id

    return max(filed, key=counts, default=None)
