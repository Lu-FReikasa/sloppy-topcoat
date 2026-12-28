"""What reaches a model never holds a secret the hub can recognise."""

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest

from topcoat_hub import prompt_filter
from topcoat_hub.gateway import Gateway
from topcoat_hub.secretbox import SecretBox

# built at run time: no line of this file may look like a secret itself
KEY = "ghp_" + "a1B2" * 9
PASS = "Sommer" + "2026!x"


@pytest.fixture(autouse=True)
def _forget() -> None:
    prompt_filter.forget_all()


@pytest.mark.parametrize(
    "text",
    [
        f"env: GITHUB_TOKEN={KEY}",
        f"DB_PASSWORD={PASS}",
        f'{{"client_secret": "{PASS}"}}',
        f"password: {PASS}",
        f"postgres://app:{PASS}@db.example.lan/x",
        f"Das Passwort für den NAS ist {PASS}",
        f"mysql -u root -p{PASS} db",
        f"<password>{PASS}</password>",
        f"-----BEGIN PRIVATE KEY-----\n{PASS}\n-----END PRIVATE KEY-----",
        f"Authorization: Bearer {KEY}",
        f"tool --password {PASS}",
        "DB_PASSWORD=" + "hunter",
    ],
)
def test_secrets_by_shape_are_removed(text: str) -> None:
    out = prompt_filter.mask_text(text)
    assert PASS not in out and KEY not in out and "hunter" not in out
    assert prompt_filter.HIDDEN in out


@pytest.mark.parametrize(
    "text",
    [
        "password = get_password(user)",
        "def login(user: str, password: str, token: Optional[str] = None):",
        "self.token = token",
        "max_tokens: 4096",
        '"prompt_tokens": 1234',
        "commit 3f9a1c2e8b7d6f5a4e3c2b1a0f9e8d7c6b5a4f3e of node-a",
        "/var/lib/docker/overlay2/3f9a1c2e8b7d6f5a4e3c2b1a0f9e8d7c6b5a4f3e/diff",
        "id 7c9e6679-7425-40de-944b-e07fc1f90ae7",
        "DB_PASSWORD=${DB_PASSWORD}",
        "password: <your-password>",
        "password_file: /run/secrets/db",
        'token_type: "Bearer"',
        "Die Anmeldung geht ohne Passwort.",
        "PASSWORD=«masked:secret_key»",
        "IBAN DE89 3704 0044 0532 0130 00",
        "testsPassed: 'all green'",
        "author=author)",
        "function save(token: string) {",
        "<App token={token} onUnauthorized={signOut} />",
        'headers={"Authorization": f"Bearer {self._token}"},',
        '"tough-cookie": "^4.1.3",',
        "see secretary.py:328).",
        "postgresql://app:${DB_PASSWORD}@db:5432/x",
    ],
)
def test_code_ids_and_placeholders_stay(text: str) -> None:
    assert prompt_filter.mask_text(text) == text


def test_a_known_secret_is_removed_in_any_wording() -> None:
    plain = "correct-horse-battery"
    prompt_filter.remember(plain)
    for text in (
        f"the value was {plain}.",
        base64.b64encode(plain.encode()).decode(),
        quote(plain + "&x", safe=""),
    ):
        out = prompt_filter.mask_text(text, shapes=False)
        assert plain not in out and base64.b64encode(plain.encode()).decode() not in out


def test_short_values_are_not_remembered() -> None:
    prompt_filter.remember("abc")
    assert prompt_filter.mask_text("abc abc") == "abc abc"


def test_a_payload_is_filtered_in_every_place_text_can_stand() -> None:
    args = json.dumps({"command": "x", "password": PASS})
    payload: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": "hello"},
            {"role": "user", "content": [{"type": "text", "text": f"password: {PASS}"}]},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "1", "function": {"name": "f", "arguments": args}}],
            },
            {"role": "tool", "tool_call_id": "1", "content": f"TOKEN={KEY}"},
        ],
        "prompt": f"password: {PASS}",
    }
    before = json.dumps(payload)
    out = prompt_filter.mask_payload(payload)
    assert json.dumps(payload) == before  # the caller's history is left alone
    said = json.dumps(out)
    assert PASS not in said and KEY not in said
    json.loads(out["messages"][2]["tool_calls"][0]["function"]["arguments"])


def test_a_clean_payload_is_the_same_object() -> None:
    payload = {"messages": [{"role": "user", "content": "wie spät ist es?"}]}
    assert prompt_filter.mask_payload(payload) is payload


def test_what_the_secret_box_seals_is_known(tmp_path: Path) -> None:
    box = SecretBox(tmp_path)
    token = "tok-" + "x9" * 10
    sealed = box.encrypt(token)
    prompt_filter.forget_all()
    assert box.decrypt(sealed) == token
    assert token not in prompt_filter.mask_text(f"see {token}", shapes=False)


def test_the_hubs_own_credentials_are_known(tmp_path: Path) -> None:
    secret = tmp_path / "oidc"
    secret.write_text("oidc-secret-value\n", encoding="utf-8")
    prompt_filter.remember_settings(
        SimpleNamespace(
            dev_admin_token="dev-token-value",
            database_url="postgresql+psycopg://u:db-pass-value@localhost/x",
            oidc_client_secret_file=secret,
        )
    )
    out = prompt_filter.mask_text("dev-token-value db-pass-value oidc-secret-value", shapes=False)
    assert out == " ".join([prompt_filter.HIDDEN] * 3)


async def test_the_gateway_masks_before_a_request_leaves() -> None:
    seen: list[dict[str, Any]] = []

    async def once(*args: Any) -> str:
        seen.append(args[3])
        return "upstream"

    fake: Any = SimpleNamespace(settings=SimpleNamespace(), _forward_once=once)
    payload = {"messages": [{"role": "tool", "content": "password: " + PASS}]}
    await Gateway.forward(fake, "m", "POST", "/v1/chat/completions", payload)
    assert PASS not in json.dumps(seen[0])
    assert PASS in json.dumps(payload)


def test_a_marker_already_in_a_file_stays_as_it_is() -> None:
    text = f'return "[REDACTED]"  # [REDACTED:password]\npassword: {PASS}'
    out = prompt_filter.mask_text(text)
    assert out.startswith('return "[REDACTED]"  # [REDACTED:password]')
    assert PASS not in out


def test_a_change_that_carries_the_placeholder_is_recognised() -> None:
    shown = prompt_filter.mask_text(f"DB_PASSWORD={PASS}")
    assert prompt_filter.holds_hidden({"repo": "r", "content": "a\n" + shown})
    assert prompt_filter.holds_hidden({"edits": [{"old": shown}]})
    assert not prompt_filter.holds_hidden({"content": 'x = "[REDACTED]"'})
