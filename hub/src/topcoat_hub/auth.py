"""Authentication.

Three ways in (D130): a browser's sign-in session (OIDC, a cookie), an API key (``tc_…``) and the
admin token (``TOPCOAT_DEV_ADMIN_TOKEN``, the seeded admin row; for scripts once OIDC is on).
Everything that needs "who is calling" depends on :func:`api_user`.
"""

import hashlib
import hmac
import urllib.parse
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.db import get_db, release
from topcoat_hub.job_log import set_job_context
from topcoat_hub.models import DEV_ADMIN_ID, ApiKey, SignInSession, User
from topcoat_hub.ratelimit import AddressLimiter
from topcoat_hub.services import services

API_KEY_PREFIX = "tc_"

# The admin token is the whole admin login until OIDC: the hub does not start with a short one or
# with a value from an example file (serve.py).
MIN_DEV_TOKEN_LENGTH = 32
EXAMPLE_TOKENS = frozenset({"change-me", "change-me-too", "changeme", "secret", "admin"})

# Failed sign-ins per client address before the hub answers 429 for a while.
FAILED_SIGN_INS_PER_MINUTE = 30

# the browser's sign-in (D130): HttpOnly, Secure, SameSite=Strict, Path=/ (the __Host- prefix)
SESSION_COOKIE = "__Host-topcoat_session"
# a session's last use is written at most this often (not on every request)
SEEN_EVERY = timedelta(minutes=1)
# requests that change nothing; every other one that comes with the cookie needs the hub's Origin
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def dev_token_problem(token: str) -> str | None:
    """Why the configured admin token may not be used, or None (empty is allowed: GUI locked)."""
    if not token:
        return None
    if token.strip().lower() in EXAMPLE_TOKENS:
        return "TOPCOAT_DEV_ADMIN_TOKEN still holds the value from the example file"
    if len(token) < MIN_DEV_TOKEN_LENGTH:
        return f"TOPCOAT_DEV_ADMIN_TOKEN is shorter than {MIN_DEV_TOKEN_LENGTH} characters"
    return None


def sign_in_limiter() -> AddressLimiter:
    return AddressLimiter(FAILED_SIGN_INS_PER_MINUTE, 60.0)


def client_address(client: object) -> str:
    """The caller's address for the per-address limits ("?" when the server does not know it)."""
    host = getattr(client, "host", None)
    return host if isinstance(host, str) and host else "?"


@dataclass(frozen=True)
class CurrentUser:
    id: str
    name: str
    role: str
    # True when the caller used an API key (a program acting for the user), not the dev token.
    via_key: bool = False
    # True when the caller is a browser's sign-in session (OIDC, D130)
    via_session: bool = False
    # OIDC is configured: then the admin token is a script's, not the person's click
    oidc: bool = False
    # the SHA-256 of the session's cookie (only with via_session)
    session_id: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def via(self) -> str:
        return "key" if self.via_key else "session" if self.via_session else "token"

    @property
    def is_person(self) -> bool:
        """The caller stands for the person's own click (D15, D83): never an API key, and once OIDC
        is configured only a sign-in session (the admin token is then a script's)."""
        if self.via_key:
            return False
        return self.via_session or not self.oidc

    @property
    def starts_as(self) -> str:
        """What an agent task this caller starts is marked with (``AgentTask.via``): ``gui`` the
        person, ``script`` the admin token once OIDC is configured, ``api`` an API key."""
        if self.is_person:
            return "gui"
        return "api" if self.via_key else "script"

    @property
    def uuid(self) -> uuid.UUID:
        return uuid.UUID(self.id)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail={"code": "unauthorized", "message": "missing or invalid token"},
        headers={"WWW-Authenticate": "Bearer"},
    )


async def api_user(request: Request, db: AsyncSession = Depends(get_db)) -> CurrentUser:
    """Who is calling (:func:`_caller`). The connection goes back to the pool before the endpoint
    runs: most of them open a session of their own, and requests that each hold one connection and
    wait for a second stop the whole hub (live 2026-12-22). ``db`` stays usable, it takes a
    connection again when it is asked."""
    user = await _caller(request, db)
    await release(db)
    # models answer this request only from nodes the person may use (D157)
    set_job_context(user_id=user.uuid)
    return user


