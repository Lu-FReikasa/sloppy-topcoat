"""What reaches a model never holds a secret the hub can recognise."""

import base64
import json
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest

from topcoat_hub import prompt_filter
from topcoat_hub.gateway import Gateway, GatewayError
from topcoat_hub.secretbox import SecretBox

# built at run time: no line of this file may look like a secret itself
KEY = "ghp_" + "a1B2" * 9
PASS = "Sommer" + "2026!x"
VAL = "Zx9m" + "Q2wLr7Tk"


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
        f"-----BEGIN PGP PRIVATE KEY BLOCK-----\n\n{PASS}\n-----END PGP PRIVATE KEY BLOCK-----",
        f"---- BEGIN SSH2 PRIVATE KEY ----\n{PASS}\n---- END SSH2 PRIVATE KEY ----",
        f"Private-Lines: 1\n{PASS}\nPrivate-MAC: 0a0a",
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


@pytest.mark.parametrize(("label", "shown"), [("chat", False), ("bench", True)])
async def test_a_streamed_call_is_filtered_and_a_measurement_asks_its_own_words(
    label: str, shown: bool
) -> None:
    seen: list[dict[str, Any]] = []

    async def once(*args: Any) -> Any:
        seen.append(args[3])
        raise GatewayError(400, "enough", "the request is all this test reads")

    gateway: Any = Gateway.__new__(Gateway)
    gateway.settings = SimpleNamespace()
    gateway._forward_once = once
    payload = {"messages": [{"role": "user", "content": "password: " + PASS}]}
    with pytest.raises(GatewayError):
        await gateway.call_streamed("m", "/v1/chat/completions", payload, label=label)
    assert (PASS in json.dumps(seen[0])) is shown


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


@pytest.mark.parametrize("depth", [0, 1, 2, 3])
@pytest.mark.parametrize(
    "text",
    [
        f"A=1\nDB_PASSWORD={PASS}\nB=2",
        f'password: "{PASS}"\nname: x',
        f"x\n{KEY}\ny",
        f'conf["password"] = "{PASS}"',
        f"'password' => '{PASS}',",
        f"tool --db-password {PASS}",
        f'api_key: str = "{PASS}"',
        f"redis://:{PASS}@db.example.lan/0",
        f'<add key="password" value="{PASS}"/>',
        f"<key>password</key>\n<string>{PASS}</string>",
    ],
)
def test_a_text_inside_json_is_read_like_the_text_itself(text: str, depth: int) -> None:
    for _ in range(depth):
        text = json.dumps({"output": text})
    out = prompt_filter.mask_text(text)
    assert PASS not in out and KEY not in out
    if depth:
        json.loads(out)  # the quotes and brackets around the value are still there


@pytest.mark.parametrize(
    "text",
    [
        f"password={PASS},{PASS}",
        f"password=/{PASS}",
        "DB_PASSWORD=summer_time",
        f'password = "my {PASS} here"',
        f'password="ab{{cd{PASS}"',
        f"api_key={PASS}'password: {PASS}'",
        f"data: password: {PASS}",
        'password: "ab\\"cd' + PASS + '"',
    ],
)
def test_the_whole_value_goes(text: str) -> None:
    out = prompt_filter.mask_text(text)
    assert PASS not in out and "summer" not in out


@pytest.mark.parametrize(
    "text",
    [
        "let mut token = HANDLE::default();",
        "secret_box = SecretBox(settings.secret_dir or settings.tls_dir)",
        "token := strings.TrimSpace(os.Getenv(tokenEnv))",
        "POSTGRES_PASSWORD: ${DB_PASSWORD:?set DB_PASSWORD}",
        "headers: { authorization: `Bearer ${token}` }",
        "KEY_TOKEN=\"$(grep '^X=' env | cut -d= -f2-)\"",
        "if password == other:",
        "f(password=form.password, host=h)",
        "password: [REDACTED]",
        '"password": "At least 8 characters"',
    ],
)
def test_code_and_words_about_a_secret_stay(text: str) -> None:
    assert prompt_filter.mask_text(text) == text


@pytest.mark.parametrize("depth", [0, 1, 2])
@pytest.mark.parametrize(
    "text",
    [
        f"requirepass {PASS}",
        f"CREATE USER app IDENTIFIED BY '{PASS}'",
        f'setPassword("{PASS}")',
        f"define('DB_PASSWORD', '{PASS}');",
        f"- name: DB_PASSWORD\n  value: {PASS}\n",
        f'{{"name": "DB_PASSWORD", "value": "{PASS}"}}',
        f"password: |\n  {PASS}\n",
        f"Kennwort: {PASS}",
        f"pw: {PASS}",
        f'psk="{PASS}"',
        f'sshpass -p "{PASS}" ssh node-a',
        f"docker login -u app -p {PASS}",
        f"Authorization: token {PASS}",
        "GITLAB=" + "glpat-" + "a1B2" * 5,
    ],
)
def test_a_value_beside_its_name_goes(text: str, depth: int) -> None:
    for _ in range(depth):
        text = json.dumps({"output": text, "more": 1})
    out = prompt_filter.mask_text(text)
    assert PASS not in out and "a1B2" not in out
    if depth:
        assert json.loads(out)["more"] == 1


