"""Layouts in which a secret stands beside what names it, for :mod:`topcoat_hub.memory_filter`.

Each layout only says where a value stands. Whether that value counts is decided by its kind and by
the caller's :data:`Shows`, since much ordinary text has the same form.
"""

import bisect
import re
from collections.abc import Callable, Iterator

# a command or a header that takes nothing else; only a value of letters and digits; digits; a text
# in quotes behind the word "password"
COMMAND, MIXED, DIGITS, SENTENCE = range(4)
# (value, kind) -> is it a secret, and no placeholder, version or name of a method?
Shows = Callable[[str, int], bool]

# --- the text without its escapes --------------------------------------------------------------

_EQUALS = "\x01"  # a "=" or ":" that was written as an escape
_SIGNS = {
    "22": '"', "27": "'", "3d": _EQUALS, "3a": _EQUALS, "26": "&", "3c": "<", "3e": ">",
    "quot": '"', "#34": '"', "#x22": '"', "apos": "'", "#39": "'", "#x27": "'", "amp": "&",
    "lt": "<", "gt": ">", "#61": _EQUALS, "#x3d": _EQUALS, "n": "\n", "r": "\n", "t": "\n",
    '"': '"', "'": "'",
}  # fmt: skip
_ESCAPE = re.compile(
    r"(?i)(?<!\\)\\++(?:u00(?P<u>2[267]|3[acde])|(?-i:(?P<c>[\"'nrt])))"
    r"|%(?:25)?(?P<p>2[267]|3[ad])"
    r"|&(?P<h>quot|apos|amp|lt|gt|#0?3[49]|#61|#x(?:2[27]|3d));"
)


def _decoded(text: str) -> tuple[str, list[int], list[int]]:
    """``text`` with each escaped sign as itself, however it was written. With it the places in the
    result behind which characters are missing, and how many are missing up to there."""
    out: list[str] = []
    places, missing = [0], [0]
    done = size = 0
    for m in _ESCAPE.finditer(text):
        sign = _SIGNS[(m.group(m.lastgroup or 0)).lower().replace("#0", "#")]
        out += [text[done : m.start()], sign]
        size += m.start() - done + 1
        places.append(size)
        missing.append(missing[-1] + m.end() - m.start() - 1)
        done = m.end()
    return "".join([*out, text[done:]]), places, missing


# --- the layouts -------------------------------------------------------------------------------

_LOGIN = r"passw(?:or[dt]|d)|passphrase|kennwort|(?<![a-z])pwd?(?![a-z])"
_KEY = r"secret|token(?!s|i)|(?:api|access|private|encryption|signing)[_\-]?key"
_ABOUT = (
    r"(?![\w.\-]{0,80}(?:label|placeholder|hint|name|type|field|url|uri|file|path|text|title|error|"
    r"length|count|limit|policy|rules?|id)(?![\w.\-]))"
)


def _name(words: str) -> str:
    return rf"(?<![\w.\-])(?=[\w.\-]{{0,60}}?(?:{words})){_ABOUT}[\w.\-]{{1,80}}+"


_ANY_NAME = _name(f"{_LOGIN}|{_KEY}")
_QUOTED = r"(?P<q>[\"'`])(?P<quoted>(?:(?!(?P=q))[^\r\n]){4,400}+)(?P=q)"
_WORD = rf"(?:{_QUOTED}|(?P<bare>[^\s\"'`,;(){{}}\[\]<>|&]{{4,400}}+))"
_LINE = rf"(?:{_QUOTED}|(?P<bare>[^\s\"'`]{{4,400}}+))[ \t]{{0,8}},?(?=[\r\n\"'`]|\Z)"
_S = r"[ \t]{0,8}"
_IS = rf"[\"']?{_S}[:=]{_S}"
_FIRST = r"(?:[\w.]{1,60}|\"[^\"\n]{0,80}\"|'[^'\n]{0,80}')"  # another argument
_STDIN = r"(?:--password-stdin|\bsudo[ \t]+-S\b|--passphrase-fd|\bchpasswd\b)"
_POWERSHELL = r"\bConvertTo-SecureString\b"

