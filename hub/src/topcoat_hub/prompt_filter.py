"""The one gate between the hub and a model: no secret the hub can recognise goes into a prompt.

Two layers, applied where the gateway writes the request body, so every caller passes them:

* **Known secrets**: values the hub holds itself (repository tokens, its own credentials) are
  removed however they are written around, also base64 or URL encoded. See :func:`remember`.
* **Secrets by shape**: keys, tokens, private keys, addresses with a password, and values that
  stand next to a name such as ``password``. Stricter rules live in
  :mod:`topcoat_hub.memory_filter`; those drop long identifiers and words after "password" in any
  sentence, which would ruin the code, logs and ids a model has to work on. Here a value must look
  like one.

A free password that nothing names and the hub does not know cannot be recognised.
"""

import base64
import re
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from topcoat_hub import memory_filter

# what stands where a secret was. Its own words, not the memory filter's "[REDACTED]", which also
# stands in real files: a write that carries it would put it into the code (:func:`holds_hidden`)
HIDDEN = "«hidden" + "-secret»"
# the memory filter writes its own marker; set the ones a text already had aside while it works
_KEPT = "\x00kept-marker\x00"
REDACTED = memory_filter.REDACTED  # written by the rules, turned into HIDDEN at the end
_MIN_KNOWN = 8  # shorter values would blank out ordinary words

_known: set[str] = set()
_known_re: re.Pattern[str] | None = None


def remember(value: str) -> None:
    """Never let ``value`` into a prompt."""
    global _known_re
    value = value.strip()
    if len(value) < _MIN_KNOWN:
        return
    raw = value.encode("utf-8")
    forms = {value, quote(value, safe=""), base64.b64encode(raw).decode().rstrip("=")}
    if not forms <= _known:
        _known.update(forms)
        _known_re = None


def remember_settings(settings: Any) -> None:
    """The hub's own credentials: the dev token, the database password, the OIDC client secret."""
    remember(settings.dev_admin_token)
    password = urlsplit(settings.database_url).password
    remember(unquote(password) if password else "")
    path = settings.oidc_client_secret_file
    if path and path.is_file():
        remember(path.read_text(encoding="utf-8"))


def forget_all() -> None:
    global _known_re
    _known.clear()
    _known_re = None


def _without_known(text: str) -> str:
    global _known_re
    if not _known:
        return text
    if _known_re is None:
        _known_re = re.compile("|".join(map(re.escape, sorted(_known, key=len, reverse=True))))
    return _known_re.sub(HIDDEN, text)


# names that only describe a secret: "password_file", "token_type", "max_tokens"
_ABOUT = re.compile(
    r"(?i)(?:label|placeholder|hint|name|type|field|url|uri|file|path|text|title|tokens|count|"
    r"length|len|limit|timeout|scheme|token_key|expires?(?:_in|_at)?|id)$"
)
# words that only contain one of the telling ones: "testsPassed", "author", "secretary"
_OTHER_WORD = re.compile(
    r"(?i)passed|bypass|compass|passive|passthrough|secretar|author(?!iz)|"
    r"unauthori[sz]ed"
)
_LOGIN = re.compile(r"(?i)pass|pwd|kennwort")
# unquoted text that is code, not a value: an attribute, a snake or camel case name
_CODE = re.compile(r"[A-Za-z_]\w*(?:\.\w+)+|[A-Za-z]*_\w*|[a-z]+[A-Z]\w*|[A-Z][a-z]+[A-Z]\w*")
_TYPE_WORDS = frozenset(
    {
        "str",
        "string",
        "int",
        "bytes",
        "bool",
        "float",
        "number",
        "boolean",
        "none",
        "null",
        "undefined",
        "any",
        "object",
        "dict",
        "list",
        "self",
        "this",
        "value",
        "input",
        "secretstr",
        "optional",
        "await",
        "async",
        "function",
        "bearer",
        "basic",
        "digest",
    }
)
_VERSION = re.compile(r"[\^~<>=v ]*\d+(?:\.[\dx*]+)+[\w.+\-]*")


