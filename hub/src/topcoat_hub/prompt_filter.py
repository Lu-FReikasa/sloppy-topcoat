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
import bisect
import hashlib
import json
import logging
import re
import threading
from collections import OrderedDict
from typing import Any
from urllib.parse import quote, quote_plus

from sqlalchemy.engine import make_url

from topcoat_hub import memory_filter, secret_layouts

log = logging.getLogger(__name__)

# what stands where a secret was. Its own words, not the memory filter's "[REDACTED]", which also
# stands in real files: a write that carries it would put it into the code (:func:`holds_hidden`)
HIDDEN = "«hidden" + "-secret»"
# what a tool answers when a change carries it: written back, it would replace the real value
NOT_THE_TEXT = (
    f"the change holds {HIDDEN}, which stands for a value hidden from you and is not the text that "
    "is there: leave that line as it is and change other lines, with an edit whose old and new "
    "text do not include it. If only the whole text can be given, say that the person has to "
    "make this change"
)
# a model may write it back with other quotes or in capitals
_ANY_HIDDEN = re.compile("(?i)hidden" + "[-\u2010\u2011\u2013]secret")
# the memory filter writes its own marker; set the ones a text already had aside while it works
_KEPT = "\x00kept-marker\x00"
REDACTED = memory_filter.REDACTED  # written by the rules, turned into HIDDEN at the end
_MIN_KNOWN = 8  # shorter values would blank out ordinary words

# the forms and the pattern that finds them, replaced together and never changed: a request is
# filtered in a thread of its own
_Known = tuple[frozenset[str], re.Pattern[str] | None]
_NONE_KNOWN: _Known = (frozenset(), None)
_known = _NONE_KNOWN
_known_lock = threading.Lock()


