"""The typed answers of the sign-in routes in ``api/signin.py``.

The routes that set or delete a cookie (login, callback, logout, ending sessions) build their own
response, so FastAPI does not check them against a model: login and callback are documented as the
302 redirects they are, and the JSON of logout and of ending another person's sessions is
documented with ``responses=`` (described, not checked). Nothing about their redirects, cookies or
status codes changes."""

from topcoat_hub.api.answers import Answer


class AuthConfig(Answer):
    oidc: bool


class LoggedOut(Answer):
    """Where the issuer ends its own sign-in too (null without one)."""

    end_session_url: str | None


class SessionOut(Answer):
    created_at: str | None
    last_seen_at: str
    expires_at: str
    user_agent: str
    current: bool


class SessionsEnded(Answer):
    ended: int


class CardNonce(Answer):
    """A one-time nonce for an approval card (D130); both null without a sign-in session."""

    nonce: str | None
    expires_at: str | None