async def _caller(request: Request, db: AsyncSession) -> CurrentUser:
    """The person behind a request: the dev admin token (the seeded dev admin) or an API key
    (``tc_…``) of any user; revoked keys are rejected. Everything that needs "who is calling"
    depends on this, so OIDC can replace it later without touching the endpoints (stage 5). Until
    then other users exist for isolation (D20) and authenticate with API keys."""
    settings = services(request).settings
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie and settings.oidc_issuer:
        session_user = await user_of_session(db, cookie, settings)
        if session_user is not None:
            # a cookie goes along with a request another page makes: a change needs our own Origin
            if request.method not in SAFE_METHODS and not origin_ok(request.headers, settings):
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    detail={"code": "bad_origin", "message": "the request comes from another site"},
                )
            return session_user
    token = bearer_token(request.headers)
    if token is None:
        raise _unauthorized()
    limiter: AddressLimiter | None = getattr(services(request), "sign_ins", None)
    address = client_address(request.client)
    if limiter is not None and limiter.blocked(address):
        raise _too_many(limiter.retry_after(address))
    user = await user_of_token(db, token, settings.dev_admin_token, oidc=bool(settings.oidc_issuer))
    if user is None:
        if limiter is not None:
            limiter.record(address)
        raise _unauthorized()
    return user


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "code": "too_many_attempts",
            "message": f"too many failed sign-ins from this address, try again in {retry_after} s",
        },
        headers={"Retry-After": str(retry_after)},
    )


async def user_of_token(
    db: AsyncSession, token: str, expected: str | None, *, oidc: bool = False
) -> CurrentUser | None:
    """The user a bearer token stands for, or ``None``. Shared by :func:`api_user` and the
    WebSockets a browser opens (it cannot set a header there: the token is their first frame)."""
    if token.startswith(API_KEY_PREFIX):
        row = (
            await db.execute(
                select(ApiKey, User)
                .join(User, User.id == ApiKey.user_id)
                .where(ApiKey.key_hash == hash_secret(token), ApiKey.revoked_at.is_(None))
            )
        ).first()
        if row is None:
            return None
        key, user = row
        key.last_used_at = func.now()
        await db.commit()
        return CurrentUser(id=str(user.id), name=user.name, role=user.role, via_key=True)
    if not expected or not same_secret(token, expected):
        return None
    user = (await db.execute(select(User).where(User.id == DEV_ADMIN_ID))).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "dev admin missing, run migrations"
        )
    return CurrentUser(id=str(user.id), name=user.name, role=user.role, oidc=oidc)


def session_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def user_of_session(db: AsyncSession, value: str, settings: Any) -> CurrentUser | None:
    """The user of a sign-in session's cookie, or ``None`` (unknown, idle too long or past its
    end; an ended session is deleted)."""
    sid = session_hash(value)
    row = (
        await db.execute(
            select(SignInSession, User)
            .join(User, User.id == SignInSession.user_id)
            .where(SignInSession.id == sid)
        )
    ).first()
    if row is None:
        return None
    session, user = row
    now = datetime.now(UTC)
    idle = timedelta(hours=settings.session_idle_hours)
    if now >= session.expires_at or now - session.last_seen_at >= idle:
        await db.execute(delete(SignInSession).where(SignInSession.id == sid))
        await db.commit()
        return None
    if now - session.last_seen_at >= SEEN_EVERY:
        session.last_seen_at = now
        await db.commit()
    return CurrentUser(
        id=str(user.id),
        name=user.name,
        role=user.role,
        via_session=True,
        oidc=True,
        session_id=sid,
    )


