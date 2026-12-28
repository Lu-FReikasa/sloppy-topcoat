"""The record of a block program's model calls: what each step was asked, what it answered, what
it thought, and how long it took. It stays in the hub's database, belongs to the person whose run
it was, and leaves after ``retention_block_steps_days``. Everything that looks like a secret is
removed before a text is kept."""

import logging
import re
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.memory_filter import scrub
from topcoat_hub.models import BlockStep

log = logging.getLogger(__name__)


# a run this long without a space or a slash is data, not a word: its length says enough
_LONG_RUN = re.compile(r"[\w.+\-]{500,}")


def _clean(text: Any) -> str:
    """``text`` as it is kept. What the database refuses (NUL, half a character) goes first, so
    that the filter reads the very text that is stored."""
    if not isinstance(text, str):
        return ""
    text = text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    text = _LONG_RUN.sub(lambda m: f"[{len(m.group())} characters without a break]", text)
    return scrub(text, keep_paths=True)[0]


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
    except Exception as exc:  # a record is help, never a reason to stop
        # the kind only: a database error repeats the row's texts, and the log has no retention
        log.warning("block steps: a call was not recorded (%s)", type(exc).__name__)
