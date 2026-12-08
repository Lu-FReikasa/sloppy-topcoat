"""Sign-in with OIDC (D130): ``/api/auth/config``, ``/login``, ``/callback``, ``/logout`` and the
person's own sessions. Without ``TOPCOAT_OIDC_ISSUER`` only ``/config`` answers (``oidc``
false)."""

from __future__ import annotations

import logging
import secrets
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.api.signin_answers import (
    AuthConfig,
    CardNonce,
    LoggedOut,
    SessionOut,
    SessionsEnded,
)
from topcoat_hub.auth import (
    SESSION_COOKIE,
    CurrentUser,
    api_user,
    client_address,
    person_user,
    require_admin,
    session_hash,
)
from topcoat_hub.db import get_db
from topcoat_hub.models import DEV_ADMIN_ID, PSEUDO_USER_IDS, SignInSession, User
from topcoat_hub.oidc import Identity, Issuer, OidcError
from topcoat_hub.ratelimit import AddressLimiter
from topcoat_hub.services import services

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])

# the handle of a login between the redirect to the issuer and the way back (SameSite=Lax: it must
# come along on the issuer's redirect to the callback)
LOGIN_COOKIE = "__Host-topcoat_login"
NAME_TRIES = 100
# sign-in starts per address and minute (a person needs one; a page reload a few more)
LOGIN_STARTS_PER_MINUTE = 20


def _issuer(request: Request) -> Issuer:
    issuer: Issuer | None = getattr(services(request), "oidc", None)
    if issuer is None:
        raise HTTPException(404, {"code": "oidc_off", "message": "sign-in with OIDC is not set up"})
    return issuer


@router.get("/config", response_model=AuthConfig)
async def config(request: Request) -> dict[str, Any]:
    """What the sign-in page offers: OIDC (a "Sign in" button) or only the token field."""
    return {"oidc": getattr(services(request), "oidc", None) is not None}


@router.get("/login", response_class=RedirectResponse, status_code=302)
async def login(request: Request, next: str | None = None) -> Response:
    issuer = _issuer(request)
    # starting a login needs no sign-in: per address only a few a minute, so nobody can push the
    # waiting logins of others out (oidc.MAX_PENDING)
    address = client_address(request.client)
    limiter: AddressLimiter | None = getattr(services(request), "login_starts", None)
    if limiter is not None and not limiter.take(address):
        log.warning("OIDC: too many sign-in starts from %s", address)
        return _back_with("too_many_attempts")
    try:
        url, handle = await issuer.start(next, address)
    except OidcError as exc:
        return _back_with(exc.code)
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        LOGIN_COOKIE,
        handle,
        max_age=600,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/callback", response_class=RedirectResponse, status_code=302)
async def callback(
    request: Request,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Response:
    issuer = _issuer(request)
    handle = request.cookies.get(LOGIN_COOKIE)
    try:
        if error:
            raise OidcError("issuer_refused", "the sign-in service refused the sign-in")
        identity, next_path = await issuer.finish(handle, state, code)
        user = await user_for(db, identity, services(request).settings)
    except OidcError as exc:
        log.warning("OIDC sign-in from %s refused: %s", client_address(request.client), exc.code)
        response = _back_with(exc.code)
        response.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True)
        return response
    value = secrets.token_urlsafe(32)
    settings = services(request).settings
    now = datetime.now(UTC)
    db.add(
        SignInSession(
            id=session_hash(value),
            user_id=user.id,
            last_seen_at=now,
            expires_at=now + timedelta(days=settings.session_max_days),
            user_agent=(request.headers.get("user-agent") or "")[:200],
        )
    )
    await db.commit()
    response = RedirectResponse(next_path, status_code=302)
    response.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True)
    response.set_cookie(
        SESSION_COOKIE,
        value,
        max_age=int(settings.session_max_days * 86400),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )
    return response


def _back_with(code: str) -> RedirectResponse:
    """Back to the sign-in page, which names what went wrong (a short code, no detail)."""
    return RedirectResponse("/?" + urllib.parse.urlencode({"signin_error": code}), status_code=302)