# as an argument: no sentence about a secret and no text of several lines
_ARGUMENT = rf"(?![\"'`][^\"'`\r\n]{{0,400}}(?:\\n|:[ ])){_QUOTED}"
_LAYOUTS: tuple[tuple[re.Pattern[str], int], ...] = tuple(
    (re.compile("(?i)" + pattern), kind)
    for pattern, kind in (
        # name: PASSWORD, value: X, on the next line or in the same object, in either order
        (
            rf"\b(?:name|key){_IS}[\"']?{_ANY_NAME}[\"']?{_S},?\s{{0,80}}[\"']?\bvalue{_IS}{_WORD}",
            MIXED,
        ),
        (
            rf"[\"']value[\"']{_S}:{_S}{_QUOTED}{_S},\s{{0,80}}[\"'](?:name|key)[\"']{_S}:{_S}"
            rf"[\"']{_ANY_NAME}[\"']",
            MIXED,
        ),
        # the value on the line below its name
        (
            rf"(?:(?m:^)|(?<=[\"'`]))[ \t#*\-]{{0,40}}[\"']?{_ANY_NAME}[\"'*]{{0,2}}{_S}[:=]?{_S}"
            rf"(?:[|>][+\-]?{_S})?\r?\n[ \t]{{0,40}}{_LINE}",
            MIXED,
        ),
        # setPassword("X"), set_password(user, "X"), define("PASSWORD", "X")
        (
            r"(?<![\w.\-])(?:[\w\-]{1,40}\.){0,4}(?!(?:get|check|has|is|test|find|load|read|fetch|"
            rf"verify|validate|parse)(?-i:(?![a-z])))(?=[\w\-]{{0,60}}?(?:{_LOGIN}|{_KEY}))"
            rf"[\w\-]{{1,80}}+\({_S}(?:{_FIRST}{_S},{_S})?{_ARGUMENT}{_S}[,)]",
            MIXED,
        ),
        (rf"\({_S}[\"']{_ANY_NAME}[\"']{_S},{_S}{_ARGUMENT}{_S}[,)]", MIXED),
        # login("me", "X"), auth=("me", "X")
        (
            r"\b(?:log_?in|sign_?in|authenticate|(?:http)?_?basic_?auth|auth[ \t]{0,8}=)"
            rf"{_S}\({_S}{_FIRST}{_S},{_S}{_ARGUMENT}",
            MIXED,
        ),
        # every part of a cookie header
        (
            rf"\bcookie{_IS}[\"']?(?P<bare>[^\s=;,\"']{{1,100}}=[^\s;,\"']{{0,1000}}"
            rf"(?:[;,]{_S}[^\s=;,\"']{{1,100}}(?:=[^\s;,\"']{{0,1000}})?){{1,60}}+)",
            COMMAND,
        ),
        (
            r"(?<![\w.\-])(?:[\w.\-]{0,20}session[_\-]?id|\w{0,10}sessid|connect\.sid)"
            rf"{_IS}{_WORD}",
            MIXED,
        ),
        # digits only: a long token, a PIN ("pin: 17" is one of a board)
        (rf"{_name(_KEY)}{_IS}[\"']?(?P<bare>\d{{10,80}})(?![\w.])", DIGITS),
        (
            r"(?<![\w.])(?:[a-z]{1,20}[_\- ])?pin"
            rf"(?:{_IS}|[ \t]{{1,8}}(?:is|ist|lautet)[ \t]{{1,8}})[\"']?"
            r"(?P<bare>\d{4,12})(?![\w.])",
            DIGITS,
        ),
        (r"(?-i:\bPIN)[ \t]{1,8}(?P<bare>\d{4,12})(?![\w.])", DIGITS),
        # commands
        (
            r"\bnet[ \t]+use[ \t]++(?:(?:[a-z]:|\*)[ \t]++)?+(?:\\\\[^\s/]{1,200}+|(?=\n))"
            r"(?:\n[^\s/]{1,200}+)?"
            rf"[ \t]+(?![/*]){_WORD}",
            COMMAND,
        ),
        (rf"\bnet[ \t]+use\b[^|;&]{{0,300}}?/user:[^\s/]{{1,100}}[ \t]+(?![/*]){_WORD}", COMMAND),
        (
            r"\b(?:echo|printf)[ \t]+(?:-[a-z]{1,3}[ \t]+){0,3}(?:[\"']?%s\s?[\"']?[ \t]+)?"
            rf"{_WORD}[ \t]*\|[^\n|]{{0,300}}?{_STDIN}",
            COMMAND,
        ),
        (rf"--password-stdin\b[^\n|;]{{0,200}}?<<<[ \t]*{_WORD}", COMMAND),
        (
            rf"{_POWERSHELL}(?=[^\n|;]{{0,300}}-AsPlainText)"
            rf"(?:[ \t]+-(?:String|AsPlainText|Force)\b){{0,3}}[ \t]+(?!-){_WORD}",
            COMMAND,
        ),
        (rf"{_QUOTED}[ \t]*\|[ \t]*{_POWERSHELL}", COMMAND),
        (r"\buserPassword::?[ \t]*(?P<bare>[^\s\"'\\]{4,400})", COMMAND),
        # an address whose password holds "@"
        (
            r"://[^\s:/@\"'<>]{0,100}:(?P<bare>[^\s/\"'<>,]{1,200}@[^\s/\"'<>@,]{0,200})@(?=[\w.\[])",
            COMMAND,
        ),
        # a text in quotes, a quote without its end, and "=" written as an escape
        (rf"{_name(_LOGIN)}{_IS}{_QUOTED}", SENTENCE),
        (rf"{_ANY_NAME}(?:{_IS}|[\"']?{_S}{_EQUALS}{_S}){_QUOTED}", MIXED),
        (rf"{_ANY_NAME}{_IS}[\"'`](?P<bare>[^\s\"'`,;(){{}}\[\]<>|&]{{4,400}}+)", MIXED),
        (rf"{_ANY_NAME}[\"']?{_S}{_EQUALS}{_S}{_WORD}", MIXED),
    )
)


