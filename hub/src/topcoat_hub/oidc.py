"""Sign-in with OIDC (D130): authorization code with PKCE, the hub as a confidential client.

The hub talks only to the configured issuer (a host in the LAN, e.g. a Keycloak realm): its
discovery document, its keys (JWKS) and its token endpoint. Nothing else leaves the hub here, and
no data of a person is sent: the code, the PKCE verifier and the client's own credentials.

HTTP goes through an injectable ``Fetch`` so the tests run a fake issuer without a network.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jwt

log = logging.getLogger(__name__)

# what the hub keeps of a login between the redirect to the issuer and the way back
LOGIN_SECONDS = 600
# at most this many logins wait at once (a page that is opened and left counts until it ends), and
# at most MAX_PENDING_PER_ADDRESS of one address: when full, the address with the most waiting
# logins gives way, so a flood from one address pushes out only its own
MAX_PENDING = 1000
MAX_PENDING_PER_ADDRESS = 20
# the issuer's documents are fetched again after this long; unknown key ids at most once a minute
METADATA_SECONDS = 3600
KEYS_RETRY_SECONDS = 60
TIMEOUT = 10.0
# clock skew allowed on exp/iat/nbf
LEEWAY = 60
ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512")

# method, url, form fields (a POST) -> status, body
Fetch = Callable[[str, str, dict[str, str] | None], Awaitable[tuple[int, bytes]]]


class OidcError(Exception):
    """A sign-in that cannot go on; ``code`` names why (shown to the person as a short line)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def urllib_fetch(ca_file: Path | None) -> Fetch:
    """The default ``Fetch``: urllib in a thread, TLS checked (a LAN CA from ``ca_file``)."""
    context = ssl.create_default_context(cafile=str(ca_file) if ca_file else None)

    def call(method: str, url: str, form: dict[str, str] | None) -> tuple[int, bytes]:
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        req = urllib.request.Request(  # noqa: S310  (https URL of the configured issuer)
            url,
            data=data,
            method=method,
            headers={"Accept": "application/json"}
            | ({"Content-Type": "application/x-www-form-urlencoded"} if data else {}),
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=context) as resp:  # noqa: S310
                return resp.status, resp.read(1_000_000)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(100_000)

    async def fetch(method: str, url: str, form: dict[str, str] | None) -> tuple[int, bytes]:
        try:
            return await asyncio.to_thread(call, method, url, form)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise OidcError(
                "issuer_unreachable", f"the sign-in service did not answer: {exc}"
            ) from exc

    return fetch


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def pkce_challenge(verifier: str) -> str:
    """S256: base64url(SHA-256(verifier)) without padding (RFC 7636)."""
    return _b64(hashlib.sha256(verifier.encode()).digest())


def safe_next(value: str | None) -> str:
    """Where to go after the sign-in: a path of this hub only (``/…``, not ``//host`` or
    ``/\\host``), anything else is ``/``."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")):
        return "/"
    if any(c in value for c in "\r\n\t") or "\\" in value:
        return "/"
    return value[:2000]


@dataclass
class Login:
    """What the hub keeps of one login until the issuer sends the person back."""

    state: str
    nonce: str
    verifier: str
    next: str
    started: float
    address: str = "?"


@dataclass(frozen=True)
class Identity:
    """A verified sign-in: who it is and which of the hub's roles the token carries."""

    subject: str  # "<iss> <sub>"
    sub: str
    name: str
    roles: frozenset[str]