@pytest.mark.parametrize("depth", [0, 1, 2])
@pytest.mark.parametrize(
    "text",
    [
        'Das Passwort ist "Winter2026x"',
        'The password is **"Winter2026x"**',
        'password is Winter"2026x',
        'app --db-password "Winter2026 am kalten See"',
        "app --password Winter2026(See)",
        'setPassword("Winter2026 am See")',
        '{"name": "DB_PASSWORD", "value": "Winter2026 am See"}',
        "passToken=Winter2026See",
        "https://oauth2:48213/Winter2026@git.example.lan/a.git",
        "//dbPassword:48213/Winter2026",
    ],
)
def test_nothing_of_the_value_is_left(text: str, depth: int) -> None:
    for _ in range(depth):
        text = json.dumps({"output": text})
    out = prompt_filter.mask_text(text)
    assert not any(part in out for part in ("Winter", "2026", "See"))


def test_a_sentence_in_json_keeps_what_follows_it() -> None:
    text = json.dumps({"a": f"the password is {PASS}", "b": "kept"}, separators=(",", ":"))
    out = prompt_filter.mask_text(text)
    assert PASS not in out and json.loads(out)["b"] == "kept"


@pytest.mark.parametrize(
    "text",
    [
        "https://auth.example.lan:8443/realms/topcoat",
        "address: http://authelia:9091/api/verify",
        "expired_token = -44112",
        "Noch ist nichts passiert: Nimm den Haken weg",
        '"passages": found or "(none)"',
        "request(ctx, certSHA256, token, size-1)",
        "reset_password(user_id2)",
    ],
)
def test_words_and_numbers_that_only_look_alike_stay(text: str) -> None:
    assert prompt_filter.mask_text(text) == text


def test_the_texts_kept_for_the_next_request_have_a_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(prompt_filter, "_SEEN_CHARS", 3000)
    monkeypatch.setattr(prompt_filter, "_seen", OrderedDict())
    monkeypatch.setattr(prompt_filter, "_seen_chars", 0)
    for n in range(10):
        content = f"{n} " + "word " * 200 + f"password: {PASS}"
        payload = {"messages": [{"role": "user", "content": content}]}
        for _ in range(2):
            assert PASS not in json.dumps(prompt_filter.mask_payload(payload))
    kept = sum(len(v or "") for v in prompt_filter._seen.values())
    assert kept == prompt_filter._seen_chars <= 3000


def test_the_arguments_of_a_call_stay_json() -> None:
    def sent(args: dict[str, Any]) -> dict[str, Any]:
        call = {"function": {"name": "f", "arguments": json.dumps(args)}}
        out = prompt_filter.mask_payload({"messages": [{"tool_calls": [call]}]})
        got: dict[str, Any] = json.loads(
            out["messages"][0]["tool_calls"][0]["function"]["arguments"]
        )
        return got

    hidden = prompt_filter.HIDDEN
    assert sent({"path": "a", "content": f"password={PASS}"})["content"] == f"password={hidden}"
    assert sent({"env": {"password": f'a"b{PASS}'}}) == {"env": {"password": hidden}}


def test_only_a_picture_passes_unread() -> None:
    def content(part: dict[str, Any]) -> str:
        return json.dumps(prompt_filter.mask_payload({"messages": [{"content": [part]}]}))

    picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,password=" + PASS}}
    assert PASS in content(picture)
    assert PASS not in content({"type": "text", "text": "data:image/png;base64,password=" + PASS})


def test_a_known_secret_is_removed_from_tools_and_inside_base64() -> None:
    plain = "correct-horse-battery"
    prompt_filter.remember(plain)
    out = prompt_filter.mask_payload(
        {"model": "m", "messages": [], "tools": [{"function": {"description": f"use {plain}"}}]}
    )
    assert plain not in json.dumps(out)
    for user in ("a", "ab", "abc"):
        mixed = base64.b64encode(f"{user}:{plain}".encode()).decode()
        assert prompt_filter.mask_text(mixed, shapes=False) != mixed


def test_a_secret_learned_later_is_removed_from_a_text_seen_before() -> None:
    payload = {"messages": [{"role": "user", "content": "word " * 200 + "correct-horse-battery"}]}
    assert prompt_filter.mask_payload(payload, shapes=False) is payload
    prompt_filter.remember("correct-horse-battery")
    assert "correct-horse" not in json.dumps(prompt_filter.mask_payload(payload, shapes=False))


