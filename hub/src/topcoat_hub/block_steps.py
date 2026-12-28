"""The record of a block program's model calls: what each step was asked, what it answered, what
it thought, and how long it took. It stays in the hub's database, belongs to the person whose run
it was, and leaves after ``retention_block_steps_days``. Everything that looks like a secret is
removed before a text is kept."""

import logging
import re
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import memory_filter
from topcoat_hub.models import BlockStep

log = logging.getLogger(__name__)


# a run this long without a space or a slash is data, not a word: its length says enough
_LONG_RUN = re.compile(r"[\w.+\-]{500,}")
# the name of a secret or a URL's scheme at the end of such a run belongs to what follows it
_NAME_AT_END = re.compile(
    rf"(?i)-{{0,2}}(?:{memory_filter._NAME_HINTS}|kennwort|geheim|zugangscode|psk|pin)"
    r"[\w.\-]{0,60}$"
)
_SCHEME_AT_END = re.compile(r"[A-Za-z]{1,12}$")


def _shorten(m: re.Match[str]) -> str:
    at_end = _SCHEME_AT_END if m.string.startswith("://", m.end()) else _NAME_AT_END
    name = at_end.search(m.group()[-100:])
    kept = name.group() if name else ""
    return f"[{len(m.group()) - len(kept)} characters without a break]{kept and ' ' + kept}"


def _clean(text: Any) -> str:
    """``text`` as it is kept. What the database refuses (NUL, half a character) goes first, so
    that the filter reads the very text that is stored. A NUL may also stand between two values
    (a process's environment), so a text with one is filtered before it goes, too."""
    if not isinstance(text, str):
        return ""
    if "\x00" in text:
        text = _filtered(text).replace("\x00", "")
    return _filtered(text.encode("utf-8", "replace").decode("utf-8"))


def _filtered(text: str) -> str:
    # a private key goes whole, before a long run could take one of its two ends
    text = memory_filter._PEM_BLOCK.sub("[REDACTED:private_key]", text)
    return memory_filter.scrub(_LONG_RUN.sub(_shorten, text), keep_paths=True)[0]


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