def _is_value(name: str, raw: str) -> bool:
    quoted = raw[:1] in ('"', "'")
    value = raw.strip("\"'").strip() if quoted else raw.rstrip(").|>=:`*\\\"'")
    # the opening of a string in code (``f"Bearer {token}"``), not a value of its own
    if re.match(r"[rbuf]{1,2}[\"']", value) or value.lower() in _TYPE_WORDS:
        return False
    if len(value) < 4 or value.startswith(
        ("[REDACTED", "«masked:", "«hidden", "/", "http://", "https://")
    ):
        return False
    if value.lower() in memory_filter._NOT_A_VALUE or memory_filter._PLACEHOLDER.fullmatch(value):
        return False
    if value.lower() in name.lower() or _ABOUT.search(name) or _OTHER_WORD.search(name):
        return False
    if value[0] in "$<{" or "${" in value or _VERSION.fullmatch(value):
        return False
    login = bool(_LOGIN.search(name))
    if not login and value.isdigit():
        return False  # a count of tokens, a session number
    if quoted:
        return " " not in value and "{" not in value
    if any(c in value for c in "([{") or _CODE.fullmatch(value):
        return False
    # a bare word is a password, but rarely a token: "token = token", "cookie: jar"
    return login or not value.isalpha()


def _by_shape(text: str) -> str:
    text = memory_filter._PEM_BLOCK.sub("[REDACTED:private_key]", text)

    def address(m: re.Match[str]) -> str:
        if ":$" in m.group():  # a variable, filled in elsewhere
            return m.group()
        return f"{m.group(1)}{REDACTED}@"

    text = memory_filter._URL_CREDENTIALS.sub(address, text)
    apart = memory_filter._apart(text)
    for name, pattern in memory_filter._PATTERNS:
        if name in ("api_key", "token"):
            text = pattern.sub(f"[REDACTED:{name}]", text)
    text, _ = memory_filter._without_shown(text)

    def key_value(m: re.Match[str]) -> str:
        value = m.group("value")
        if not _is_value(m.group("key"), value):
            return m.group()
        q = value[0] if value[:1] in ('"', "'") else ""
        return f"{m.group('key')}{m.group('sep')}{q}{REDACTED}{q}"

    text = memory_filter._KEY_VALUE.sub(key_value, text)

    def flag(m: re.Match[str]) -> str:
        return f"{m.group(1)}{REDACTED}" if _is_value("password", m.group(2)) else m.group()

    text = memory_filter._CLI_FLAG.sub(flag, text)

    # "das Passwort für den NAS ist X": only when X looks like a value
    def said(m: re.Match[str]) -> str:
        value = m.group("value")
        bare = value.strip(".,;:!?)(")
        looks = value[0] in "\"'`„“«" or any(c.isdigit() or c.isupper() for c in bare[1:])
        if m.group("verb") in ("=", ":", "->") or len(bare) < 4 or not looks:
            return m.group()
        if value.startswith(("[REDACTED", "«masked:")) or "(" in value:
            return m.group()
        return m.group()[: m.start("value") - m.start()] + REDACTED

    text = memory_filter._PASSWORD_VALUE.sub(said, text)
    text, _ = memory_filter._without_apart(text, apart)
    return text


def holds_hidden(tool_input: Any) -> bool:
    """Whether a text in a tool call carries the placeholder of a hidden secret."""
    if isinstance(tool_input, str):
        return HIDDEN in tool_input
    if isinstance(tool_input, dict):
        return any(holds_hidden(v) for v in tool_input.values())
    if isinstance(tool_input, list):
        return any(holds_hidden(v) for v in tool_input)
    return False


def mask_text(text: str, shapes: bool = True) -> str:
    """``text`` as a model may see it. ``shapes=False`` removes only the known secrets."""
    text = _without_known(text)
    if not shapes:
        return text
    masked = _by_shape(text.replace("[REDACTED", _KEPT))
    masked = memory_filter._MARKER.sub(HIDDEN, masked)
    return masked.replace(_KEPT, "[REDACTED")


def mask_payload(payload: dict[str, Any], shapes: bool = True) -> dict[str, Any]:
    """The model request with every text masked. The given objects are never changed; a clean
    payload comes back as it is."""

    def walk(value: Any, key: str = "") -> Any:
        if isinstance(value, str):
            # an image as data: URL is no text, and a base64 run must not be rewritten
            if value.startswith("data:"):
                return value
            new = mask_text(value, shapes)
            return value if new == value else new
        if isinstance(value, list):
            items = [walk(v) for v in value]
            return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
        if isinstance(value, dict):
            changed = {k: walk(v, k) for k, v in value.items()}
            return changed if any(changed[k] is not v for k, v in value.items()) else value
        return value

    out = dict(payload)
    for key in ("messages", "prompt", "input"):
        if key in out:
            out[key] = walk(out[key])
    return out if any(out[k] is not payload[k] for k in out) else payload
