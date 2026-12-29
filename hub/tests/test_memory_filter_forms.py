"""The secret filter over headers, elements and declarations, and over long texts."""

import json
import time
from collections.abc import Callable

import pytest

from topcoat_hub import memory_filter

VALUE = "Zx9mQ2wLr7Tk"


@pytest.mark.parametrize(
    ("text", "gone"),
    [
        ("Authorization: Basic dXNlcjpaeDltUTJ3", "dXNlcjpaeDltUTJ3"),
        ("curl with Basic dXNlcjpwYXNzd29yZA== works", "dXNlcjpwYXNzd29yZA"),
        ("authorization: basic abcdefg", "abcdefg"),
        ("(it sends Basic dXNlcjpaeDltUTJ3).", "dXNlcjpaeDltUTJ3"),
        ("<td>Basic dXNlcjpaeDltUTJ3</td>", "dXNlcjpaeDltUTJ3"),
        ("Authorization: Basic dXNlcjpwdw==\\n> GET /", "dXNlcjpwdw"),  # reads like "…pwd…="
        (f"Cookie: lang=de; sid={VALUE}", VALUE),
        (f"Set-Cookie: a=b; Path=/; HttpOnly; sid={VALUE}", VALUE),
        (json.dumps({"head": json.dumps({"Cookie": f"a=b; sid={VALUE}"})}), VALUE),
        (f"<password>{VALUE}</password>", VALUE),
        ("<Password>geheim</Password>", "geheim"),
        (f'<ns:dbPassword enc="n">\n  {VALUE}\n</ns:dbPassword>', VALUE),
        (f"<ApiKey>{VALUE}</ApiKey>", VALUE),
        (f'password: str = "{VALUE}"', VALUE),
        (f"const dbPassword: string | null = '{VALUE}';", VALUE),
        (f'api_key: Optional[str] = "{VALUE}"', VALUE),
        (f'password: bytes = b"{VALUE}"', VALUE),
        (f'let password: &str = "{VALUE}";', VALUE),
        (f"password: string = `{VALUE}`", VALUE),
        (f'password: str = "/{VALUE}"', VALUE),
        (json.dumps({"code": f'password: str = "{VALUE}"'}), VALUE),
        (f"<password><![CDATA[{VALUE}]]></password>", VALUE),
        (f"<password>ab{{{VALUE}</password>", VALUE),
        (f"Authorization: Basic admin:{VALUE}", VALUE),
        (f"Cookie: flag; sid={VALUE}", VALUE),
        (f'Cookie: a=b; sid="{VALUE}"', VALUE),
        (f"Cookie: a=b, sid={VALUE}", VALUE),
        (f'Cookie: a="x, y"; sid={VALUE}', VALUE),
        (f"<password>{VALUE}, token=abc </password>", VALUE),  # another rule takes a part
        (f"redis://:{VALUE}@hub.example.lan:6379/0", VALUE),
        (f'<add key="password" value="{VALUE}"/>', VALUE),
        (f"<entry value='{VALUE}' name='apiKey'/>", VALUE),
        (json.dumps({"xml": f'<add key="password" value="{VALUE}"/>'}), VALUE),
        (f'<add key="password" value="{VALUE}, token=abc"/>', VALUE),
        (f'password: str = Field(default="{VALUE}, token=abc")', VALUE),
        (f'password: str = Field(default="pwd: abc {VALUE}")', VALUE),
        (f'<string name="password">{VALUE}</string>', VALUE),
        (f"<key>password</key>\n\t<string>{VALUE}</string>", VALUE),
        (f'password: str = Field(default="{VALUE}")', VALUE),
        (f'password: str = Field("", alias="pw", default="{VALUE}")', VALUE),
        (f'password: SecretStr = Field(\n    default=SecretStr("{VALUE}"),\n)', VALUE),
        (f'password: str = os.getenv("DB", "{VALUE}")', VALUE),
        (f'passwords: dict[str, str] = {{"a": "{VALUE}"}}', VALUE),
        (f'password: str = """{VALUE}"""', VALUE),
        (f'password: str = (\r\n    "{VALUE}"\r\n)', VALUE),
        (f'password: str = \\\n    "{VALUE}"', VALUE),
        (f'password: Annotated[str, Field(max_length=3)] = "{VALUE}"', VALUE),
        (json.dumps({"code": f'password: str = Field(default="{VALUE}")\n'}), VALUE),
        (f"Authorization: Basic {VALUE}|redis://:abcdef@", VALUE),
        (f'<setting name="Password" a="b">\r\n  <value>my {VALUE}</value>\r\n</setting>', VALUE),
        ('<setting name="DbPassword"><value>geheim</value></setting>', "geheim"),
        (f'<property name="password"><value>{VALUE}</value></property>', VALUE),
        (f'<setting name="ApiKey"><value><![CDATA[{VALUE}]]></value></setting>', VALUE),
        (json.dumps({"c": f'<setting name="Password">\n<value>{VALUE}</value></setting>'}), VALUE),
        (f'password: str = os.getenv("DB") or "{VALUE}"', VALUE),
        (f'password: str = settings.pw or os.getenv("X").strip() or "{VALUE}"', VALUE),
        (f'password: str = conf["db"]["{VALUE}"]', VALUE),
        (f'password: str = "abc" "{VALUE}"', VALUE),
        (f'password: str = "abc" \\\n  "{VALUE}"', VALUE),
        (f'password: string = "abc" +\n  name + "{VALUE}"', VALUE),
        (f'password: string = dev ? "abc" : "{VALUE}"', VALUE),
        (f'password: str = "abc" if dev else "{VALUE}"', VALUE),
        (f'password = os.getenv("DB") or "{VALUE}"', VALUE),
        (f'api_key = os.getenv("KEY", "{VALUE}")', VALUE),
        (f'"password": getenv("DB") + "{VALUE}"', VALUE),
        (f'password = (\n    "{VALUE}"\n)', VALUE),
        (json.dumps({"c": f'password = (\n    "{VALUE}"\n)'}), VALUE),
        (f'password = """\n{VALUE}"""', VALUE),
        (f"const password = process.env.DB ?? '{VALUE}';", VALUE),
        (f'<setting name="Password"><!-- a --><value>{{{VALUE}</value></setting>', VALUE),
        (f'<property name="password"><value>{{{VALUE}</value></property>', VALUE),
        (json.dumps({"c": f'<setting name="Password"><value>\n{VALUE}\n</value>'}), VALUE),
        (f'password = os.getenv(\n    "DB",\n    "{VALUE}",\n)', VALUE),
        (f'password = props.getProperty("db", "{VALUE}")', VALUE),
        (f'password = env.str("DB", "{VALUE}")', VALUE),
        (f"$password = $_ENV['DB'] ?: '{VALUE}';", VALUE),
        (f"$password = $given ?? '{VALUE}';", VALUE),
        (f"'password' => env('DB', '{VALUE}'),", VALUE),
        (f'password = env.DB ? env.DB : "{VALUE}"', VALUE),
        (f'{{ password: process.env.DB || "{VALUE}" }}', VALUE),
        (f'{{ apiKey: process.env.KEY ?? "{VALUE}" }}', VALUE),
    ],
)
def test_the_value_goes_wherever_it_stands(text: str, gone: str) -> None:
    out, fired = memory_filter.scrub(text)
    assert gone not in out and fired
    assert memory_filter.check_scrubbed(out) is None


