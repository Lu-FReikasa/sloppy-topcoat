# ruff: noqa: F811  (the fixtures of test_oidc_sign_in are imported and used by name)
"""The admin ends a person's sign-in sessions (#343): after a role is taken away at the issuer, the
person's sessions would keep the old role until they end."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from tests.conftest import DEV_TOKEN
from tests.test_oidc_sign_in import (  # noqa: F401
    CLIENT,
    HUB,
    FakeIssuer,
    fake,
    hub,
    oidc_settings,
    sign_in,
)
from topcoat_hub.auth import SESSION_COOKIE

OWN = {"origin": HUB}
ADMIN = {
    "sub": "sub-boss",
    "preferred_username": "boss",
    "resource_access": {CLIENT: {"roles": ["topcoat-admin"]}},
}


def signed_in(c: TestClient, fake: FakeIssuer, claims: dict[str, object]) -> str:
    """Signs in with ``claims`` in a fresh cookie jar; the session cookie's value."""
    c.cookies.clear()
    fake.claims = claims
    sign_in(c, fake)
    value = c.cookies.get(SESSION_COOKIE)
    assert value
    return value


def use(c: TestClient, value: str) -> None:
    c.cookies.clear()
    c.cookies.set(SESSION_COOKIE, value, domain="hub.example.lan")


def people(c: TestClient) -> dict[str, dict[str, object]]:
    r = c.get("/api/ui/users")
    assert r.status_code == 200, r.text
    return {u["name"]: u for u in r.json()["users"]}


def test_the_admin_ends_every_session_of_a_person(hub: TestClient, fake: FakeIssuer) -> None:
    ada_one = signed_in(hub, fake, {})
    ada_two = signed_in(hub, fake, {})  # a second browser
    boss = signed_in(hub, fake, ADMIN)
    ada = people(hub)["ada"]
    assert ada["sessions"] == 2 and people(hub)["boss"]["sessions"] == 1

    r = hub.delete(f"/api/auth/users/{ada['id']}/sessions", headers=OWN)
    assert r.status_code == 200 and r.json() == {"ended": 2}
    assert people(hub)["ada"]["sessions"] == 0
    assert hub.get("/api/me").json()["name"] == "boss"  # the admin's own session stays
    for value in (ada_one, ada_two):
        use(hub, value)
        assert hub.get("/api/me").status_code == 401
    use(hub, boss)
    # the person signs in again and gets a session (with the role the issuer gives now)
    signed_in(hub, fake, {})
    assert hub.get("/api/me").json()["name"] == "ada"


def test_a_person_cannot_end_someone_elses_sessions(hub: TestClient, fake: FakeIssuer) -> None:
    signed_in(hub, fake, ADMIN)
    boss_id = people(hub)["boss"]["id"]
    signed_in(hub, fake, {})
    r = hub.delete(f"/api/auth/users/{boss_id}/sessions", headers=OWN)
    assert r.status_code == 403
    assert hub.get("/api/me").status_code == 200


def test_a_script_with_the_admin_token_may_end_them_and_unknown_people_are_refused(
    hub: TestClient, fake: FakeIssuer
) -> None:
    ada = signed_in(hub, fake, {})
    hub.cookies.clear()
    token = {"Authorization": f"Bearer {DEV_TOKEN}"}
    ada_id = people_with_token(hub, token)["ada"]["id"]
    r = hub.delete(f"/api/auth/users/{uuid.uuid4()}/sessions", headers=token)
    assert r.status_code == 404
    r = hub.delete(f"/api/auth/users/{ada_id}/sessions", headers=token)
    assert r.json() == {"ended": 1}
    use(hub, ada)
    assert hub.get("/api/me").status_code == 401


def test_ending_the_admins_own_sessions_clears_this_browsers_cookie(
    hub: TestClient, fake: FakeIssuer
) -> None:
    signed_in(hub, fake, ADMIN)
    boss_id = people(hub)["boss"]["id"]
    r = hub.delete(f"/api/auth/users/{boss_id}/sessions", headers=OWN)
    assert r.json() == {"ended": 1}
    assert SESSION_COOKIE in r.headers.get("set-cookie", "")
    assert hub.get("/api/me").status_code == 401


def people_with_token(c: TestClient, token: dict[str, str]) -> dict[str, dict[str, object]]:
    r = c.get("/api/ui/users", headers=token)
    assert r.status_code == 200, r.text
    return {u["name"]: u for u in r.json()["users"]}
