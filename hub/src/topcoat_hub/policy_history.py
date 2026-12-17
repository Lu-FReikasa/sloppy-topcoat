"""The node policy's history, kept like a git log: every change stores the whole policy before and
after, who made it, what kind of change it was and why. The page shows each change as a diff of
the two states and can put an earlier state back (a restore is itself a new change, nothing is
rewritten). The rows live in ``setting_changes`` under the policy's key (D58: never edited).

A pause of background work is part of the policy too (``paused_until``); it is recorded like any
other change, with kind ``pause``, so the page can hide those rows."""

import difflib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.models import SettingChange, User
from topcoat_hub.node_policy import POLICY_KEY

MAX_REASON = 500
# what a restore never brings back: an old pause would stop background work for no reason today
NOT_RESTORED = ("paused_until",)


def _lines(value: Any, path: str = "") -> list[str]:
    """One line per setting, ``path = value`` (a map opens into its keys, a list stays one line),
    so a diff shows each changed setting and nothing of the JSON's punctuation."""
    if isinstance(value, dict) and value:
        out: list[str] = []
        for key in sorted(value):
            out += _lines(value[key], f"{path}.{key}" if path else str(key))
        return out
    if not path:
        return []
    return [f"{path} = {json.dumps(value, ensure_ascii=False)}"]


def diff_lines(old: Any, new: Any) -> list[str]:
    """The change as a unified diff of the two states, one setting per line in key order (so the
    same policy always prints the same way and only real changes show)."""
    lines = difflib.unified_diff(_lines(old or {}), _lines(new or {}), lineterm="", n=2)
    return list(lines)[2:]


def _user_id(actor: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(actor) if actor else None
    except ValueError:
        return None


def record(
    db: AsyncSession, old: Any, new: Any, *, actor: str | None, kind: str, reason: str
) -> bool:
    """Add the change to the session (the caller commits it with the policy itself, so the
    history and the stored value never part). An unchanged policy adds nothing."""
    old, new = old or None, new or None
    if old == new:
        return False
    db.add(
        SettingChange(
            key=POLICY_KEY,
            old_value=old,
            new_value=new,
            user_id=_user_id(actor),
            kind=kind[:40],
            reason=reason[:MAX_REASON] or None,
        )
    )
    return True


async def entries(db: AsyncSession, limit: int = 100, pauses: bool = False) -> list[dict[str, Any]]:
    """Newest first, each with its diff; the actor is the person's name (none = the hub itself)."""
    query = (
        select(SettingChange, User.name)
        .outerjoin(User, User.id == SettingChange.user_id)
        .where(SettingChange.key == POLICY_KEY)
        .order_by(SettingChange.id.desc())
        .limit(limit)
    )
    if not pauses:
        query = query.where(SettingChange.kind.is_distinct_from("pause"))
    rows = (await db.execute(query)).all()
    return [
        {
            "id": change.id,
            "at": change.at.isoformat() if change.at else None,
            "by": name,
            "kind": change.kind or "change",
            "reason": change.reason or "",
            "diff": diff_lines(change.old_value, change.new_value),
        }
        for change, name in rows
    ]


async def state_after(db: AsyncSession, change_id: int) -> dict[str, Any] | None:
    """The policy as it stood right after this change, without the parts a restore never takes
    back; None when there is no such change of the policy."""
    change = await db.get(SettingChange, change_id)
    if change is None or change.key != POLICY_KEY:
        return None
    value = dict(change.new_value or {})
    for key in NOT_RESTORED:
        value.pop(key, None)
    return value