def sign_in_check(
    sessionmaker: async_sessionmaker[AsyncSession], user: CurrentUser, token: str | None = None
) -> Callable[[], Awaitable[bool]] | None:
    """For a connection that stays open (a WebSocket, an event stream): a check that the sign-in it
    was opened with still holds. A session must still exist and not have run out (signed out,
    ended by the admin, #343); an API key (``token``) must not be revoked. ``None`` for the admin
    token, which changes only with a restart."""
    if user.via_session and user.session_id:
        session_id = user.session_id

        async def session_holds() -> bool:
            async with sessionmaker() as db:
                end = await db.scalar(
                    select(SignInSession.expires_at).where(SignInSession.id == session_id)
                )
            return end is not None and end > datetime.now(UTC)

        return session_holds
    if user.via_key and token:
        key_hash = hash_secret(token)

        async def key_holds() -> bool:
            async with sessionmaker() as db:
                found = await db.scalar(
                    select(ApiKey.id).where(
                        ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None)
                    )
                )
            return found is not None

        return key_holds
    return None


def hub_origin(settings: Any) -> str | None:
    """``scheme://host[:port]`` of the hub's public URL, or None when it is not set."""
    parts = urllib.parse.urlsplit(settings.public_url or "")
    if parts.scheme not in ("https", "http") or not parts.hostname:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname.lower()
    if ":" in host:  # an IPv6 literal keeps its brackets
        host = f"[{host}]"
    # the browser leaves the scheme's default port out of Origin
    default = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")


def origin_ok(headers: Mapping[str, str], settings: Any) -> bool:
    """The request names the hub's own origin (``Origin``; a request without one is refused)."""
    expected = hub_origin(settings)
    origin = (headers.get("origin") or "").strip().lower()
    return expected is not None and origin == expected


# The OpenAI-compatible gateway accepts the same callers.
gateway_user = api_user


async def require_admin(user: CurrentUser = Depends(api_user)) -> CurrentUser:
    """Admin API (nodes, pairing, hub settings): the dev token only. An API key never opens
    it, not even the key of an admin: keys sit in editor configs and scripts."""
    if user.via_key or not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "forbidden"})
    return user


async def page_user(user: CurrentUser = Depends(api_user)) -> CurrentUser:
    """What a person's open page asks for, whatever their role: a session or the admin token,
    never an API key."""
    if user.via_key:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "forbidden"})
    return user


async def admin_user(user: CurrentUser = Depends(api_user)) -> CurrentUser:
    """The steps around the issue programs, which start for an administrator only too
    (project_runs.check_program): the plan, the brief, a large task. Unlike :func:`require_admin`
    an administrator's API key passes; a route that needs the click asks :func:`person_user`."""
    if not user.is_admin:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "admin_only", "message": "only an administrator can do this"},
        )
    return user


# the tasks that may act with their owner's admin role: the person's own and the admin token's
# (D130); an API key's never do (D29)
ADMIN_TASKS = ("gui", "script")


def task_is_admin(role: str | None, via: str) -> bool:
    """May a task run with an admin's reach? Only its reads and the workshop's scratch copy: a
    change still waits for the person's click, whoever started the task."""
    return role == "admin" and via in ADMIN_TASKS


async def person_user(user: CurrentUser = Depends(api_user)) -> CurrentUser:
    """Endpoints that stand for the person's own click (D15, D83): not an API key, which an agent
    or a script could hold, and with OIDC only a sign-in session (:attr:`CurrentUser.is_person`)."""
    if not user.is_person:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "person_only", "message": "only the signed-in person can do this"},
        )
    return user


def _secret_bytes(value: str) -> bytes:
    """A client may send any text as its secret, half a surrogate pair (JSON's ``\\ud800``) too: it
    matches nothing, but it must not raise."""
    return value.encode("utf-8", "surrogatepass")


def same_secret(given: str, expected: str) -> bool:
    """Compared in constant time, as bytes: ``compare_digest`` refuses text that is not ASCII."""
    return hmac.compare_digest(_secret_bytes(given), _secret_bytes(expected))


def hash_secret(value: str) -> str:
    """SHA-256 is fine here: pairing codes are high-entropy random values."""
    return hashlib.sha256(_secret_bytes(value)).hexdigest()


def bearer_token(headers: Mapping[str, str]) -> str | None:
    """Extract the token from an ``Authorization: Bearer <token>`` header."""
    header = headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()
