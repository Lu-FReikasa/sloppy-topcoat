"""Sign-in with OIDC (D130) against a fake issuer: a local key pair, its JWKS and a token endpoint,
reached through the injectable fetch (no network)."""

from __future__ import annotations

import asyncio
import json
import time
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from starlette.websockets import WebSocketDisconnect

from tests.conftest import DEV_TOKEN, assert_clean_shutdown
from tests.users import make_user
from topcoat_hub import oidc
from topcoat_hub.api import voice as voice_api
from topcoat_hub.auth import SESSION_COOKIE, origin_ok
from topcoat_hub.config import Settings
from topcoat_hub.main import create_app
from topcoat_hub.oidc import pkce_challenge, safe_next
from topcoat_hub.ratelimit import AddressLimiter

ISSUER = "https://auth.example.lan/realms/topcoat"
HUB = "https://hub.example.lan"
CLIENT = "topcoat-hub"
JWKS = ISSUER + "/certs"
TOKEN = ISSUER + "/token"
AUTHORIZE = ISSUER + "/auth"
END = ISSUER + "/logout"


class FakeIssuer:
    """The issuer's discovery, keys and token endpoint; the ID token carries the nonce of the last
    login the test read from the redirect, plus whatever a test overrides."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        self.jwk = {**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}
        self.nonce = ""
        self.claims: dict[str, Any] = {}
        self.token_forms: list[dict[str, str]] = []

    def id_token(self) -> str:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": CLIENT,
            "azp": CLIENT,
            "sub": "sub-ada",
            "iat": now,
            "exp": now + 300,
            "nonce": self.nonce,
            "preferred_username": "ada",
            "resource_access": {CLIENT: {"roles": ["topcoat-user"]}},
        }
        claims.update(self.claims)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})

    async def __call__(
        self, method: str, url: str, form: dict[str, str] | None
    ) -> tuple[int, bytes]:
        if url == ISSUER + "/.well-known/openid-configuration":
            meta = {
                "issuer": ISSUER,
                "authorization_endpoint": AUTHORIZE,
                "token_endpoint": TOKEN,
                "jwks_uri": JWKS,
                "end_session_endpoint": END,
            }
            return 200, json.dumps(meta).encode()
        if url == JWKS:
            return 200, json.dumps({"keys": [self.jwk]}).encode()
        if url == TOKEN and method == "POST" and form is not None:
            self.token_forms.append(form)
            return 200, json.dumps({"id_token": self.id_token()}).encode()
        return 404, b"{}"


@pytest.fixture
def fake() -> FakeIssuer:
    return FakeIssuer()


@pytest.fixture
def oidc_settings(settings: Settings, tmp_path: Path) -> Settings:
    secret = tmp_path / "oidc_client_secret"
    secret.write_text("client-secret-for-tests\n")
    settings.oidc_issuer = ISSUER
    settings.oidc_client_id = CLIENT
    settings.oidc_client_secret_file = secret
    settings.public_url = HUB
    return settings


@pytest.fixture
def hub(oidc_settings: Settings, fake: FakeIssuer) -> Iterator[TestClient]:
    app = create_app(oidc_settings)
    with TestClient(app, base_url=HUB) as c:
        app.state.oidc.fetch = fake
        yield c
    assert_clean_shutdown(oidc_settings.database_url)


def sign_in(c: TestClient, fake: FakeIssuer, next_path: str = "/x") -> Any:
    r = c.get("/api/auth/login", params={"next": next_path}, follow_redirects=False)
    assert r.status_code == 302, r.text
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)
    fake.nonce = query["nonce"][0]
    sign_in.challenge = query["code_challenge"][0]  # type: ignore[attr-defined]
    return c.get(
        "/api/auth/callback",
        params={"state": query["state"][0], "code": "the-code"},
        follow_redirects=False,
    )


def error_of(response: Any) -> str | None:
    location = response.headers.get("location", "")
    return urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("signin_error", [None])[
        0
    ]


def users(db_url: str) -> list[tuple[str, str, str | None]]:
    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            return [
                tuple(r)
                for r in conn.execute(
                    text("SELECT name, role, oidc_subject FROM users ORDER BY created_at")
                )
            ]
    finally:
        engine.dispose()


def test_a_good_sign_in_opens_a_session_the_api_accepts(hub: TestClient, fake: FakeIssuer) -> None:
    r = sign_in(hub, fake)
    assert r.status_code == 302 and r.headers["location"] == "/x"
    cookie = r.headers["set-cookie"]
    assert "__Host-topcoat_session=" in cookie
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
    me = hub.get("/api/me")
    assert me.status_code == 200, me.text
    assert me.json()["name"] == "ada" and me.json()["role"] == "user"
    # the code was exchanged with the client's secret and the PKCE verifier of this login
    form = fake.token_forms[-1]
    assert form["client_secret"] == "client-secret-for-tests"
    assert pkce_challenge(form["code_verifier"]) == sign_in.challenge  # type: ignore[attr-defined]
    assert ("ada", "user", f"{ISSUER} sub-ada") in users(hub.app.state.settings.database_url)


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-client"},
        {"iss": "https://other.example.lan/realms/x"},
        {"nonce": "not-this-login"},
        {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
        {"azp": "another-client"},
    ],
    ids=["aud", "iss", "nonce", "expired", "azp"],
)
def test_a_token_that_does_not_fit_is_refused(
    hub: TestClient, fake: FakeIssuer, claims: dict[str, Any]
) -> None:
    fake.claims = claims
    r = sign_in(hub, fake)
    assert error_of(r) == "bad_token"
    assert "__Host-topcoat_session=" not in r.headers.get("set-cookie", "")
    assert hub.get("/api/me").status_code == 401


def test_a_token_signed_with_another_key_is_refused(hub: TestClient, fake: FakeIssuer) -> None:
    fake.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert error_of(sign_in(hub, fake)) == "bad_token"


def test_a_login_is_used_once(hub: TestClient, fake: FakeIssuer) -> None:
    r = hub.get("/api/auth/login", follow_redirects=False)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)
    fake.nonce = query["nonce"][0]
    handle = hub.cookies.get("__Host-topcoat_login")
    params = {"state": query["state"][0], "code": "c"}
    first = hub.get("/api/auth/callback", params=params, follow_redirects=False)
    assert error_of(first) is None
    hub.cookies.set("__Host-topcoat_login", handle, domain="hub.example.lan")
    again = hub.get("/api/auth/callback", params=params, follow_redirects=False)
    assert error_of(again) == "login_expired"


@pytest.mark.parametrize("state", ["forged", "gefälscht"])
def test_another_state_is_refused(hub: TestClient, fake: FakeIssuer, state: str) -> None:
    hub.get("/api/auth/login", follow_redirects=False)
    r = hub.get("/api/auth/callback", params={"state": state, "code": "c"}, follow_redirects=False)
    assert error_of(r) == "bad_state"


def test_next_stays_on_the_hub() -> None:
    assert safe_next("/w/chat?x=1") == "/w/chat?x=1"
    for foreign in ("//evil.example", "https://evil.example/", "/\\evil.example", "x", "", None):
        assert safe_next(foreign) == "/"


def test_a_sign_in_without_a_role_for_topcoat_is_refused(hub: TestClient, fake: FakeIssuer) -> None:
    fake.claims = {"resource_access": {CLIENT: {"roles": ["something-else"]}}}
    assert error_of(sign_in(hub, fake)) == "no_role"
    assert all(u[2] is None for u in users(hub.app.state.settings.database_url))


def test_a_change_with_the_cookie_needs_the_hubs_origin(hub: TestClient, fake: FakeIssuer) -> None:
    sign_in(hub, fake)
    body = {"language": "de"}
    assert hub.put("/api/me/language", json=body).status_code == 403  # no Origin
    other = {"origin": "https://evil.example"}
    assert hub.put("/api/me/language", json=body, headers=other).status_code == 403
    own = {"origin": HUB}
    assert hub.put("/api/me/language", json=body, headers=own).status_code == 200
    assert hub.get("/api/me").status_code == 200  # reading needs no Origin


def test_with_oidc_the_admin_token_is_not_the_persons_click(
    hub: TestClient, fake: FakeIssuer
) -> None:
    token = {"Authorization": f"Bearer {DEV_TOKEN}"}
    # still the admin for scripts
    assert hub.get("/api/me", headers=token).json()["role"] == "admin"
    # but a click that only the person makes is refused
    r = hub.delete("/api/auth/sessions", headers=token)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "person_only"
    sign_in(hub, fake)
    assert hub.delete("/api/auth/sessions", headers={"origin": HUB}).status_code == 204
    assert hub.get("/api/me").status_code == 401  # signed out everywhere


def open_stream(c: TestClient, headers: list[tuple[bytes, bytes]]) -> int:
    """The status ``GET /api/stream`` answers with; the page leaves at once (the client of the
    tests would wait for the end of the stream)."""
    status: list[int] = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": "/api/stream",
        "raw_path": b"/api/stream",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), *headers],
        "client": ("testclient", 50000),
        "server": ("testserver", 443),
        "state": {},
    }

    async def receive() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            status.append(message["status"])

    assert c.portal is not None
    c.portal.call(c.app, scope, receive, send)
    return status[0]


def test_a_page_without_the_admin_role_opens_the_live_stream_a_key_does_not(
    hub: TestClient, fake: FakeIssuer, clean_db: str
) -> None:
    """A page of a person who is no admin said "hub not reachable" for ever: the stream was 403."""
    sign_in(hub, fake)
    assert hub.get("/api/me").json()["role"] == "user"
    cookie = hub.cookies.get(SESSION_COOKIE)
    assert open_stream(hub, [(b"cookie", f"{SESSION_COOKIE}={cookie}".encode())]) == 200
    _, key = make_user(clean_db, "with-a-key")
    assert open_stream(hub, [(b"authorization", key["Authorization"].encode())]) == 403


def test_the_admin_row_is_linked_only_to_the_subject_set_by_hand(
    hub: TestClient, fake: FakeIssuer
) -> None:
    settings = hub.app.state.settings
    fake.claims = {"sub": "sub-owner", "resource_access": {CLIENT: {"roles": ["topcoat-admin"]}}}
    # without the setting an admin gets a new row of their own
    assert error_of(sign_in(hub, fake)) is None
    rows = users(settings.database_url)
    assert ("ada", "admin", f"{ISSUER} sub-owner") in rows
    # with it, that subject is the existing admin row
    settings.oidc_admin_subject = "sub-boss"
    fake.claims = {"sub": "sub-boss", "resource_access": {CLIENT: {"roles": ["topcoat-admin"]}}}
    hub.cookies.clear()
    assert error_of(sign_in(hub, fake)) is None
    me = hub.get("/api/me").json()
    assert me["id"] == "00000000-0000-4000-8000-000000000001"
    # a later change of the setting does not move the row to someone else
    settings.oidc_admin_subject = "sub-mallory"
    fake.claims = {"sub": "sub-mallory", "resource_access": {CLIENT: {"roles": ["topcoat-admin"]}}}
    hub.cookies.clear()
    assert error_of(sign_in(hub, fake)) == "admin_taken"


def test_the_admin_row_is_not_linked_without_the_admin_role(
    hub: TestClient, fake: FakeIssuer
) -> None:
    # linking with the user role would turn the admin row (and the admin token) into a user
    hub.app.state.settings.oidc_admin_subject = "sub-ada"
    assert error_of(sign_in(hub, fake)) == "admin_role_missing"
    token = {"Authorization": f"Bearer {DEV_TOKEN}"}
    assert hub.get("/api/me", headers=token).json()["role"] == "admin"
    assert all(subject is None for _, _, subject in users(hub.app.state.settings.database_url))


def test_a_flood_of_logins_does_not_lock_out_a_new_one(
    hub: TestClient, fake: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oidc, "MAX_PENDING", 3)
    for _ in range(5):
        hub.get("/api/auth/login", follow_redirects=False)
    assert error_of(sign_in(hub, fake)) is None
    assert len(hub.app.state.oidc._logins) <= 3


def test_a_flood_from_one_address_pushes_out_only_its_own_logins(
    fake: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oidc, "MAX_PENDING", 6)
    monkeypatch.setattr(oidc, "MAX_PENDING_PER_ADDRESS", 3)
    issuer = oidc.Issuer(
        issuer=ISSUER,
        client_id=CLIENT,
        client_secret="s",
        redirect_uri=HUB + "/api/auth/callback",
        fetch=fake,
    )

    async def flood() -> None:
        await issuer.start("/", "10.0.0.2")  # the person
        for _ in range(20):  # one address
            await issuer.start("/", "10.0.0.9")
        for n in range(10, 14):  # a few more, each with one start
            await issuer.start("/", f"10.0.0.{n}")

    asyncio.run(flood())
    addresses = [login.address for login in issuer._logins.values()]
    assert addresses.count("10.0.0.2") == 1  # still waiting: its callback works
    assert addresses.count("10.0.0.9") <= 3
    assert len(addresses) <= 6


def test_endpoints_of_the_discovery_document_must_be_https(fake: FakeIssuer) -> None:
    async def plain_keys(method: str, url: str, form: dict[str, str] | None) -> tuple[int, bytes]:
        status, body = await fake(method, url, form)
        if url.endswith("/.well-known/openid-configuration"):
            meta = json.loads(body)
            meta["jwks_uri"] = "http://auth.example.lan/certs"
            body = json.dumps(meta).encode()
        return status, body

    issuer = oidc.Issuer(
        issuer=ISSUER,
        client_id=CLIENT,
        client_secret="s",
        redirect_uri=HUB + "/api/auth/callback",
        fetch=plain_keys,
    )
    with pytest.raises(oidc.OidcError) as refused:
        asyncio.run(issuer.metadata())
    assert refused.value.code == "issuer_error"


def test_starting_logins_is_limited_per_address(hub: TestClient) -> None:
    hub.app.state.login_starts = AddressLimiter(2, 60.0)
    for _ in range(2):
        r = hub.get("/api/auth/login", follow_redirects=False)
        assert r.headers["location"].startswith(AUTHORIZE)
    refused = hub.get("/api/auth/login", follow_redirects=False)
    assert error_of(refused) == "too_many_attempts"


@pytest.mark.parametrize(
    ("public_url", "origin", "ok"),
    [
        ("https://hub.example.lan", "https://hub.example.lan", True),
        ("https://hub.example.lan:443/", "https://hub.example.lan", True),
        ("https://HUB.example.lan:8443/topcoat", "https://hub.example.lan:8443", True),
        ("https://hub.example.lan:8443", "https://hub.example.lan", False),
        ("https://hub.example.lan", "http://hub.example.lan", False),
        ("", "https://hub.example.lan", False),
    ],
)
def test_the_hubs_origin_leaves_out_the_default_port(
    oidc_settings: Settings, public_url: str, origin: str, ok: bool
) -> None:
    oidc_settings.public_url = public_url
    assert origin_ok({"origin": origin}, oidc_settings) is ok


def test_the_role_follows_the_token_at_every_sign_in(hub: TestClient, fake: FakeIssuer) -> None:
    fake.claims = {"resource_access": {CLIENT: {"roles": ["topcoat-admin"]}}}
    sign_in(hub, fake)
    assert hub.get("/api/me").json()["role"] == "admin"
    hub.cookies.clear()
    fake.claims = {}
    sign_in(hub, fake)
    assert hub.get("/api/me").json()["role"] == "user"


def test_logout_ends_the_session_and_names_the_issuers_logout(
    hub: TestClient, fake: FakeIssuer
) -> None:
    sign_in(hub, fake)
    r = hub.post("/api/auth/logout", headers={"origin": HUB})
    assert r.status_code == 200
    end = r.json()["end_session_url"]
    assert end.startswith(END + "?") and "post_logout_redirect_uri=" in end
    # the route builds its own response (to delete the cookie): the documented model is not
    # checked by FastAPI, so the test holds the answer to it
    from topcoat_hub.api.signin_answers import LoggedOut

    assert LoggedOut.model_validate(r.json()).model_dump() == r.json()
    assert hub.get("/api/me").status_code == 401


def test_the_sessions_list_marks_this_browsers_sign_in(hub: TestClient, fake: FakeIssuer) -> None:
    sign_in(hub, fake)
    r = hub.get("/api/auth/sessions")
    assert r.status_code == 200, r.text
    [only] = r.json()
    assert only["current"] is True and only["last_seen_at"] and only["expires_at"]
    assert set(only) == {"created_at", "last_seen_at", "expires_at", "user_agent", "current"}


def test_an_idle_session_ends(hub: TestClient, fake: FakeIssuer) -> None:
    sign_in(hub, fake)
    engine = create_engine(hub.app.state.settings.database_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE sessions SET last_seen_at = now() - interval '13 hours'"))
    finally:
        engine.dispose()
    assert hub.get("/api/me").status_code == 401
    engine = create_engine(hub.app.state.settings.database_url)
    try:
        with engine.connect() as conn:  # the ended session is gone
            assert conn.execute(text("SELECT count(*) FROM sessions")).scalar() == 0
    finally:
        engine.dispose()


def test_without_an_issuer_nothing_changes(client: TestClient) -> None:
    assert client.get("/api/auth/config").json() == {"oidc": False}
    assert client.get("/api/auth/login", follow_redirects=False).status_code == 404
    # the admin token is still the person's click
    token = {"Authorization": f"Bearer {DEV_TOKEN}"}
    assert client.delete("/api/auth/sessions", headers=token).status_code == 204


def test_the_voice_socket_takes_the_session_from_our_own_page(
    hub: TestClient, fake: FakeIssuer
) -> None:
    sign_in(hub, fake)
    cookie = "__Host-topcoat_session=" + str(hub.cookies.get("__Host-topcoat_session"))
    with hub.websocket_connect("/api/voice/ws", headers={"origin": HUB, "cookie": cookie}) as ws:
        assert ws.receive_json()["type"] == "ready"  # no sign-in frame needed
    # another site's page gets no session: it must send a token, and "x" is none
    foreign = {"origin": "https://evil.example", "cookie": cookie}
    with hub.websocket_connect("/api/voice/ws", headers=foreign) as ws:
        ws.send_text(json.dumps({"type": "auth", "token": "x"}))
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401


def test_the_voice_socket_closes_once_its_session_has_ended(
    hub: TestClient, fake: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_api, "RECHECK_SECONDS", 0.05)
    sign_in(hub, fake)
    cookie = "__Host-topcoat_session=" + str(hub.cookies.get("__Host-topcoat_session"))
    with hub.websocket_connect("/api/voice/ws", headers={"origin": HUB, "cookie": cookie}) as ws:
        assert ws.receive_json()["type"] == "ready"
        time.sleep(0.2)  # several checks while the session holds: the socket stays
        ws.send_text(json.dumps({"type": "ping"}))
        assert ws.receive_json() == {"type": "pong"}
        assert hub.delete("/api/auth/sessions", headers={"origin": HUB}).status_code == 204
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401