@pytest.mark.parametrize(
    "text",
    [
        "Basic concepts of the hub",
        "basic authentication is off",
        "basic me\u017f\u017fages",  # letters that a regex without case takes for ASCII
        "<password>${DB_PASS}</password>",
        "<tokens>4096</tokens>",
        '<PasswordHint>{t("settings.hint")}</PasswordHint>',
        "write <password> here, <b>not</b> there",
        "<PasswordLabel>Neues Passwort</PasswordLabel>",
        "see https://hub.example.lan:8443/x@y",
        '<string name="password">Passwort</string>',
        '<string name="password_label">Enter your password</string>',
        '<input type="password" name="password" value="">',
        '<add key="theme" value="Zimmer42Lampe"/>',
        "<key>name</key><string>Zimmer42Lampe</string>",
        '<data name="Password" xml:space="preserve"><value>Passwort</value></data>',
        '<setting name="Lamp"><value>Zimmer42Lampe</value></setting>',
        '<setting name="TokenUrl"><value>https://hub.example.lan/x1Y</value></setting>',
        '<setting name="Password"><value>${db.Password}</value></setting>',
        '<setting name="Password"><value>{DynamicResource Lamp}</value></setting>',
    ],
)
def test_what_only_looks_alike_stays(text: str) -> None:
    assert memory_filter.scrub(text) == (text, [])
    assert memory_filter.check(text) is None


@pytest.mark.parametrize(
    "text",
    [
        f"Cookie: a=b; password: {VALUE}",
        f"Cookie: a=1 login admin / {VALUE}",
        f'password: str = "sshpass" -p {VALUE}',
        f"Authorization: Basic abcd password: {VALUE}",
    ],
)
def test_a_removed_value_does_not_hide_the_next_one(text: str) -> None:
    assert VALUE not in memory_filter.scrub(text)[0]