def _forms(value: str) -> set[str]:
    """``value`` as it may stand in a text: plain, in JSON, in a URL, in base64 (also as a part of
    a longer base64, whichever of its three positions the value starts at)."""
    raw = value.encode("utf-8")
    forms = {
        value,
        quote(value, safe=""),
        quote(value),
        quote_plus(value),
        json.dumps(value)[1:-1],
        json.dumps(value, ensure_ascii=False)[1:-1],
    }
    for shift in range(3):
        # the characters that hold nothing but bits of the value
        whole = base64.b64encode(b"\0" * shift + raw).decode().rstrip("=")
        end = (shift + len(raw)) * 8 // 6
        part = whole[(shift * 8 + 5) // 6 : end]
        forms |= {part, part.replace("+", "-").replace("/", "_")}
    return forms


def remember(value: str) -> None:
    """Never let ``value`` into a prompt."""
    global _known
    value = value.strip()
    if len(value) < _MIN_KNOWN:
        return
    forms = _forms(value)
    with _known_lock:
        if not forms <= _known[0]:
            forms |= _known[0]
            found = re.compile("|".join(map(re.escape, sorted(forms, key=len, reverse=True))))
            _known = (frozenset(forms), found)


def remember_settings(settings: Any) -> None:
    """The hub's own credentials: the dev token, the database password, the OIDC client secret."""
    remember(settings.dev_admin_token)
    url = make_url(settings.database_url)
    password = str(url.password or "")
    # a password that is also the name of the user, the database or the host is an everyday word:
    # removing it would blank that word out of every prompt
    if password not in (url.username, url.database, url.host):
        remember(password)
    path = settings.oidc_client_secret_file
    if path and path.is_file():
        try:
            remember(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            log.warning("prompt filter: the OIDC client secret file cannot be read")


def forget_all() -> None:
    global _known
    _known = _NONE_KNOWN


def _without_known(text: str) -> str:
    known = _known[1]
    return known.sub(HIDDEN, text) if known is not None else text


# names that only describe a secret: "password_file", "token_type", "max_tokens"
_ABOUT = re.compile(
    r"(?i)(?:label|placeholder|hint|name|type|field|url|uri|file|path|text|title|tokens|count|"
    r"length|len|limit|timeout|scheme|token_key|expires?(?:_in|_at)?|id)$"
)
# words that only contain one of the telling ones: "testsPassed", "author", "secretary"
_OTHER_WORD = re.compile(
    r"(?i)passed|passage|passier|passend|passt(?!oken)|bypass|compass|passiv|passthrough|secretar|author(?!iz)|"
    r"unauthori[sz]ed"
)
_LOGIN = re.compile(r"(?i)pass|pwd|kennwort|(?<![a-z0-9])pw(?![a-z0-9])")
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


# "NAME=value" of an environment file: what follows is the value itself, never code
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
_HINTS = memory_filter._NAME_HINTS + (
    r"|kennwort|(?:encryption|signing|master|account)[_-]?key|(?<![a-z0-9])pw(?![a-z0-9])"
)
_HINT = re.compile("(?i)" + _HINTS)
# "https://auth.example.lan:8443/x": the port of a host whose name holds one of the words
_PORT = re.compile(r"\d{1,5}(?:/[^\s@]*)?")
_HOST_ENDS = re.compile(r"[^\s@]{0,400}+(?!@)")  # with "@" further on it was a user's name
_PATH = re.compile(r"/[\w.\-]+(?:[/:][\w.\-]*)+|/[A-Za-z_.\-]+")
_VARIABLE = re.compile(r"\$[\w:>\-\[\]'\".(){}]*|<[^<>]*>?|\{[^{}]*\}*")
_FILLED_IN = re.compile(r"\{[^{}]*\}")
_CALL = re.compile(r"[\w.:]*[(\[{]")


def _mixed(word: str) -> bool:
    """A word of a longer text that looks like a password: letters and digits, long or with a
    symbol ("Tr0ub4dor!"), not "8", "SHA256" or "oauth2"."""
    bare = word.strip(".,;:!?)(")
    return (
        any(c.isdigit() for c in bare)
        and any(c.isalpha() for c in bare)
        and (len(bare) >= 8 or (len(bare) >= 6 and any(not c.isalnum() for c in bare)))
        and not memory_filter._METHOD.fullmatch(bare)
        and not _VERSION.fullmatch(bare)
    )


def _is_value(name: str, value: str, quoted: bool, env: bool = False) -> bool:
    """Is ``value``, which stands beside ``name``, a secret and not code or a word about one?"""
    value = value.strip()
    low = value.lower()
    if len(value) < 4 or low in _TYPE_WORDS or low in memory_filter._NOT_A_VALUE:
        return False
    if value.startswith(("[REDACTED", "«masked:", "«hidden", _KEPT, "http://", "https://")):
        return False
    if low in name.lower() or _ABOUT.search(name) or not _HINT.search(_OTHER_WORD.sub(" ", name)):
        return False
    if memory_filter._PLACEHOLDER.fullmatch(value) or _VARIABLE.fullmatch(value):
        return False
    # "$(…)" runs a command, "${NAME:?…}" says what is missing
    if value.startswith(("$(", "?")) or "${" in value:
        return False
    if _VERSION.fullmatch(value) or _PATH.fullmatch(value):
        return False
    login = bool(_LOGIN.search(name))
    digit = any(c.isdigit() for c in value)
    if not login and value.lstrip("+-").isdigit():
        return False  # a count of tokens, a session number
    if quoted:
        fixed = _FILLED_IN.sub("", value)
        if fixed != value and not any(c.isdigit() for c in fixed):
            return False  # a text that code fills in
        if any(c.isspace() for c in value):
            return any(map(_mixed, value.split()))
        return True
    if not env:
        if any(c in value for c in "([{"):
            call = _CALL.match(value)
            # a name in front of a bracket is code, unless it looks like a key itself
            if call and not (
                _mixed(call.group()[:-1]) or (digit and any(c in "!#%&?^~" for c in value))
            ):
                return False
        elif _CODE.fullmatch(value) and not (login and digit and "." not in value):
            return False
    # a bare word is a password, but rarely a token: "token = token", "cookie: jar"
    return login or not value.isalpha()


# a name that says its value is a secret, what stands between them, and the value. The quotes may
# be escaped, however deep: most of what an agent reads is text inside JSON
_NAME = (
    r"(?<![A-Za-z0-9_.\-])(?=[A-Za-z0-9_.\-]*?(?:" + _HINTS + r"))"
    r"(?P<key>[A-Za-z0-9_.\-]++)"
)
_IS = r"(?:\\{0,16}[\"'`]\]?)?[ \t]*(?:=>|:=|=(?!=)|:)[ \t]*"
# a quote, a backslash or a tag that ends the text around the value ends the value
_BARE = (
    r"(?P<bare>(?:[^\s,;}\]\"'`\\<]|[\"'](?=[^\s,;:)}\]\"'`\\/<>])|\\(?![nrt\"'\\])|<(?!/))"
    r"{1,400}+)"
)
_QUOTE = r"(?P<q>\\{0,16}[\"'`])(?P<quoted>(?:(?!(?<!\\)(?P=q))[^\r\n]){1,400}+)(?P=q)"
_NAMED = re.compile(
    rf"(?i){_NAME}(?P<sep>{_IS}"
    # "name: type = " in front of a string
    r"|\??:[ \t]*[A-Za-z_&][\w.\[\]|<>, &]{0,60}?=(?!=)[ \t]*(?=[rbuf]{0,2}\\{0,16}[\"'`]))"
    rf"(?:[rbuf]{{0,2}}{_QUOTE}|{_BARE})"
)
_NEXT_NAME = re.compile(rf"(?i){_NAME}{_IS}")
# "--db-password value"
_FLAG = re.compile(
    rf"(?i)(?<![\w\-])--?(?=[\w\-]{{0,60}}?(?:{memory_filter._NAME_HINTS}))(?P<key>[\w\-]{{1,80}}+)"
    rf"[ \t]+(?!-)(?:{_QUOTE}|{_BARE})"
)
# the rest of a bare value: a password may hold a comma or a bracket, another setting is none
_REST = re.compile(
    r"(?:[^\s,;}\]\"'`\\<]|[,;}\]](?=[^\s,;}\]\"'`\\<])(?![\w.\-]*[\"']?[ \t]*[=:]))*+"
)


def _without_named(text: str) -> str:
    out: list[str] = []
    done = pos = 0
    while (m := _NAMED.search(text, pos)) is not None:
        quoted = m.group("quoted") is not None
        start, end = m.span("quoted" if quoted else "bare")
        whole = end
        if not quoted and (after := _NEXT_NAME.search(text, start + 1, end + 40)) is not None:
            end = min(end, after.start())  # the next name is no part of this value
        value = text[start:end]
        if not quoted:
            value = value.rstrip(").|>:*")
        key = m.group("key")
        if text[m.start() - 1 : m.start()] == "\\" and key[0] in "nrt":
            key = key[1:]  # the line break before the name, in JSON
        env = m.group("sep") == "=" and _ENV_NAME.fullmatch(key) is not None
        host = text[max(0, m.start() - 3) : m.start()] == "://" and m.group("sep") == ":"
        host = host and _HOST_ENDS.match(text, end) is not None
        if (host and _PORT.fullmatch(value)) or not _is_value(key, value, quoted, env):
            pos = start  # another name may stand inside the value
            continue
        out += [text[done:start], REDACTED]
        end = start + len(value)
        if not quoted and end == whole:
            end = _REST.match(text, end).end()  # type: ignore[union-attr]
        done = pos = end
    return "".join([*out, text[done:]]) if out else text


_ESCAPED = re.compile(r"(?<!\\)(\\++)([\"'nrt])")


def _plain(text: str) -> tuple[str, list[int], list[int]]:
    """``text`` with escaped quotes and line breaks as such, however deep the escape. With it the
    places in the result where backslashes were left out, and how many were up to there."""
    out: list[str] = []
    places, left_out = [0], [0]
    done = size = 0
    for m in _ESCAPED.finditer(text):
        part = text[done : m.start()]
        out += [part, m.group(2) if m.group(2) in "\"'" else "\n"]
        size += len(part)
        places.append(size)
        left_out.append(left_out[-1] + len(m.group(1)))
        size += 1
        done = m.end()
    return "".join([*out, text[done:]]), places, left_out


_KEYS = (
    *(p for name, p in memory_filter._PATTERNS if name in ("api_key", "token")),
    # keys of other services, by the start their makers gave them
    re.compile(
        r"(?<![A-Za-z0-9_\-])(?:(?:glpat|gldt|glrt|tskey-[a-z]{2,12}|dop_v1|xapp|GOCSPX)[\-_]"
        r"[A-Za-z0-9_\-]{16,}|(?:hf|npm|pypi)[_\-][A-Za-z0-9_\-]{30,}|(?:sk|rk)_live_[A-Za-z0-9]{16,}"
        r"|SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}|AGE-SECRET-KEY-1[A-Z0-9]{20,})"
    ),
)
_WORD = (  # in quotes all of it, else up to what ends an argument
    r"(?:(?P<q>[\"'`])(?P<quoted>(?:(?!(?P=q))[^\r\n]){6,400}+)(?P=q)"
    r"|[\"'`]?(?P<bare>[^\s\"'`,;(){}\[\]<>|\\]{6,400}+))"
)
_WITH_NAME = rf"(?<![\w.\-])[\w.\-]{{0,60}}?(?:{_HINTS})[\w.\-]{{0,60}}+"
# a name and its value without "=" or ":" between them. Much ordinary text stands like this too,
# so only a value with letters and digits counts (:func:`_mixed`)
_BESIDE = tuple(
    re.compile("(?i)" + pattern)
    for pattern in (
        # password "X", requirepass X, IDENTIFIED BY 'X', setPassword("X"), define('PASSWORD', 'X')
        rf"(?:(?P<key>{_WITH_NAME})|\bidentified[ ]by)"
        rf"(?:[ \t]{{1,8}}|[ \t]{{0,8}}\([ \t]{{0,8}}|[\"'][ \t]{{0,8}},[ \t]{{0,8}}){_WORD}",
        rf"(?<![\w.\-])(?P<key>pw)[\"']?[ \t]{{0,8}}[:=][ \t]{{0,8}}{_WORD}",
        # name: PASSWORD, value: X (on the next line or in the same object)
        rf"\b(?:name|key)[\"']?[ \t]{{0,8}}:[ \t]{{0,8}}[\"']?(?P<key>{_WITH_NAME})[\"']?"
        rf"\s{{0,4}},?\s{{0,80}}[\"']?value[\"']?[ \t]{{0,8}}:[ \t]{{0,8}}{_WORD}",
        # password: |, and the value on the next line
        rf"(?P<key>{_WITH_NAME})[\"']?[ \t]{{0,8}}:[ \t]{{0,8}}[|>][+\-]?[ \t]{{0,8}}\r?\n"
        rf"[ \t]{{1,40}}{_WORD}",
        rf"\bauthorization[\"']?[ \t]{{0,8}}[:=][ \t]{{0,8}}[\"']?token[ \t]{{1,8}}{_WORD}",
        rf"\bdocker[ \t]+login\b[^\n|;&]{{0,200}}?[ \t]-p[ \t]{{1,8}}{_WORD}",
    )
)


def _is_beside(m: re.Match[str]) -> bool:
    name = m.groupdict().get("key") or ""
    value = (m.group("quoted") or m.group("bare")).strip(".:!?*")
    if _ABOUT.search(name) or not _HINT.search(_OTHER_WORD.sub(" ", name) if name else "token"):
        return False
    return (
        any(map(_mixed, value.split()))
        and not (_CODE.fullmatch(value) or _PATH.fullmatch(value) or "=" in value.rstrip("="))
        and not memory_filter._PLACEHOLDER.fullmatch(value)
        and not value.startswith(("$", "«", "/", "http://", "https://", _KEPT))
    )


def _in_layout(value: str, kind: int) -> bool:
    """The memory filter's test, but code, a path or an address is no value."""
    bare = value.strip(".:!?* ")
    if not memory_filter._in_layout(value, kind) or bare.startswith(("$", "«", _KEPT)):
        return False
    if kind in (secret_layouts.COMMAND, secret_layouts.DIGITS):
        return True
    return any(map(_mixed, bare.split())) and not (
        _CODE.fullmatch(bare)
        or _PATH.fullmatch(bare)
        or "=" in bare.rstrip("=")
        or bare.startswith(("/", "http://", "https://"))
    )


def _is_number(name: str, value: str) -> bool:
    """A PIN or a token of digits only."""
    return value.isdigit() and bool(secret_layouts.values(f"{name}: {value}", _in_layout))


def _without_keys(text: str) -> str:
    """Private keys, API keys and tokens, whatever stands around them."""
    plain, places, left_out = _plain(text)
    spans = [m.span() for p in (*memory_filter.PRIVATE_KEYS, *_KEYS) for m in p.finditer(plain)]
    if len(places) > 1:  # the memory filter's other forms, read in the text without its escapes
        for p, counts, _ in (*memory_filter._APART, *memory_filter._PAIRS, *memory_filter._SHOWN):
            for m in p.finditer(plain):
                if memory_filter._is_shown(m, counts):
                    value = m.group("value")
                    start = m.start("value") + len(value) - len(value.lstrip("\"'`"))
                    spans.append((start, start + len(value.strip("\"'`"))))
        said = {v.strip("\"'` ") for v in memory_filter._declared(plain)}
        if said := {v for v in said if len(v) >= 6}:
            spans += [m.span() for m in re.finditer("|".join(map(re.escape, said)), plain)]
    return _without_spans(text, places, left_out, spans)


def _without_beside(text: str) -> str:
    """The values that stand beside their name (:data:`_BESIDE`)."""
    plain, places, left_out = _plain(text)
    spans = [
        m.span("bare" if m.group("quoted") is None else "quoted")
        for p in _BESIDE
        for m in p.finditer(plain)
        if _is_beside(m)
    ]
    return _without_spans(text, places, left_out, spans) if spans else text


def _without_spans(
    text: str, places: list[int], left_out: list[int], spans: list[tuple[int, int]]
) -> str:
    """``text`` without these places of its plain form (:func:`_plain`)."""

    def at(place: int) -> int:
        return place + left_out[bisect.bisect_right(places, place) - 1]

    out, done = [], 0
    for first, last in sorted(spans):
        if last <= first:
            continue
        start, end = at(first), at(last - 1) + 1
        if start >= done:
            out += [text[done:start], REDACTED]
        done = max(done, end)
    return "".join([*out, text[done:]]) if out else text


# the end of the text a value stands in, when that text stands in JSON: `X", "next": ...`
_TEXT_ENDS = re.compile(r"(?<![\\\"])(?:\\{0,16}\")+(?=[,}\]:]|$)")


# a one-time code in a URL, and a token named in a sentence (it holds a digit)
_URL_CODE = re.compile(r"(?i)([?&]code=)(?!\[REDACTED|«masked:)[A-Za-z0-9._~%+/-]{8,}")
_SAID_TOKEN = re.compile(
    r"(?i)(\b(?:token|secret|api key) is )[A-Za-z_+/=-]{0,40}[0-9][A-Za-z0-9_+/=-]{11,}"
)


def _by_shape(text: str) -> str:
    apart, pairs = memory_filter._apart(text), memory_filter._pairs(text)
    layouts = secret_layouts.values(text, _in_layout)

    def address(m: re.Match[str]) -> str:
        # a variable, filled in elsewhere
        if ":$" in m.group() or re.search(r":\{\w*\}@", m.group()):
            return m.group()
        return f"{m.group(1)}{REDACTED}@"

    text, _ = memory_filter._without_apart(text, [])  # whole cookie headers, before a part is gone
    text = _without_keys(text)
    text = memory_filter._URL_CREDENTIALS.sub(address, text)
    text, _ = memory_filter._without_shown(text)
    text = _without_named(text)

    def flag(m: re.Match[str]) -> str:
        kind = "bare" if m.group("quoted") is None else "quoted"
        if not _is_value(m.group("key"), m.group(kind), kind == "quoted"):
            return m.group()
        (start, end), at = m.span(kind), m.start()
        return m.group()[: start - at] + REDACTED + m.group()[end - at :]

    text = _without_beside(_FLAG.sub(flag, text))  # last: it reads less of a value than the others

    # "das Passwort für den NAS ist X": only when X looks like a value
    def said(m: re.Match[str]) -> str:
        value = m.group("value")
        if end := _TEXT_ENDS.search(value, 1):
            value = value[: end.start()]
        bare = value.strip(".,;:!?)(")
        looks = value[0] in "\"'`„“«" or any(c.isdigit() or c.isupper() for c in bare[1:])
        if m.group("verb") in ("=", ":", "->") or len(bare) < 4 or not looks:
            return m.group()
        if value.startswith(("[REDACTED", "«masked:", _KEPT)) or "(" in value:
            return m.group()
        at = m.start("value") - m.start()
        return m.group()[:at] + REDACTED + m.group()[at + len(value) :]

    text = memory_filter._PASSWORD_VALUE.sub(said, text)
    for pattern in (_URL_CODE, _SAID_TOKEN):
        text = pattern.sub(lambda m: m.group(1) + REDACTED, text)
    text, _ = memory_filter._without_apart(text, apart)
    text, _ = memory_filter._without_pairs(text, pairs)
    return secret_layouts.without(text, layouts, REDACTED)


def holds_hidden(tool_input: Any) -> bool:
    """Whether a text in a tool call carries the placeholder of a hidden secret."""
    if isinstance(tool_input, str):
        return _ANY_HIDDEN.search(tool_input) is not None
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


# A run sends its whole history with every request: what a text became, by its digest (no text
# and no secret is kept, only the masked form where it differs)
_SEEN_MAX, _SEEN_FROM = 4096, 500
_SEEN_CHARS = 16_000_000  # of the masked forms, all together
_seen: OrderedDict[bytes, str | None] = OrderedDict()
_seen_chars = 0
_seen_lock = threading.Lock()


def _masked(text: str, shapes: bool) -> str:
    global _seen_chars
    if len(text) < _SEEN_FROM:
        return mask_text(text, shapes)
    # with what is known now: one more known secret, and every text is read anew
    head = f"{shapes}:{hash(_known[0])}:".encode()
    key = hashlib.sha256(head + text.encode("utf-8", "surrogatepass")).digest()
    with _seen_lock:
        if key in _seen:
            _seen.move_to_end(key)
            old = _seen[key]
            return text if old is None else old
    new = mask_text(text, shapes)
    with _seen_lock:
        if key not in _seen:  # else another request read the same text meanwhile
            _seen[key] = None if new == text else new
            _seen_chars += len(_seen[key] or "")
        while len(_seen) > _SEEN_MAX or _seen_chars > _SEEN_CHARS:
            _seen_chars -= len(_seen.popitem(last=False)[1] or "")
    return new


def _arguments(text: str, shapes: bool) -> str:
    """The arguments of a tool call: JSON before and after, a model server refuses anything else."""
    try:
        args = json.loads(text)
    except (ValueError, RecursionError):
        return _masked(text, shapes)

    def walk(value: Any, key: str) -> Any:
        if isinstance(value, str):
            if shapes and key and (_is_value(key, value, True) or _is_number(key, value)):
                return HIDDEN
            return _masked(value, shapes)
        if isinstance(value, dict):
            named = value.get("name") or value.get("key")  # {"name": "PASSWORD", "value": "X"}
            named = named if isinstance(named, str) else "value"
            return {
                _masked(k, shapes): walk(v, named if k == "value" else k) for k, v in value.items()
            }
        if isinstance(value, list):
            return [walk(v, key) for v in value]
        return value

    new = walk(args, "")
    return text if new == args else json.dumps(new, ensure_ascii=False)


_IMAGE = re.compile(r"data:[\w.+\-]+/[\w.+\-]+;base64,")


def mask_payload(payload: dict[str, Any], shapes: bool = True) -> dict[str, Any]:
    """The model request with every text masked. The given objects are never changed; a clean
    payload comes back as it is."""

    def walk(value: Any, shapes: bool, key: str = "") -> Any:
        if isinstance(value, str):
            # an image as data: URL is no text, and a base64 run must not be rewritten
            if key == "url" and _IMAGE.match(value):
                return value
            new = _arguments(value, shapes) if key == "arguments" else _masked(value, shapes)
            return value if new == value else new
        if isinstance(value, list):
            items = [walk(v, shapes) for v in value]
            return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
        if isinstance(value, dict):
            changed = {k: walk(v, shapes, k) for k, v in value.items()}
            return changed if any(changed[k] is not v for k, v in value.items()) else value
        return value

    # the tools, the wanted form of the answer and the like are the hub's own texts: only what the
    # hub holds itself is looked for there
    out = {
        k: v if k == "model" else walk(v, shapes and k in ("messages", "prompt", "input"))
        for k, v in payload.items()
    }
    return out if any(out[k] is not payload[k] for k in out) else payload