def test_a_database_password_that_is_the_user_name_is_an_ordinary_word(tmp_path: Path) -> None:
    prompt_filter.remember_settings(
        SimpleNamespace(
            dev_admin_token="",
            database_url="postgresql+psycopg://postgres:postgres@localhost/x",
            oidc_client_secret_file=None,
        )
    )
    assert prompt_filter.mask_text("postgres runs") == "postgres runs"


@pytest.mark.parametrize(
    "part",
    ['password="a ', "token=", "\\", '\\"password\\": \\"', "password=(", "password: str = "],
)
def test_a_long_text_is_filtered_in_a_moment(part: str) -> None:
    start = time.perf_counter()
    prompt_filter.mask_text(part * (60_000 // len(part)))
    assert time.perf_counter() - start < 5  # about 0.2 s; seconds to minutes when quadratic


def test_a_placeholder_is_known_in_another_spelling() -> None:
    assert prompt_filter.holds_hidden({"text": "x: <Hidden" + "-Secret>"})
    assert not prompt_filter.holds_hidden({"text": "hidden_secret = secrets[0]"})


# layouts in which the value does not stand directly behind "name =", as (text, value)
LAYOUTS = [
    f"- name: DB_PASSWORD\n  value: {VAL}",
    f'{{"value": "{VAL}", "name": "DB_PASSWORD"}}',
    f"api_key:\n  {VAL}",
    f"Passwort:\n{VAL}",
    f"password: |\n  {VAL}\n",
    f'setPassword("{VAL}")',
    f'set_password(user, "{VAL}")',
    f"define('DB_PASSWORD', '{VAL}')",
    f'login("me", "{VAL}")',
    f'auth=("me", "{VAL}")',
    f"Cookie: a=b, sid={VAL}",
    f"PHPSESSID={VAL}",
    f"net use Z: \\\\nas\\share {VAL} /user:me",
    f"net use Z: \\\\nas\\share /user:me {VAL}",
    f"echo {VAL} | docker login -u me --password-stdin",
    f"printf '%s' '{VAL}' | sudo -S true",
    f'ConvertTo-SecureString "{VAL}" -AsPlainText -Force',
    f'"{VAL}" | ConvertTo-SecureString -AsPlainText -Force',
    f"userPassword:: {VAL}",
    f"postgres://me:ab@{VAL}@db/a",
    f"password%3D{VAL}%26b",
    f"password=&quot;{VAL}&quot;",
    f"\\u0022password\\u0022: \\u0022{VAL}\\u0022",
    f'"password": "ab {VAL} ef"',
    f'{{"a": "x password=\\"my {VAL}"}}',
]


@pytest.mark.parametrize("wrap", [str, json.dumps])
@pytest.mark.parametrize("text", LAYOUTS)
def test_a_value_goes_in_other_layouts(text: str, wrap: Callable[[str], str]) -> None:
    assert VAL not in prompt_filter.mask_text(wrap(text))


@pytest.mark.parametrize(
    "text",
    [
        "net use Z: \\\\nas\\share",
        "net use Z: /delete",
        "echo ${PASS} | docker login --password-stdin",
        "name: DB_HOST\nvalue: Zimmer42Lampe",
        "name: DB_PASSWORD\nvalueFrom:\n  secretKeyRef: x",
        "gpio pin: 17",
        "max_tokens: 482913775201",
        'getToken("settings")',
        'login("form", "Anmelden")',
        "https://hub.example.lan/a?x=me:b@c",
        "https://x.example.lan:8080/@v1",
        "ConvertTo-SecureString $env:PW -AsPlainText",
        "a%3Db and Tom&quot;s Lampe42",
    ],
)
def test_text_in_the_same_layouts_stays(text: str) -> None:
    assert prompt_filter.mask_text(text) == text


@pytest.mark.parametrize(
    "text",
    [
        *("token=482913775201", '"access_token": "482913775201"', '"pin": "482913775201"'),
        "PIN ist 482913775201",
    ],
)
def test_a_secret_of_digits_goes(text: str) -> None:
    assert "482913775201" not in prompt_filter.mask_text(text)


def test_the_arguments_of_a_call_are_read_by_the_name_beside_the_value() -> None:
    args = {"env": [{"name": "DB_PASSWORD", "value": VAL}, {"name": "HOST", "value": "nas"}]}
    out = json.loads(prompt_filter._arguments(json.dumps(args | {"pin": "4711"}), True))
    assert out["env"][0]["value"] == out["pin"] == prompt_filter.HIDDEN
    assert out["env"][1]["value"] == "nas"
