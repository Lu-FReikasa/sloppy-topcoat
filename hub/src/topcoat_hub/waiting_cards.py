"""What still waits for the person's click in a conversation, from the hub's own record.

An answer may say "created" only when it was. The check behind an answer knows the cards it made
itself; a follow-up ("is the song in there now?") and the report of an employee know nothing of
them, and the texts they are written from say "created" (live 2026-12-22). So the cards of the whole
conversation are read here: those of its checks, those of the tasks it handed on and the offered new
Akten. Only kinds and numbers leave this module, never what a card holds: its text may come from
a confidential Akte or from the screen."""

import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import extensions, folder_releases, kb_proposals, sheet_proposals
from topcoat_hub.models import (
    AgentProposal,
    Message,
    Order,
    ProjectChangeSet,
    ProjectNode,
    TurnFiling,
)

CHANGE_SET = "project.changeset"
# changes inside the hub: nothing but the click makes them, so no look at a machine can have seen
# them done
_INSIDE = (folder_releases.FOLDER_RELEASE, kb_proposals.KB_CHANGE, sheet_proposals.SHEET_EDIT)


@dataclass(frozen=True)
class Cards:
    waiting: tuple[str, ...] = ()  # what each open card would do, by its capability
    inside: bool = True  # all of them change something in the hub, none a machine
    made: int = 0  # cards of the conversation whose change was made


NONE = Cards()


def _sources(user_id: uuid.UUID, conversation_id: uuid.UUID, before: int | None) -> tuple[Any, Any]:
    """The tasks whose cards belong to the conversation, and the change sets offered beside its
    answers (new Akten)."""
    answers = [Message.id < before] if before is not None else []
    tasks = (
        select(Message.agent_task_id)
        .where(
            Message.user_id == user_id,
            Message.conversation_id == conversation_id,
            Message.agent_task_id.is_not(None),
            *answers,
        )
        .union(
            select(ProjectNode.task_id)
            .join(Order, Order.message_id == ProjectNode.id)
            .where(
                Order.user_id == user_id,
                Order.conversation_id == conversation_id,
                ProjectNode.user_id == user_id,
                ProjectNode.task_id.is_not(None),
            )
        )
    )
    offered = select(TurnFiling.change_set_id).where(
        TurnFiling.user_id == user_id,
        TurnFiling.conversation_id == conversation_id,
        TurnFiling.change_set_id.is_not(None),
    )
    return tasks, offered


async def of_conversation(
    db: AsyncSession,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    before: int | None = None,
) -> Cards:
    """The cards of one conversation of the person. ``before``: the first message an answer that is
    written again replaces; its card goes with it."""
    if conversation_id is None:
        return NONE
    tasks, offered = _sources(user_id, conversation_id, before)
    waiting: list[str] = []
    inside, made = True, 0
    proposals = await db.execute(
        select(AgentProposal.capability, AgentProposal.kind, AgentProposal.status).where(
            AgentProposal.user_id == user_id,
            AgentProposal.task_id.in_(tasks),
            or_(
                AgentProposal.status == "executed",
                and_(
                    AgentProposal.status == "pending", AgentProposal.expires_at > datetime.now(UTC)
                ),
            ),
        )
    )
    for capability, kind, status in proposals.all():
        if status == "executed":
            made += 1
        else:
            waiting.append(capability)
            inside = inside and (kind in _INSIDE or extensions.is_card(kind))
    sets = await db.scalars(
        select(ProjectChangeSet.status).where(
            ProjectChangeSet.user_id == user_id,
            ProjectChangeSet.status.in_(("pending", "applied")),
            or_(ProjectChangeSet.task_id.in_(tasks), ProjectChangeSet.id.in_(offered)),
        )
    )
    for status in sets.all():
        if status == "applied":
            made += 1
        else:
            waiting.append(CHANGE_SET)
    return Cards(tuple(waiting), inside, made)


def line(cards: Cards) -> str:
    """The block the model reads before the person's message, "" when nothing waits."""
    if not cards.waiting:
        return ""
    kinds = ", ".join(f"{n} x {what}" for what, n in sorted(Counter(cards.waiting).items()))
    made = f" {cards.made} other change(s) of this conversation were made." if cards.made else ""
    return (
        f"WAITING for the person's click in this conversation (the hub's record): {kinds}. "
        "None of these changes is made yet, whatever an earlier answer or a result says: never "
        "say that it was created, changed or saved; say that it is prepared and waits for the "
        f"click on its card.{made}\n\n"
    )
