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
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.models import AgentTask, ToolCall

PREFIX = "desktop."
# the scope key a block program sets on an agent task it starts after it read the screen
SCOPE_KEY = "screen_read"

REFUSAL = (
    "this run has read the person's screen (desktop.*): screen text may be personal and is "
    "untrusted, so nothing of this run goes to the internet any more (no web.* or github.* call, "
    "D131). "
    "Answer from what you have and say what would need the web; the person can ask for that "
    "in a new request"
)


def reads_screen(capability: str) -> bool:
    return capability.startswith(PREFIX)


def leaves_network(capability: str) -> bool:
    """A call whose input goes to the internet: every ``web.*`` and ``github.*`` capability, and
    the hub's fetch of a report picture (``research.report.image``)."""
    return capability.startswith(("web.", "github.")) or capability == "research.report.image"


async def read_in_run(db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID) -> bool:
    """Has a ``desktop.*`` call answered in this task's run (the task, its coordinator, and the
    coordinator's other checks)?"""
    task = await db.get(AgentTask, task_id)
    if task is None or task.user_id != user_id:
        return False
    root = task.parent_id or task.id
    tree = select(AgentTask.id).where(
        AgentTask.user_id == user_id, or_(AgentTask.id == root, AgentTask.parent_id == root)
    )
    found = await db.scalar(
        select(func.count())
        .select_from(ToolCall)
        .where(
            ToolCall.user_id == user_id,
            ToolCall.ok.is_(True),
            ToolCall.capability.startswith(PREFIX, autoescape=True),
            ToolCall.task_id.in_(tree),
        )
    )
    return bool(found)