async def user_for(db: AsyncSession, identity: Identity, settings: Any) -> User:
    """The user row of a verified sign-in. Only a token with the admin or the user role gets in; the
    role is set again at every sign-in. The existing admin row is linked only to the subject named
    in ``TOPCOAT_OIDC_ADMIN_SUBJECT`` (set by hand); every other new subject gets a new row."""
    if settings.oidc_admin_role in identity.roles:
        role = "admin"
    elif settings.oidc_user_role in identity.roles:
        role = "user"
    else:
        raise OidcError("no_role", "this account has no role for Topcoat")
    user = (
        await db.execute(select(User).where(User.oidc_subject == identity.subject))
    ).scalar_one_or_none()
    if user is None and _is_admin_subject(identity, settings.oidc_admin_subject):
        if role != "admin":
            # linking would set the admin row (and the admin token's scripts) to the user role
            log.error("OIDC: the subject in TOPCOAT_OIDC_ADMIN_SUBJECT has no admin role; refused")
            raise OidcError("admin_role_missing", "the admin account needs the admin role")
        admin = await db.get(User, DEV_ADMIN_ID)
        if admin is not None and admin.oidc_subject is None:
            admin.oidc_subject = identity.subject
            user = admin
            log.warning("OIDC: linked the admin row to the subject in TOPCOAT_OIDC_ADMIN_SUBJECT")
        else:
            log.error("OIDC: the admin row is linked to another subject already; refused")
            raise OidcError("admin_taken", "the admin account is linked to someone else")
    if user is None:
        if role == "admin" and not settings.oidc_admin_subject:
            log.warning(
                "OIDC: an admin signed in as a new user; set TOPCOAT_OIDC_ADMIN_SUBJECT to link "
                "the existing admin row instead"
            )
        user = User(name=await _free_name(db, identity.name), role=role)
        user.oidc_subject = identity.subject
        db.add(user)
    user.role = role
    await db.commit()
    return user


def _is_admin_subject(identity: Identity, setting: str) -> bool:
    wanted = setting.strip()
    return bool(wanted) and wanted in (identity.sub, identity.subject)


async def _free_name(db: AsyncSession, base: str) -> str:
    base = base.strip() or "user"
    for n in range(1, NAME_TRIES + 1):
        name = base if n == 1 else f"{base}-{n}"
        taken = (await db.execute(select(User.id).where(User.name == name))).first()
        if taken is None:
            return name
    return f"{base}-{secrets.token_hex(4)}"


@router.post("/logout", responses={200: {"model": LoggedOut}})
async def logout(
    request: Request,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Ends this browser's session, and says where the issuer ends its own sign-in too."""
    end: str | None = None
    if user.via_session and user.session_id:
        await db.execute(delete(SignInSession).where(SignInSession.id == user.session_id))
        await db.commit()
        issuer: Issuer | None = getattr(services(request), "oidc", None)
        if issuer is not None:
            end = await issuer.end_session_url(services(request).settings.public_url)
    response = JSONResponse({"end_session_url": end})
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return response


@router.get("/sessions", response_model=list[SessionOut])
async def sessions(
    user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> list[dict[str, Any]]:
    """The person's own sign-ins (newest use first); ``current`` marks this browser's."""
    rows = (
        (
            await db.execute(
                select(SignInSession)
                .where(SignInSession.user_id == user.uuid)
                .order_by(SignInSession.last_seen_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "last_seen_at": r.last_seen_at.isoformat(),
            "expires_at": r.expires_at.isoformat(),
            "user_agent": r.user_agent,
            "current": r.id == user.session_id,
        }
        for r in rows
    ]


@router.delete("/sessions", status_code=204, response_class=Response)
async def sign_out_everywhere(
    user: CurrentUser = Depends(person_user), db: AsyncSession = Depends(get_db)
) -> Response:
    """Ends every sign-in of the person, this browser's too."""
    await db.execute(delete(SignInSession).where(SignInSession.user_id == user.uuid))
    await db.commit()
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return response


@router.delete("/users/{user_id}/sessions", responses={200: {"model": SessionsEnded}})
async def end_sessions_of(
    user_id: uuid.UUID,
    admin: CurrentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """The admin ends every sign-in session of one person (#343), e.g. after taking a role away
    at the issuer: the role is read only at sign-in, so a session would keep it until it ends.
    The person's API keys stay; their next sign-in reads the role again."""
    if user_id in PSEUDO_USER_IDS or await db.get(User, user_id) is None:
        raise HTTPException(404, {"code": "not_found", "message": "there is no such person"})
    ended = (
        await db.execute(
            delete(SignInSession)
            .where(SignInSession.user_id == user_id)
            .returning(SignInSession.id)
        )
    ).all()
    await db.commit()
    log.warning(
        "sign-in: %s (%s) ended %d session(s) of user %s",
        admin.name,
        admin.via,
        len(ended),
        user_id,
    )
    response = JSONResponse({"ended": len(ended)})
    if admin.session_id in {row[0] for row in ended}:  # the admin's own browser was one of them
        response.delete_cookie(
            SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict"
        )
    return response


@router.post("/cards/{kind}/{target}/nonce", response_model=CardNonce)
async def card_nonce_for(
    kind: str,
    target: str,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """A one-time nonce for the approval card ``kind``/``target`` (D130); ``nonce`` is null when the
    caller has no sign-in session (then the click needs none)."""
    from topcoat_hub import card_nonce

    if kind not in card_nonce.KINDS or not target or len(target) > 100:
        raise HTTPException(404, {"code": "unknown_card", "message": "no such card"})
    issued = await card_nonce.issue(db, user, kind, target)
    if issued is None:
        return {"nonce": None, "expires_at": None}
    value, expires = issued
    return {"nonce": value, "expires_at": expires.isoformat()}