@dataclass
class Issuer:
    """The configured issuer: discovery, keys, the code exchange and the ID-token check."""

    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    fetch: Fetch
    clock: Callable[[], float] = time.time
    _metadata: dict[str, Any] | None = None
    _metadata_at: float = 0.0
    _keys: dict[str, Any] = field(default_factory=dict)
    _keys_at: float = 0.0
    _logins: dict[str, Login] = field(default_factory=dict)

    # --- the issuer's documents ---------------------------------------------------------------

    async def _json(self, method: str, url: str, form: dict[str, str] | None = None) -> Any:
        status, body = await self.fetch(method, url, form)
        try:
            data = json.loads(body or b"null")
        except ValueError:
            data = None
        if status != 200 or not isinstance(data, dict):
            raise OidcError("issuer_error", f"the sign-in service answered {status} at {url}")
        return data

    async def metadata(self) -> dict[str, Any]:
        now = self.clock()
        if self._metadata is None or now - self._metadata_at > METADATA_SECONDS:
            url = self.issuer.rstrip("/") + "/.well-known/openid-configuration"
            data = await self._json("GET", url)
            if data.get("issuer") != self.issuer:
                raise OidcError("issuer_mismatch", "the discovery document names another issuer")
            for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
                if not isinstance(data.get(key), str) or not data[key].startswith("https://"):
                    raise OidcError("issuer_error", f"the discovery document has no https {key}")
            self._metadata, self._metadata_at = data, now
        return self._metadata

    async def _key(self, kid: str | None) -> Any:
        if kid not in self._keys and self.clock() - self._keys_at > KEYS_RETRY_SECONDS:
            meta = await self.metadata()
            jwks = await self._json("GET", meta["jwks_uri"])
            keys: dict[str, Any] = {}
            for entry in jwks.get("keys") or []:
                if not isinstance(entry, dict) or entry.get("use", "sig") != "sig":
                    continue
                try:
                    keys[entry.get("kid")] = jwt.PyJWK(entry).key
                except (jwt.PyJWKError, jwt.InvalidKeyError):
                    continue
            self._keys, self._keys_at = keys, self.clock()
        if kid not in self._keys:
            raise OidcError("bad_token", "the token is signed with a key the issuer does not list")
        return self._keys[kid]

    # --- one login --------------------------------------------------------------------------------

    async def start(self, next_path: str | None, address: str = "?") -> tuple[str, str]:
        """A new login from ``address``: ``(the issuer's URL to send the browser to, the handle for
        the cookie)``."""
        meta = await self.metadata()
        now = self.clock()
        self._logins = {k: v for k, v in self._logins.items() if now - v.started < LOGIN_SECONDS}
        # anyone can open a login: when too many wait, a login gives way instead of every new one
        # being refused: the oldest of this address, or, when all are full, the oldest of the
        # address that holds the most (dicts keep their insertion order)
        own = [k for k, v in self._logins.items() if v.address == address]
        while len(own) >= MAX_PENDING_PER_ADDRESS:
            del self._logins[own.pop(0)]
        while len(self._logins) >= MAX_PENDING:
            counts = Counter(v.address for v in self._logins.values())
            busiest = counts.most_common(1)[0][0]
            oldest = next(k for k, v in self._logins.items() if v.address == busiest)
            del self._logins[oldest]
        handle = secrets.token_urlsafe(32)
        login = Login(
            state=secrets.token_urlsafe(24),
            nonce=secrets.token_urlsafe(24),
            verifier=secrets.token_urlsafe(48),
            next=safe_next(next_path),
            started=now,
            address=address,
        )
        self._logins[_digest(handle)] = login
        query = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": "openid profile",
                "state": login.state,
                "nonce": login.nonce,
                "code_challenge": pkce_challenge(login.verifier),
                "code_challenge_method": "S256",
            }
        )
        sep = "&" if "?" in meta["authorization_endpoint"] else "?"
        return f"{meta['authorization_endpoint']}{sep}{query}", handle

    async def finish(
        self, handle: str | None, state: str | None, code: str | None
    ) -> tuple[Identity, str]:
        """The way back from the issuer: ``(the verified identity, where to go next)``. A login is
        used once: a second callback with the same handle finds nothing."""
        login = self._logins.pop(_digest(handle), None) if handle else None
        if login is None or self.clock() - login.started >= LOGIN_SECONDS:
            raise OidcError("login_expired", "this sign-in is unknown or too old, start again")
        if not state or not secrets.compare_digest(state, login.state):
            raise OidcError("bad_state", "the sign-in came back with another state")
        if not code:
            raise OidcError("no_code", "the sign-in service sent no code")
        meta = await self.metadata()
        tokens = await self._json(
            "POST",
            meta["token_endpoint"],
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code_verifier": login.verifier,
            },
        )
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str):
            raise OidcError("bad_token", "the sign-in service sent no ID token")
        return await self.verify(id_token, login.nonce), login.next

    async def verify(self, id_token: str, nonce: str) -> Identity:
        """Signature (a key from the issuer's JWKS), ``iss``, ``aud``, ``exp``/``iat``, ``nonce``
        and ``azp`` (when present, or when there is more than one audience)."""
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise OidcError("bad_token", "the ID token cannot be read") from exc
        if header.get("alg") not in ALGORITHMS:
            raise OidcError("bad_token", "the ID token uses an algorithm the hub does not accept")
        key = await self._key(header.get("kid"))
        try:
            claims = jwt.decode(
                id_token,
                key,
                algorithms=list(ALGORITHMS),
                audience=self.client_id,
                issuer=self.issuer,
                leeway=LEEWAY,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise OidcError("bad_token", f"the ID token is not valid: {exc}") from exc
        if not isinstance(claims.get("nonce"), str) or not secrets.compare_digest(
            claims["nonce"], nonce
        ):
            raise OidcError("bad_token", "the ID token belongs to another sign-in (nonce)")
        aud = claims.get("aud")
        azp = claims.get("azp")
        several = isinstance(aud, list) and len(aud) > 1
        if (several or azp is not None) and azp != self.client_id:
            raise OidcError("bad_token", "the ID token was issued to another client (azp)")
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub:
            raise OidcError("bad_token", "the ID token has no subject")
        access = claims.get("resource_access")
        client = access.get(self.client_id) if isinstance(access, dict) else None
        roles = client.get("roles") if isinstance(client, dict) else None
        name = claims.get("preferred_username") or claims.get("name") or sub
        return Identity(
            subject=f"{self.issuer} {sub}",
            sub=sub,
            name=str(name)[:80],
            roles=frozenset(r for r in roles or [] if isinstance(r, str)),
        )

    async def end_session_url(self, post_logout: str) -> str | None:
        """Where the browser ends the sign-in at the issuer too (RP-initiated logout), or None."""
        try:
            meta = await self.metadata()
        except OidcError:
            return None
        end = meta.get("end_session_endpoint")
        if not isinstance(end, str):
            return None
        query = urllib.parse.urlencode(
            {"client_id": self.client_id, "post_logout_redirect_uri": post_logout}
        )
        return f"{end}{'&' if '?' in end else '?'}{query}"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def issuer_of(settings: Any, fetch: Fetch | None = None) -> Issuer | None:
    """The configured issuer, or None when OIDC is off. Raises ``ValueError`` on a setting that
    cannot work (the hub does not start with it)."""
    if not settings.oidc_issuer:
        return None
    if not settings.public_url.startswith("https://"):
        raise ValueError("TOPCOAT_OIDC_ISSUER needs TOPCOAT_PUBLIC_URL with https://")
    if not settings.oidc_issuer.startswith("https://"):
        raise ValueError("TOPCOAT_OIDC_ISSUER must be an https:// URL")
    path = settings.oidc_client_secret_file
    secret = path.read_text(encoding="utf-8").strip() if path and path.is_file() else ""
    if not secret:
        raise ValueError("TOPCOAT_OIDC_CLIENT_SECRET_FILE is missing or empty")
    return Issuer(
        issuer=settings.oidc_issuer,
        client_id=settings.oidc_client_id,
        client_secret=secret,
        redirect_uri=settings.public_url.rstrip("/") + "/api/auth/callback",
        fetch=fetch or urllib_fetch(settings.oidc_ca_file),
    )