def mixed(value: str) -> bool:
    """Does a word of ``value`` look like a password: letters and digits, long or with a sign?"""
    for word in value.split():
        bare = word.strip(".,;:!?)(")
        letters, digits = any(map(str.isalpha, bare)), any(map(str.isdigit, bare))
        if letters and digits and (len(bare) >= 8 or (len(bare) >= 6 and not bare.isalnum())):
            return True
    return False


def _spans(text: str, shows: Shows) -> Iterator[tuple[int, int]]:
    for pattern, kind in _LAYOUTS:
        for m in pattern.finditer(text):
            group = "quoted" if m.groupdict().get("quoted") is not None else "bare"
            if shows(m.group(group), kind):
                yield m.span(group)


def values(text: str, shows: Shows) -> set[str]:
    """The secrets of ``text`` in these layouts, each as it is written there."""
    found = {text[start:end] for start, end in _spans(text, shows)}
    plain, places, missing = _decoded(text)
    if len(places) == 1:
        return found

    def at(place: int) -> int:
        return place + missing[bisect.bisect_right(places, place) - 1]

    return found | {text[at(start) : at(end - 1) + 1] for start, end in _spans(plain, shows)}


_MARKER = re.compile(r"\[REDACTED[^\]]*\]")
_LONGEST = 400
# no part of a longer word; an escaped sign in front of it is none
_STARTS = r"(?:(?<![A-Za-z0-9])|(?<=%[0-9A-Fa-f]{2})|(?<=\\u00[0-9A-Fa-f]{2})|(?<=\\[nrt]))"

_GOES_ON = re.compile(r"[A-Za-z0-9]")
_HEAD = 3  # no value is shorter


def _parts(found: set[str]) -> tuple[set[str], set[str]]:
    """What can be left of a value of several words, before and behind the part that is gone."""
    before, behind = set(), set()
    for value in found:
        for m in re.finditer(r"(?<=[^A-Za-z0-9])|(?=[^A-Za-z0-9])", value):
            if 3 <= m.start() <= _LONGEST:
                before.add(value[: m.start()])
            if 3 <= len(value) - m.start() <= _LONGEST:
                behind.add(value[m.start() :])
    return before, behind


def _without_parts(text: str, found: set[str]) -> str:
    """``text`` without the rest of a value of which another rule took a part."""
    before, behind = _parts(found)
    if not before and not behind:
        return text
    before_sizes, behind_sizes = ({len(v) for v in part} for part in (before, behind))
    out, done = [], 0
    for m in _MARKER.finditer(text):
        start, end = m.span()
        ahead = [n for n in before_sizes if text[max(done, start - n) : start] in before]
        rest = [n for n in behind_sizes if text[end : end + n] in behind]
        out += [text[done : start - max(ahead, default=0)], m.group()]
        done = end + max(rest, default=0)
    return "".join([*out, text[done:]])


def without(text: str, found: set[str], marker: str) -> str:
    """``text`` with ``marker`` wherever one of the values :func:`values` found stands. Last of
    all rules, so that none of those finds less."""
    if not found:
        return text

    # by their first signs, each with the lengths to try: one long pattern of all values would read
    # every place of the text once per value
    sizes: dict[str, set[int]] = {}
    for value in found:
        sizes.setdefault(value[:_HEAD], set()).add(len(value))
    longest_first = {head: sorted(ns, reverse=True) for head, ns in sizes.items()}
    signs = "".join(sorted({re.escape(value[0]) for value in found}))

    out, done = [], 0
    for m in re.finditer(rf"{_STARTS}(?=[{signs}])", text):
        start = m.start()
        if start < done:
            continue
        for size in longest_first.get(text[start : start + _HEAD], ()):
            value, end = text[start : start + size], start + size
            if value not in found or _GOES_ON.match(text, end):
                continue
            # a few digits are a PIN only beside that word
            short = value.isdigit() and size < 10
            near = text[max(0, start - 40) : start].lower()
            if not short or "pin" in near:
                out += [text[done:start], marker]
                done = end
            break
    text = "".join([*out, text[done:]])
    return _without_parts(text, found)