def test_words_about_a_password_and_the_next_line_stay() -> None:
    rest = 'Field(description="the password of the user", alias="pw")\nlamp: str = "Zimmer42"'
    assert memory_filter.scrub(f"password: str = {rest}")[0].endswith(f"= {rest}")


@pytest.mark.parametrize(
    ("text", "stays"),
    [
        ('api_key: str = Field(alias="apiKey")', '"apiKey"'),
        ('token: str = Header(validation_alias = "X-Token-2")', '"X-Token-2"'),
        ('api_key: str = Field("", pattern="^[A-Z0-9]+$")', '"^[A-Z0-9]+$"'),
        ('api_key: str = settings.get("openai", "apiKey")', '"apiKey"'),
        ('token: str = Depends(Bearer("/api/v1/token"))', '"/api/v1/token"'),
        ('<add key="TokenLifetime" value="3600"/>', "3600"),
        ('<add key="TokenIssuer" value="https://hub.example.lan/v1"/>', "/v1"),
        ('f"redis://:{password}@{host}"', "{password}"),
    ],
)
def test_words_about_a_key_are_no_value(text: str, stays: str) -> None:
    assert stays in memory_filter.scrub(text)[0]
    assert memory_filter.check(text, prose=True) is None


@pytest.mark.parametrize("name", ["password: str", "password", "api_key"])
@pytest.mark.parametrize("value", ['os.getenv("DB")', 'os.getenv("DB") or None', "a or b"])
def test_the_next_line_is_no_part_of_the_value(name: str, value: str) -> None:
    rest = f'\nlamp = "{VALUE}"'
    assert memory_filter.scrub(f"{name} = {value}{rest}")[0].endswith(rest)


@pytest.mark.parametrize(
    "rest",
    [
        ' "Zimmer42Lampe"',  # beside a value that is gone
        ' client.get(headers={"Accept": f"Lamp {ZIMMER_1}"})',
    ],
)
def test_strings_near_a_plain_name_stay(rest: str) -> None:
    out, _ = memory_filter.scrub(f"token = abc{rest}")
    assert out.endswith(rest) and memory_filter.check_scrubbed(out) is None


@pytest.mark.parametrize(
    "text",
    [
        'token = kind or "Word1"',
        'token = cls or "[MASK]"',
        'token = special.get("Eos1", "Bos1")',
        'token = {"type": "Identifier", "value": "fooBar"}',
        'token = request.headers.get("X-Auth-Token") or abort(401, "Missing Token1")',
        'token := scanner.Token{Kind: "Ident", Text: "fooBar12"}',
        "const token = getCookie('XSRF-TOKEN') || getCookie('csrfToken');",
        'let token: Token = lexer.next().expect("Expected Token1");',
        'password_error = t("errors.passwordTooShort") + " (min 8 Zeichen)"',
        'if [ "$PASSWORD" = "" ]; then echo "Missing Value1"; fi',
    ],
)
def test_ordinary_code_is_not_refused(text: str) -> None:
    assert memory_filter.check(text, prose=True) is None


@pytest.mark.parametrize("first", ['"none"', '"/run/key"', '""', "f(alias='x')"])
def test_a_declaration_ends_where_its_value_ends(first: str) -> None:
    rest = f'\nlamp = "{VALUE}"'
    assert memory_filter.scrub(f"api_key: str = {first}{rest}")[0].endswith(rest)


def test_a_value_beside_words_about_it_goes() -> None:
    text = f'api_key: str = Field(alias="apiKey", default="{VALUE}")'
    out, _ = memory_filter.scrub(text)
    assert VALUE not in out and '"apiKey"' in out
    assert memory_filter.check(text, prose=True) == "password"


def test_a_word_behind_basic_stays_elsewhere() -> None:
    out, _ = memory_filter.scrub("Authorization: Basic auth is on. The proxy does the auth.")
    assert out.endswith("is on. The proxy does the auth.")


def test_the_field_after_a_cookie_stays() -> None:
    out, _ = memory_filter.scrub('{"cookie": "a=b", "lang": "de", "path": "/x"}')
    assert out.endswith(', "lang": "de", "path": "/x"}')


def test_basic_and_elements_are_refused_as_well_as_removed() -> None:
    """``check`` decides what is stored: it knows the same forms, also in text about a system."""
    assert memory_filter.check("Basic dXNlcjpwYXNzd29yZA==", prose=True) == "token"
    assert memory_filter.check(f"<password>{VALUE}</password>", prose=True) == "password"


