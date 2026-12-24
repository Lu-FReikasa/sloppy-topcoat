"""A one-time nonce per approval card (D130, S1 PR 3).

With OIDC a click is a sign-in session (auth.py). The card the person clicks also asks the hub for a
nonce for exactly that card (kind and target): a random value, stored only as its SHA-256 with the
user and the session, valid for ``TTL`` and used once. The confirming request sends it back in the
``X-Card-Nonce`` header; the hub refuses a missing, used, foreign, other card's or expired nonce. It
stops a replayed request and a click that did not come through the hub's own page.

Without OIDC (no session) the check is skipped: tests, development, contributors without an issuer.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.auth import CurrentUser
from topcoat_hub.models import CardNonce
from topcoat_hub.services import services

HEADER = "x-card-nonce"
TTL = timedelta(minutes=30)
# nonces (used or not) one session may hold within ``TTL``: far more than a person clicks in half
# an hour, so a loop that asks again and again cannot fill the table
LIVE_PER_SESSION = 300
# the cards that confirm something (each one names its target: a proposal, a hand-over, ...)
KINDS = frozenset(
    {
        "proposal",  # an agent's proposal (execute)
        "memory_proposal",  # a proposal of the memory (accept)
        "handover",  # a hand-over dossier (send)
        "change_set",  # a set of changes (apply)
        "request",  # a request the project agent made under a confirm grant (decide)
        "message_proposal",  # a proposal an application made (accept)
        "mandate",  # an order's mandate (release)
        "probe_mandate",  # the probe mandate of an issue
        "selftest_scope",  # the self-test scope of an issue (D144)
        "akten_scope",  # the Akten scope of an Ablage (D146)
        "sheet_scope",  # the scope for sheet changes (D150)
        "workshop_scope",  # the workshop scope of a large task (D110)
        "run_scope",  # the start card of a project run (D83)
        "rollout",  # the roll-out of a passed fix (D104)
        "issue_confirm",  # "it works" / "it does not" after a fix
        # the admin's clicks that cannot be taken back (#343)
        "repo_merge",  # take a branch into a repository's default branch (D76)
        "repo_publish",  # push a branch to the connected remote (D76)
        "repo_remove",  # remove a repository, a local one is deleted in its workshop (D76)
        "release_rollout",  # roll the hub out to a built image
        "project_purge",  # delete a project for good
        "node_purge",  # delete a project node for good
    }
)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def issue(
    db: AsyncSession, user: CurrentUser, kind: str, target: str
) -> tuple[str, datetime] | None:
    """A new nonce for one card, or None when the caller has no session (nothing to bind it to)."""
    if not user.via_session or not user.session_id:
        return None
    now = datetime.now(UTC)
    # the person's ended nonces go first (a page that is left open asks again)
    await db.execute(
        delete(CardNonce).where(CardNonce.user_id == user.uuid, CardNonce.expires_at < now)
    )
    live = await db.scalar(
        select(func.count()).select_from(CardNonce).where(CardNonce.session_id == user.session_id)
    )
    if (live or 0) >= LIVE_PER_SESSION:
        await db.commit()  # keep the clean-up above
        raise HTTPException(
            429,
            detail={"code": "card_nonces", "message": "too many clicks, wait a moment"},
        )
    value = secrets.token_urlsafe(32)
    expires = now + TTL
    db.add(
        CardNonce(
            id=_digest(value),
            user_id=user.uuid,
            session_id=user.session_id,
            kind=kind,
            target=target,
            expires_at=expires,
        )
    )
    await db.commit()
    return value, expires


async def consume(
    db: AsyncSession, user: CurrentUser, kind: str, target: str, value: str | None
) -> bool:
    """True once for a nonce of this user, session and card that has not ended; it is used up."""
    if not value or not user.session_id:
        return False
    row = (
        await db.execute(
            update(CardNonce)
            .where(
                CardNonce.id == _digest(value),
                CardNonce.user_id == user.uuid,
                CardNonce.session_id == user.session_id,
                CardNonce.kind == kind,
                CardNonce.target == target,
                CardNonce.used_at.is_(None),
                CardNonce.expires_at > datetime.now(UTC),
            )
            .values(used_at=datetime.now(UTC))
            .returning(CardNonce.id)
        )
    ).first()
    await db.commit()
    return row is not None


async def require(request: Request, user: CurrentUser, kind: str, target: uuid.UUID | str) -> None:
    """Refuses (403 ``card_nonce``) a click of a session that does not send the card's nonce.
    Callers without a session (OIDC off) pass: their click is checked as before."""
    if not user.via_session:
        return
    async with services(request).sessionmaker() as db:
        ok = await consume(db, user, kind, str(target), request.headers.get(HEADER))
    if not ok:
        raise HTTPException(
            403,
            detail={
                "code": "card_nonce",
                "message": "this card is out of date, open it again and click once more",
            },
        )
