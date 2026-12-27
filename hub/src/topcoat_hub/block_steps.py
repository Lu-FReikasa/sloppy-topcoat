"""The record of a block program's model calls: what each step was asked, what it answered, what
it thought, and how long it took. It stays in the hub's database, belongs to the person whose run
it was, and leaves after ``retention_block_steps_days``. Everything that looks like a secret is
removed before a text is kept."""

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.memory_filter import scrub
from topcoat_hub.models import BlockStep

log = logging.getLogger(__name__)


def _clean(text: Any) -> str:
    return scrub(text, keep_paths=True)[0].replace("\x00", "") if isinstance(text, str) else ""


async def record(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    task_id: uuid.UUID | None,
    program: str,
    role: str,
    model: str,
    messages: list[dict[str, Any]],
    data: dict[str, Any] | None,
    error: str | None,
    duration_ms: int,
) -> None:
    """One call: ``data`` is the model server's response, ``None`` when there was none. Never
    fails the run it records."""
    try:
        choices = (data or {}).get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else {}
        message = choice.get("message") or {}
        usage = (data or {}).get("usage") or {}
        async with sessionmaker() as db:
            db.add(
                BlockStep(
                    user_id=user_id,
                    run_id=run_id,
                    task_id=task_id,
                    program=program[:100],
                    role=role[:40],
                    model=model[:255],
                    messages=[
                        {"role": m.get("role"), "content": _clean(m.get("content"))}
                        for m in messages
                    ],
                    answer=_clean(message.get("content")),
                    reasoning=_clean(message.get("reasoning_content")),
                    finish=str(choice.get("finish_reason") or "")[:20] or None,
                    error=_clean(error) or None,
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                    duration_ms=duration_ms,
                )
            )
            await db.commit()
    except Exception:  # a record is help, never a reason to stop
        log.exception("block steps: a call was not recorded")
