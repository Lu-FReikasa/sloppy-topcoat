# ruff: noqa: F811  (the fixtures of test_oidc_sign_in are imported and used by name)
"""A one-time nonce per approval card (D130, S1 PR 3): with a sign-in session the confirming click
must send the nonce the hub gave for exactly that card."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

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

OWN = {"origin": HUB}


def nonce(c: TestClient, kind: str, target: str) -> str:
    r = c.post(f"/api/auth/cards/{kind}/{target}/nonce", headers=OWN)
    assert r.status_code == 200, r.text
    return r.json()["nonce"]


REFUSED = "card_nonce"
PASSED = "past the card"  # the click got past the nonce; the proposal itself is refused after it


def execute(c: TestClient, proposal: str, value: str | None) -> str:
    headers = dict(OWN) | ({"x-card-nonce": value} if value else {})
    r = c.post(f"/api/agent/proposals/{proposal}/execute", headers=headers)
    assert r.status_code >= 400  # no such proposal (and proposals are off in the tests)
    return REFUSED if r.json()["detail"].get("code") == REFUSED else PASSED


def test_a_click_needs_the_nonce_of_its_card_once(hub: TestClient, fake: FakeIssuer) -> None:
    sign_in(hub, fake)
    proposal = str(uuid.uuid4())
    assert execute(hub, proposal, None) == REFUSED  # no nonce
    value = nonce(hub, "proposal", proposal)
    # the nonce lets the click through to the proposal's own checks
    assert execute(hub, proposal, value) == PASSED
    assert execute(hub, proposal, value) == REFUSED  # used up
    # another card's nonce does not fit: another target, another kind
    assert execute(hub, proposal, nonce(hub, "proposal", str(uuid.uuid4()))) == REFUSED
    assert execute(hub, proposal, nonce(hub, "handover", proposal)) == REFUSED


def test_an_ended_nonce_or_one_of_another_session_is_refused(
    hub: TestClient, fake: FakeIssuer
) -> None:
    sign_in(hub, fake)
    proposal = str(uuid.uuid4())
    old = nonce(hub, "proposal", proposal)
    engine = create_engine(hub.app.state.settings.database_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE card_nonces SET expires_at = now() - interval '1 second'"))
    finally:
        engine.dispose()
    assert execute(hub, proposal, old) == REFUSED
    mine = nonce(hub, "proposal", proposal)
    hub.cookies.clear()
    sign_in(hub, fake)  # the same person, another session
    assert execute(hub, proposal, mine) == REFUSED


def test_unknown_cards_have_no_nonce_and_a_token_gets_none(
    hub: TestClient, fake: FakeIssuer
) -> None:
    token = {"Authorization": f"Bearer {DEV_TOKEN}"}
    r = hub.post(f"/api/auth/cards/proposal/{uuid.uuid4()}/nonce", headers=token)
    assert r.json() == {"nonce": None, "expires_at": None}
    sign_in(hub, fake)
    assert hub.post("/api/auth/cards/anything/x/nonce", headers=OWN).status_code == 404


def test_without_oidc_a_click_needs_no_nonce(client: TestClient) -> None:
    token = {"Authorization": f"Bearer {DEV_TOKEN}"}
    r = client.post(f"/api/agent/proposals/{uuid.uuid4()}/execute", headers=token)
    assert r.json()["detail"]["code"] != REFUSED  # refused later, by the proposal's own checks


def test_the_workshop_scope_card_needs_its_nonce(hub: TestClient, fake: FakeIssuer) -> None:
    fake.claims = {"resource_access": {CLIENT: {"roles": ["topcoat-admin"]}}}
    sign_in(hub, fake)
    node = str(uuid.uuid4())

    def give(value: str | None) -> str:
        headers = dict(OWN) | ({"x-card-nonce": value} if value else {})
        r = hub.post(f"/api/project/nodes/{node}/workshop-scope", headers=headers)
        assert r.status_code >= 400, r.text  # no such large task
        return REFUSED if r.json()["detail"].get("code") == REFUSED else PASSED

    assert give(None) == REFUSED
    assert give(nonce(hub, "mandate", node)) == REFUSED  # another card's kind
    assert give(nonce(hub, "workshop_scope", node)) == PASSED


def test_two_clicks_at_once_use_a_nonce_once(hub: TestClient, fake: FakeIssuer) -> None:
    import asyncio

    from topcoat_hub import card_nonce
    from topcoat_hub.auth import CurrentUser

    sign_in(hub, fake)
    proposal = str(uuid.uuid4())
    value = nonce(hub, "proposal", proposal)
    engine = create_engine(hub.app.state.settings.database_url)
    try:
        with engine.begin() as conn:
            user_id, session_id = conn.execute(
                text("SELECT user_id, session_id FROM card_nonces")
            ).one()
    finally:
        engine.dispose()
    user = CurrentUser(
        id=str(user_id), name="ada", role="user", via_session=True, session_id=session_id
    )
    maker = hub.app.state.sessionmaker

    async def one() -> bool:
        async with maker() as db:
            return await card_nonce.consume(db, user, "proposal", proposal, value)

    async def both() -> list[bool]:
        return list(await asyncio.gather(*(one() for _ in range(8))))

    assert sorted(hub.portal.call(both)) == [False] * 7 + [True]  # type: ignore[union-attr]


def test_a_session_cannot_fill_the_table_with_nonces(
    hub: TestClient, fake: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from topcoat_hub import card_nonce

    monkeypatch.setattr(card_nonce, "LIVE_PER_SESSION", 3)
    sign_in(hub, fake)
    for _ in range(3):
        nonce(hub, "proposal", str(uuid.uuid4()))
    r = hub.post(f"/api/auth/cards/proposal/{uuid.uuid4()}/nonce", headers=OWN)
    assert r.status_code == 429


def test_every_card_kind_is_checked_by_a_route() -> None:
    """A kind the web asks a nonce for but no route checks would be a card without the check."""
    from pathlib import Path

    from topcoat_hub import card_nonce

    api = Path(card_nonce.__file__).parent / "api"
    source = "\n".join(p.read_text(encoding="utf-8") for p in api.glob("*.py"))
    for kind in card_nonce.KINDS:
        assert f'card_nonce.require(request, user, "{kind}"' in source, kind


ADMIN_CARDS = [
    # (kind, path of the click, body; None: a DELETE): the admin's clicks that cannot be taken
    # back (#343)
    ("repo_merge", "/api/dev/repos/{t}/merge", {"branch": "feature"}),
    ("repo_publish", "/api/dev/repos/{t}/publish", {"branch": "feature"}),
    ("repo_remove", "/api/dev/repos/{t}", None),
    ("release_rollout", "/api/releases/builds/{t}/rollout", {"dry_run": False}),
    ("project_purge", "/api/project/projects/{t}/purge", {"confirm_title": "x"}),
    ("node_purge", "/api/project/nodes/{t}/purge", {"confirm_title": "x"}),
]


@pytest.mark.parametrize(("kind", "path", "body"), ADMIN_CARDS)
def test_the_admins_clicks_that_cannot_be_undone_need_their_nonce(
    hub: TestClient, fake: FakeIssuer, kind: str, path: str, body: dict[str, object] | None
) -> None:
    fake.claims = {"resource_access": {CLIENT: {"roles": ["topcoat-admin"]}}}
    sign_in(hub, fake)
    target = str(uuid.uuid4())

    def click(value: str | None) -> str:
        headers = dict(OWN) | ({"x-card-nonce": value} if value else {})
        method = "DELETE" if body is None else "POST"
        r = hub.request(method, path.format(t=target), json=body, headers=headers)
        assert r.status_code >= 400, r.text  # no such repository, build, project or node
        detail = r.json().get("detail")
        code = detail.get("code") if isinstance(detail, dict) else None
        return REFUSED if code == REFUSED else PASSED

    assert click(None) == REFUSED
    assert click(nonce(hub, "proposal", target)) == REFUSED  # another card's kind
    assert click(nonce(hub, kind, str(uuid.uuid4()))) == REFUSED  # another target
    value = nonce(hub, kind, target)
    assert click(value) == PASSED
    assert click(value) == REFUSED  # used up


def test_a_script_with_the_admin_token_needs_no_nonce_for_a_merge(
    hub: TestClient, fake: FakeIssuer
) -> None:
    token = {"Authorization": f"Bearer {DEV_TOKEN}"}
    r = hub.post(f"/api/dev/repos/{uuid.uuid4()}/merge", json={"branch": "x"}, headers=token)
    assert r.status_code >= 400 and r.json()["detail"].get("code") != REFUSED


def test_the_scope_for_sheet_changes_needs_its_nonce(hub: TestClient, fake: FakeIssuer) -> None:
    """D150: a page that only rides on the session cannot give it."""
    sign_in(hub, fake)
    url = "/api/sheet-scope"
    r = hub.post(url, headers=OWN)
    assert r.status_code >= 400 and r.json()["detail"]["code"] == REFUSED
    assert hub.get(url).json()["scope"] is None
    r = hub.post(url, headers=dict(OWN) | {"x-card-nonce": nonce(hub, "sheet_scope", "sheets")})
    assert r.status_code == 200 and r.json()["scope"]