@pytest.mark.parametrize(
    "part",
    [
        *("pass_", "a-", "password", "a.", "cookie: a=", "<password>", "://:"),
        *('<a name="password" ', 'password: a = f("ab", ', "password: a[", "password: a = (\n"),
        *('password: a = "bcd, token=e" ', 'password = f("a")["b"] or ', 'password = "abc" + '),
        *("password = a ? b : ", "password: $a ?? ", '<setting name="password"><value>\\n '),
        *("password = a or ", "password = a.b.c.", '<setting name="password"><value>'),
    ],
)
def test_a_long_text_is_read_in_a_moment(part: str) -> None:
    text = part * (60_000 // len(part))
    start = time.perf_counter()
    memory_filter.scrub(text)
    memory_filter.check(text)
    assert time.perf_counter() - start < 3


# layouts in which the value does not stand directly behind "name =", as (text, value)
LAYOUTS = [
    f"- name: DB_PASSWORD\n  value: {VALUE}",
    f'{{"value": "{VALUE}", "name": "DB_PASSWORD"}}',
    f"api_key:\n  {VALUE}",
    f"Passwort:\n{VALUE}",
    f"password: |\n  {VALUE}\n",
    f'setPassword("{VALUE}")',
    f'set_password(user, "{VALUE}")',
    f"define('DB_PASSWORD', '{VALUE}')",
    f'login("me", "{VALUE}")',
    f'auth=("me", "{VALUE}")',
    f"Cookie: a=b, sid={VALUE}",
    f"PHPSESSID={VALUE}",
    f"net use Z: \\\\nas\\share {VALUE} /user:me",
    f"net use Z: \\\\nas\\share /user:me {VALUE}",
    f"echo {VALUE} | docker login -u me --password-stdin",
    f"printf '%s' '{VALUE}' | sudo -S true",
    f'ConvertTo-SecureString "{VALUE}" -AsPlainText -Force',
    f'"{VALUE}" | ConvertTo-SecureString -AsPlainText -Force',
    f"userPassword:: {VALUE}",
    f"postgres://me:ab@{VALUE}@db/a",
    f"password%3D{VALUE}%26b",
    f"password=&quot;{VALUE}&quot;",
    f"\\u0022password\\u0022: \\u0022{VALUE}\\u0022",
    f'"password": "ab {VALUE} ef"',
    f'{{"a": "x password=\\"my {VALUE}"}}',
    f'{{\n  "password":\n    "{VALUE}",\n  "user": "me"\n}}',
]


@pytest.mark.parametrize("wrap", [str, json.dumps])
@pytest.mark.parametrize("text", LAYOUTS)
def test_a_value_goes_in_other_layouts(text: str, wrap: Callable[[str], str]) -> None:
    out, _ = memory_filter.scrub(wrap(text))
    assert VALUE not in out
    assert memory_filter.check_scrubbed(out) is None
    assert memory_filter.check(text, prose=True) is not None


@pytest.mark.parametrize(
    "text",
    [
        "net use Z: \\\\nas\\share",
        "net use Z: /delete",
        "echo ${PASS} | docker login --password-stdin",
        "name: DB_HOST\nvalue: Zimmer42Lampe",
        "gpio pin: 17",
        'getToken("settings42")',
        'login("form", "Anmelden")',
        "https://hub.example.lan/a?x=me:b@c",
        "https://x.example.lan:8080/@v1",
        "ConvertTo-SecureString $env:PW -AsPlainText",
        "a%3Db and Tom&quot;s Lampe42",
    ],
)
def test_text_in_the_same_layouts_stays(text: str) -> None:
    assert memory_filter.scrub(text) == (text, [])
    assert memory_filter.check(text, prose=True) is None


def test_nothing_of_a_quoted_text_is_left() -> None:
    assert memory_filter.scrub('x = {"password": "ab cd ef"}, 1')[0] == (
        'x = {"[REDACTED:password]"}, 1'
    )


@pytest.mark.parametrize("text", ["PIN 4711", "PIN: 4711", "Die PIN ist 4711", "SIM-PIN 4711"])
def test_a_pin_goes_and_the_same_number_elsewhere_stays(text: str) -> None:
    out, _ = memory_filter.scrub(f"port 4711 is open and everything else is closed. {text}")
    assert out.count("4711") == 1 and out.startswith("port 4711")


@pytest.mark.parametrize("part", ["net use ", "login(", "a=b,", "%22", "echo a |", "pin", "://a:@"])
def test_other_layouts_are_read_in_a_moment(part: str) -> None:
    test_a_long_text_is_read_in_a_moment(part)


def test_many_different_values_are_removed_in_a_moment() -> None:
    values = [f"{n * 7919 % 9973:04}x{n}ab" for n in range(9900)]
    text = "".join(f'set_password(user, "{v}")\n' for v in values) + "alpha 12 beta " * 20000
    start = time.perf_counter()
    out, _ = memory_filter.scrub(text)
    assert time.perf_counter() - start < 5
    assert out.count("[REDACTED") == len(values) and "ab" not in out
