"""Secret filter for the assistant's memory and, later, for knowledge chunks (D19).

Deterministic patterns for credentials, keys, tokens and account numbers. A text that matches
is **never stored**; the caller logs the *name of the rule* (never the value). The patterns
lean towards over-blocking: a note that is wrongly refused costs a sentence, a stored password
costs much more. The model check that complements this filter is part of the extraction and
consolidation prompts (:mod:`topcoat_hub.memory`).
"""

import base64
import re
from collections.abc import Callable

from topcoat_hub import secret_layouts

_UUID = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")

# "<secret word> [up to a few words] <is | = | : | set to> <value>". The word may be the end of a
# compound ("Routerpasswort", "client_secret"), a few words may stand between it and the verb ("das
# Passwort für den NAS ist …", "the password of the router is …"), and "was set to" counts as "is".
_CREDENTIAL_WORD = (
    r"(?:\w*(?:passwort|password|passwd|kennwort|passphrase|geheimzahl|zugangscode|secret|"
    r"geheimnis)|pwd|pin)"
)
_QUALIFIER = r"(?:[ \t]+[^\W\d_][\w\-./]*){0,4}?"  # words only: a comma or a colon ends it
_IS = (
    r"(?:(?:ist|is)[ \t]+(?:jetzt|nun|now)|wurde[ \t]+(?:auf|zu)|ist|lautet|is|heißt|heisst|=|:|->|"
    r"(?:gesetzt|geändert|geaendert|changed|set)[ \t]+(?:auf|to))"
)
_PASSWORD_CLAUSE = rf"\b{_CREDENTIAL_WORD}\b{_QUALIFIER}\W{{0,3}}{_IS}\W{{0,3}}[^\s]{{3,}}"

# "https://" and the like, from where its run of characters starts: each run is read once
_SCHEME = (
    r"(?<![a-zA-Z0-9+.\-])(?>(?<!\w)(?=[a-zA-Z])|[a-zA-Z0-9+.\-]*?[+.\-](?=[a-zA-Z]))"
    r"[a-zA-Z0-9+.\-]*+://"
)

# name -> compiled pattern; the first that matches names the block.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern))
    for name, pattern in (
        (
            "private_key",
            r"-----BEGIN (?:[A-Z0-9 ]*PRIVATE|PGP SECRET) KEY|---- BEGIN SSH2 [A-Z0-9 ]*PRIVATE KEY"
            r"|Private-Lines: \d",
        ),
        ("password", r"(?i)" + _PASSWORD_CLAUSE),
        ("api_key", r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}"),
        ("api_key", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
        ("api_key", r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
        ("api_key", r"\bAKIA[0-9A-Z]{16}\b"),
        ("api_key", r"\bAIza[0-9A-Za-z_\-]{30,}"),
        ("api_key", r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),
        ("api_key", r"\btc_[A-Za-z0-9_\-]{20,}"),  # this hub's own API keys
        ("token", r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),  # JWT
        ("token", r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{16,}=*"),
        ("url_credentials", _SCHEME + r"[^\s:/@]+:[^\s@/]+@"),
    )
)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-+/=]{32,}")


def _iban_ok(candidate: str) -> bool:
    iban = candidate.replace(" ", "")
    if not 15 <= len(iban) <= 34:
        return False
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(c, 36)) for c in rearranged)
    return int(digits) % 97 == 1


def _luhn_ok(candidate: str) -> bool:
    digits = [int(c) for c in candidate if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# "ohne Passwort", "without password", "kein Passwort": the sentence says there is none
_NEGATED = re.compile(r"(?i)\b(?:ohne|without|kein|keine|keinem|keinen|no)[ \t]*$")


_PASSWORD_VALUE = re.compile(
    rf"(?i)\b{_CREDENTIAL_WORD}\b{_QUALIFIER}(?P<pre>\W{{0,3}})(?P<verb>{_IS})(?P<post>\W{{0,3}})(?P<value>[^\s]{{3,}})"
)
# values after "Passwort:" / "password=" that say there is none, or where to look: not secrets
_NOT_A_VALUE = frozenset(
    (
        "siehe", "see", "none", "kein", "keins", "keine", "nicht", "nein", "no", "n/a", "tbd",
        "todo", "unbekannt", "unknown", "leer", "empty", "entfällt", "entfaellt", "deaktiviert",
        "disabled", "erforderlich", "required", "optional", "vorhanden", "nirgends", "ja", "yes",
        "true", "false", "an", "aus", "on", "off",
    )
)  # fmt: skip


def _looks_like_a_value(value: str) -> bool:
    """A word after a verbal "Passwort ist …" that could be the password itself rather than a
    word of the sentence: it has a digit or a symbol, a capital inside, or is quoted."""
    bare = value.strip(".,;:!?)(")
    if not bare:
        return False
    return (
        value[0] in "\"'`„“«"
        or any(c.isdigit() for c in bare)
        or any(not (c.isalnum() or c in "-_") for c in bare)
        or any(c.isupper() for c in bare[1:])
    )


def _password_in_prose(text: str) -> bool:
    """The ``password`` rule for text *about* passwords (documentation, runbooks) instead of text
    that *says* one: an assignment (``Passwort: x``, ``password=x``) is a secret unless what
    follows is plainly no value ("siehe", "keins"); a sentence ("Passwort ist …", "PIN lautet
    …") only if the next word looks like a value. "Anmeldung ohne Passwort", "Das Passwort ist
    abgelaufen" and "Die PIN ist dem Admin bekannt" mention the word and secure nothing."""
    for m in _PASSWORD_VALUE.finditer(text):
        value = m.group("value")
        fence = (m.group("post") + value).lstrip().startswith(("```", "~~~"))
        if fence and _NEGATED.search(text[max(0, m.start() - 24) : m.start()]):
            continue  # "ohne Passwort … angelegt:" and then a code block: no value
        # an assignment: "=", ":" or "->", or a quote right behind the verb ("ist `x`"); a quote
        # in front of the verb only closes a name ("`reset_password` ist …")
        if m.group("verb") in ("=", ":", "->") or any(
            sign in m.group("post") for sign in ("=", ":", "->", '"', "'", "`", "„", "“")
        ):
            if value.strip(".,;:!?)(`'\"*_").lower() not in _NOT_A_VALUE:
                return True
        elif _looks_like_a_value(value):
            return True
    return False


# "mit Kennwort Sommer2026", "Passwort Tr0ub4dor": the secret word with its value right behind it
# and no verb between. Only a value that looks like one counts (digit, symbol, capital inside),
# so "Passwort Manager" and "Passwort zurücksetzen" stay notes.
_PASSWORD_ADJACENT = re.compile(rf"(?i)\b{_CREDENTIAL_WORD}\b[ \t]+(?P<value>[^\s]{{4,}})")


def _password_adjacent(text: str) -> bool:
    for m in _PASSWORD_ADJACENT.finditer(text):
        value = m.group("value")
        if value.strip(".,;:!?)(").lower() in _NOT_A_VALUE:
            continue
        bare = value.strip(".,;:!?)(")
        if _looks_like_a_value(value) and (
            any(c.isdigit() for c in bare) or any(c.isupper() for c in bare[1:])
        ):
            return True
    return False


# Values that stand where a command, a table or a short label puts a password, without the word
# "password" and a verb in front
_LABEL_WORD = r"(?:passwort|password|passwd|kennwort|passphrase|secret|\bpwd|\bpsk)"
_KEY_WORD = r"(?:(?:api|access|secret)[ _\-]?(?:key|token|schlüssel)|\btoken)"
_WHO = r"(?:login|zugang|zugangsdaten|credentials?|anmeldung|user(?:[ ]?name)?|benutzer(?:name)?)"
_NOT_WHO = r"(?!(?:page|form|story|stories|space|agent|file|group|interface|seite|gruppe)\b)"
_CELL = r"[ \t*`]{0,8}"
# the first cell of a row: a few words may stand before the label ("Admin password", "WLAN-…")
_ROW = rf"\|{_CELL}(?:[\w\-./]{{1,30}}[ \t]+){{0,3}}[\w\-./]{{0,30}}?"
_ROW_END = rf"(?:[ \t]+\([^()|\n]{{1,40}}\))?[ \t*`:]{{0,8}}\|{_CELL}"
_BLANK = r"[ \t]"
_QUOTED = r"\"[^\"\n]{3,200}\"|'[^'\n]{3,200}'"
_ARGUMENT = rf"(?P<value>{_QUOTED}|[^\s]{{3,}})"  # one argument of a command, quoted or not


def _gap(length: int, but: str = "|;&") -> str:
    """Other arguments of the same command, which a backslash carries on to the next line."""
    return rf"(?:[^\n{but}]|\\\r?\n){{0,{length}}}?"


# What a value is worth: ``COMMAND`` any that is no placeholder, ``PLAIN`` also not the name of a
# method ("WPA2-PSK: AES"), ``LOOK`` only one that looks like a password (a digit, a capital inside)
_COMMAND, _PLAIN, _LOOK = range(3)

# (pattern, what counts as a value, what stands before it stays)
_SHOWN: tuple[tuple[re.Pattern[str], int, bool], ...] = tuple(
    (re.compile("(?i)" + pattern), counts, keep)
    for pattern, counts, keep in (
        (  # mysql -u root -pVALUE; a published port, "-print" and the "-P" of the port are none
            rf"\b(?:mysql|mariadb)[\w\-]*[ \t]{_gap(200)}(?<=[ \t])(?-i:-p)"
            r"(?![\d.]*:\d|(?:r|rint0?|ath|rune|erm|ort)\b)" + _ARGUMENT,
            _COMMAND,
            True,
        ),
        (  # curl -u user:VALUE, also behind other short flags (-sku)
            rf"\bcurl\b{_gap(300, '|;')}[ \t](?:-[a-z]{{0,8}}u|--(?:proxy-)?user(?![\w\-]))[ \t=]*"
            r"(?P<quote>[\"'])?[^\s:\"']{1,64}:(?!//)"
            r"(?P<value>(?(quote)(?:(?!(?P=quote))[^\n]){1,200}|[^\s\"']+))",
            _COMMAND,
            True,
        ),
        (rf"\bredis-cli\b{_gap(200)}[ \t](?-i:-a)[ \t]+{_ARGUMENT}", _COMMAND, False),
        (  # smbclient -U user%VALUE
            rf"\b(?:smbclient|rpcclient)\b{_gap(200)}[ \t](?-i:-U)[ \t]*[\"']?[^\s%\"']{{1,64}}%"
            r"(?P<value>[^\s\"']{3,})",
            _COMMAND,
            True,
        ),
        (rf"\bsshpass\b{_gap(60)}[ \t](?-i:-p)[ \t]*{_ARGUMENT}", _COMMAND, False),
        (
            rf"\bnmcli\b{_gap(200)}[ \t](?:password|[\w\-.]{{0,30}}psk)[ \t]+{_ARGUMENT}",
            _COMMAND,
            False,
        ),
        (  # | password | VALUE |, one word: a sentence in the cell explains the field
            rf"{_ROW}{_LABEL_WORD}{_ROW_END}(?P<value>[^\s|`*][^\s|]{{2,80}}?)(?={_CELL}\|)",
            _LOOK,
            True,
        ),
        (  # | API key | VALUE |: longer, a count of tokens is none
            rf"{_ROW}{_KEY_WORD}{_ROW_END}"
            rf"(?P<value>(?=[^\s|]*[a-z])[^\s|`*][^\s|]{{7,200}}?)(?={_CELL}\|)",
            _LOOK,
            True,
        ),
        # | PIN | 4711 |: digits only, a table of an electronics project names its pins too
        (rf"{_ROW}\bpin{_ROW_END}(?P<value>\d{{4,12}})(?={_CELL}\|)", _LOOK, True),
        (  # psk = VALUE; after a colon a short plain word only where the line ends
            r"(?<![\w\-])(?:[\w\-]{0,20}[_\-])?(?:psk|pre-?shared[ _\-]?key)[\"']?"
            rf"(?:{_BLANK}*=|{_BLANK}*:(?={_BLANK}*(?:[\"']|[^\s]{{8}}|[^\s]*\d|[^\s]+{_BLANK}*(?:\n|$))))"
            rf"{_BLANK}*{_ARGUMENT}",
            _PLAIN,
            False,
        ),
        (  # WPA2 key: VALUE, a plain word only where the line ends
            r"\b(?:wpa\d?|wlan|wi-?fi)[ \-]?(?:key|schlüssel)"
            rf"{_BLANK}*[=:]{_BLANK}*(?P<value>{_QUOTED}|[^\s]{{8,}}(?={_BLANK}*(?:\n|$)))",
            _PLAIN,
            False,
        ),
        (  # WPA2 key VALUE
            r"\b(?:wpa\d?|wlan|wi-?fi)[ \-]?(?:key|schlüssel)"
            rf"(?:{_BLANK}*[=:]{_BLANK}*|{_BLANK}+(?:(?:is|ist|lautet){_BLANK}+)?)"
            r"(?P<value>[^\s]{4,})",
            _LOOK,
            False,
        ),
        (  # login admin / VALUE
            rf"\b{_WHO}(?:{_BLANK}{{0,8}}:)?{_BLANK}{{1,8}}{_NOT_WHO}[^\s/]{{1,64}}{_BLANK}{{1,8}}/{_BLANK}+"
            r"(?P<value>[^\s]{4,})",
            _LOOK,
            False,
        ),
        (  # the api key is VALUE; "api_key: VALUE" is a line of a configuration (_KEY_VALUE)
            r"\b(?:api|access|secret)(?:[ _\-]?(?:key|token|schlüssel)"
            rf"{_BLANK}+(?:is|ist|lautet){_BLANK}*:?"
            rf"|(?:[ ](?:key|token)|[ _\-]?schlüssel){_BLANK}*[=:])"
            rf"{_BLANK}*(?P<value>[^\s]{{4,}})",
            _LOOK,
            False,
        ),
    )
)
# The whole name of an element or a variable that holds a secret; the look ahead finds the word.
# "password_label" and "token_type" name something about it
_ABOUT = (
    r"(?![\w.\-]{0,80}(?:label|placeholder|hint|name|type|field|url|uri|file|path|text|title)"
    r"(?![\w.\-]))"
)
_LOGIN_NAME = (
    _ABOUT + r"(?=[\w.\-]{0,60}?(?:passw(?:or[dt]|d)|passphrase|kennwort|pwd))[\w.\-]{1,80}"
)
_KEY_NAME = (
    _ABOUT + r"(?=[\w.\-]{0,60}?(?:secret|token(?!s|i)|(?:api|access|private)[_\-]?key))"
    r"[\w.\-]{1,80}"
)
_NO_PLACE = r"(?![\\\"'`]{0,9}(?:https?:|/))"  # an address or a path is where something is, no key
# a string in code, whole, also where its quotes are escaped because the code stands in JSON
_LITERAL = (
    r"\"(?:\\[^\n]|[^\"\\\n]){3,200}\"|'(?:\\[^\n]|[^'\\\n]){3,200}'|`[^`\n]{3,200}`"
    r"|\\{1,8}\"[^\"\n]{3,200}\"|\\{1,8}'[^'\n]{3,200}'"
)
_CDATA, _CDATA_END = r"(?:<!\[CDATA\[\s{0,20})?", r"\s{0,20}(?:\]\]>\s{0,20})?</"


def _element(name: str, value: str) -> str:
    """``<name>VALUE</name>``, with or without attributes."""
    return (
        rf"<(?P<tag>(?:[\w\-]{{1,40}}:)?{name})(?:\s[^<>]{{0,200}})?>\s{{0,20}}{_CDATA}"
        rf"(?P<value>{value})(?={_CDATA_END}(?P=tag)\s{{0,20}}>)"
    )


def _typed(name: str, but: str = "") -> str:
    """``name: type = "VALUE"``, a declaration in code."""
    return (
        rf"(?<![\w.\-]){name}{_BLANK}{{0,8}}\??:{_BLANK}{{0,8}}[a-z_&*]"
        rf"[\w.\[\]|<>, \t\"'?&*]{{0,80}}?=(?!=){_BLANK}{{0,8}}"
        rf"(?:[rbuf]{{1,2}}(?=[\\\"']))?(?P<value>{but}(?:{_LITERAL}))"
    )


# where the value of an element and of a declaration stands, whatever its name
_IN_ELEMENT = re.compile(
    rf"[>\]]\s{{0,20}}{_CDATA}(?P<value>[^<>{{}}\s][^<>\n]{{0,399}}?)(?={_CDATA_END})"
)
_ASSIGNED = re.compile(rf"=[ \t]{{0,8}}(?:[rbufRBUF]{{1,2}}(?=[\\\"']))?(?P<value>{_LITERAL})")
# "redis://:…@host": an address with a password and no user
# (":{password}@" is what code fills in)
_ADDRESS = re.compile(_SCHEME + r":(?!\{\w*\}@)(?P<value>[^\s@/]{3,400})(?=@)")
_Q = r"\\{0,4}[\"']"  # a quote, also escaped
_SPACE = r"(?:\s|\\{1,4}[rnt]|\\(?=\r?\n)){0,80}"  # also a line break in JSON
_SKIP = _SPACE + "+"  # all of it, so that it is never read as a value
_NOTE = rf"{_SPACE}(?:<!--[^<>]{{0,200}}-->{_SPACE})?"
# where the value of an element stands whose name is an attribute or another element
_IN_TAG = re.compile(
    rf"[>\]]{_SKIP}{_CDATA}(?P<value>[^<>\s][^<>\n]{{0,399}}?)(?={_SPACE}{_CDATA_END})"
)
_NAMED = r"\b(?:name|key|property)\s{0,8}=\s{0,8}" + _Q
_AS_VALUE = rf"\bvalue\s{{0,8}}=\s{{0,8}}{_Q}(?P<value>[^\"'<>\n]{{3,400}}?)(?={_Q})"
# the value of a key: as long as in an element, and no address ("TokenLifetime": "3600")
_AS_KEY = rf"\bvalue\s{{0,8}}=\s{{0,8}}{_Q}(?P<value>{_NO_PLACE}[^\"'<>\n]{{8,400}}?)(?={_Q})"
_ATTRIBUTE = re.compile("(?i)" + _AS_VALUE)


def _pair(name: str, value: str = _AS_VALUE) -> str:
    """``<add key="name" value="VALUE"/>``, in this order or the other."""
    tag, other = r"<[\w:.\-]{1,60}\s", r"[^<>]{0,200}?"
    named = rf"{_NAMED}{name}{_Q}"
    return rf"{tag}(?=[^<>]{{0,400}}?{named}){other}{value}"


def _named_element(name: str, value: str) -> str:
    """``<string name="name">VALUE</string>``."""
    return (
        rf"<(?P<tag>[\w:.\-]{{1,60}})\s[^<>]{{0,200}}?{_NAMED}{name}{_Q}[^<>]{{0,200}}>{_SKIP}"
        rf"{_CDATA}(?P<value>{value})(?={_SPACE}{_CDATA_END}(?P=tag)\s{{0,20}}>)"
    )


def _child(tag: str, name: str, value: str) -> str:
    """``<setting name="name"><value>VALUE</value></setting>``."""
    return (
        rf"<{tag}\s[^<>]{{0,200}}?{_NAMED}{name}{_Q}[^<>]{{0,200}}>{_NOTE}<value(?:\s[^<>]{{0,200}})?>"
        rf"{_SKIP}{_CDATA}(?!\{{[\w .]{{1,80}}\}}\s{{0,20}}<)"  # {Binding Name}
        rf"(?P<value>{value})(?={_SPACE}{_CDATA_END}value\s{{0,20}}>)"
    )


def _next_element(name: str, value: str) -> str:
    """``<key>name</key><string>VALUE</string>``, a property list."""
    return (
        rf"<key>\s{{0,20}}{name}\s{{0,20}}</key>\s{{0,40}}<(?P<tag>string|data)>{_SKIP}"
        rf"(?P<value>{value})(?={_SPACE}</(?P=tag)>)"
    )


# Forms that hold the secret apart from its name: (pattern, what counts as a value, where it stands)
_APART: tuple[tuple[re.Pattern[str], int, re.Pattern[str]], ...] = tuple(
    (re.compile("(?i)" + pattern), counts, place)
    for pattern, counts, place in (
        (
            _element(_LOGIN_NAME, r"[^<>{}\s](?:[^<>{}\n]{2,199}?|[^<>\s]{2,199}?)"),
            _COMMAND,
            _IN_ELEMENT,
        ),
        (_element(_KEY_NAME, _NO_PLACE + r"[^<>{}\s][^<>\s]{7,399}?"), _LOOK, _IN_ELEMENT),
        (_typed(_LOGIN_NAME), _COMMAND, _ASSIGNED),
        (_typed(_KEY_NAME, _NO_PLACE), _LOOK, _ASSIGNED),
    )
)
# The same, read and removed after all of these
_PAIRS: tuple[tuple[re.Pattern[str], int, re.Pattern[str]], ...] = tuple(
    (re.compile("(?i)" + pattern), counts, place)
    for pattern, counts, place in (
        (_ADDRESS.pattern, _COMMAND, _ADDRESS),
        (_pair(_LOGIN_NAME), _COMMAND, _ATTRIBUTE),
        (_pair(_KEY_NAME, _AS_KEY), _LOOK, _ATTRIBUTE),
        # the same shape holds the texts of a GUI ("Passwort"): only what looks like a value
        (_named_element(_LOGIN_NAME, r"[^<>\s]{3,400}?"), _LOOK, _IN_TAG),
        (_named_element(_KEY_NAME, _NO_PLACE + r"[^<>\s]{8,400}?"), _LOOK, _IN_TAG),
        (_child("setting", _LOGIN_NAME, r"[^<>\n]{3,400}?"), _COMMAND, _IN_TAG),
        # other elements with a child of that name are often texts of a GUI
        (_child(r"[\w:.\-]{1,60}", _LOGIN_NAME, r"[^<>\s]{3,400}?"), _LOOK, _IN_TAG),
        (
            _child(r"[\w:.\-]{1,60}", _KEY_NAME, _NO_PLACE + r"[^<>\s]{8,400}?"),
            _LOOK,
            _IN_TAG,
        ),
        (_next_element(_LOGIN_NAME, r"[^<>\n]{3,400}?"), _COMMAND, _IN_TAG),
        (_next_element(_KEY_NAME, _NO_PLACE + r"[^<>\s]{8,400}?"), _LOOK, _IN_TAG),
    )
)
# A name whose value stands in a call, a container, a longer string, on the next line or behind
# another one: ``password: str = Field(default="…")``, ``password = getenv("A") or "…"``. A type
# may hold brackets with anything in them
_OPENS = r"\$?[\w.]{0,80}[(\[{]|(?:[rbuf]{1,2})?\\{0,4}[\"'`]"
_JOINS = (
    rf"{_SPACE}(?:\bor\b|\band\b|\|\||&&|\?[?:]?|\?[^\n?]{{1,80}}?:|\+|\bif\b[^\n]{{1,80}}?\belse\b)"
    rf"{_SPACE}"
    r"(?:[rbuf]{0,2}(?=[\"'`\\]))?"
)
_VARIABLE = r"\$?[\w.]{1,80}"
_LEAD = rf"(?:{_VARIABLE}{_JOINS}){{0,4}}"  # what is no string: "settings.a or"
_DECLARED = re.compile(
    rf"(?i)(?<![\w\-])(?!\.)(?:(?P<login>{_LOGIN_NAME})|{_KEY_NAME})(?:(?P<typed>{_BLANK}{{0,8}}\??:{_BLANK}{{0,8}}"
    r"[a-z_&*](?:[\w.\[\]|<>, \t\"'?&*]{0,80}?|[\w.]{0,40}\[[^\n]{0,200}?\][\w.\[\]|, \t]{0,40}?)"
    rf"=(?!=))|{_BLANK}{{0,8}}:?=(?!=)|\\{{0,4}}[\"']{_BLANK}{{0,8}}(?::|=>)(?![ \t]{{0,8}}[\[{{(])"
    # password: env.DB || "…"
    rf"|{_BLANK}{{0,8}}:(?![ \t]{{0,8}}(?:[\[{{(\r\n]|\\)))"
    r"[ \t]{0,8}(?:(?:\\?\r?\n|\\{3}(?:r\\)?n)[ \t]{0,80})?"
    rf"(?P<value>(?={_LEAD}(?:{_OPENS})))"
)
# the value goes on behind a string or a bracket: the next call or string, or one joined to it
_GOES_ON = re.compile(rf"(?i)(?:\.\w{{1,40}})?(?=[(\[])|{_JOINS}{_LEAD}(?={_OPENS})")
_OTHERWISE = re.compile(rf"(?i){_SPACE}:{_SPACE}{_LEAD}(?={_OPENS})")  # a ? b : c
_BESIDE = re.compile(r"(?i)(?:[ \t]|\\\r?\n|\\{3}(?:r\\)?n){1,80}(?=(?:[rbuf]{1,2})?\\{0,4}[\"'`])")
_LONG_STRING = r"\"\"\"[\s\S]{3,400}?\"\"\"|\'\'\'[\s\S]{3,400}?\'\'\'"
_SHORT = r"\\{0,8}\"[^\"\n]{0,2}\"|\\{0,8}'[^'\n]{0,2}'"  # no value, but its quotes count
_TOKEN = re.compile(
    rf"(?P<string>{_LONG_STRING}|{_LITERAL}|{_SHORT})|(?P<open>[(\[{{])|(?P<close>[)\]}}])"
)
# what stands before the string that is the value itself, not a word about it
_IS_VALUE = re.compile(
    r"(?i)(?:\bdefault[ \t]*=|\bsecret(?:str|bytes)\(|^(?:[(\s]|\\{1,4}[rnt]?)*)\s*[rbuf]{0,2}$"
)
_IN_A_DICT = re.compile(r"(?i):\s*[rbuf]{0,2}$")
# the second argument of a lookup, ``getenv("NAME", "…")``, or a part joined to another
_FALLBACK = re.compile(
    r"(?i)(?:(?:env|get|getattr|getproperty|lookup|fetch|pop|config)(?:\.\w{1,20})?\([^()]{1,80},"
    rf"|\bor\b|\|\||\?\?|\+){_SPACE}[rbuf]{{0,2}}$"
)
# an argument that says something about the field, and the name of a key ("apiKey", "X-Auth-Token")
_ABOUT_FIELD = re.compile(
    r"(?i)\b(?:(?:\w{1,20}_)?alias|title|description|pattern|regex|env|name|help|label|placeholder)"
    r"[ \t]*=\s*[rbuf]{0,2}$"
)
# the name is the secret itself; "password_error" says something about one
_IS_LOGIN = re.compile(r"(?i)(?:passw(?:or[dt]|d)|passphrase|kennwort|pwd)\d{0,4}$")
_NAME_OF_KEY = re.compile(r"(?i)(?=[a-z._\-]*?(?:key|token|secret))[a-z._\-]{3,40}")
_PLACE = re.compile("(?i)(?!" + _NO_PLACE + ")")
_QUOTE = re.compile("[\"'`]")
_REACH = 1000  # characters of a call that are read
# what is left of a value in quotes when another rule took its end or its start
_CUT = re.compile(
    r"(?<=[\"'`>])([^\"'`<>\n]{3,400}?)(?=\[REDACTED)"
    r"|(?<=\])([^\"'`<>\[]{3,400})(?=[\"'`<])"
)


def _is_declared(m: re.Match[str], t: re.Match[str], nested: bool) -> bool:
    """Is the string ``t`` the value of the declaration ``m``? ``nested``: in a call or a
    container, where other strings stand too (a name, a title, a pattern)."""
    text, typed = t.string, m.group("typed")
    if not _is_shown(t, _COMMAND, "string") or (
        nested and re.match(r"\s*:", text[t.end() : t.end() + 9])
    ):
        return False  # empty, a placeholder or the key of a container
    before = text[max(m.start("value"), t.start() - 100) : t.start()]
    if (
        not typed
        and not before
        and not re.search(r"\n|\\n", m.group())
        and t.group()[1:3] not in ('""', "''")
    ):
        return False  # NAME = "…": the rules for a name and its value read that
    itself = not nested or _IS_VALUE.search(before) or (typed and _IN_A_DICT.search(before))
    if not itself and not typed and not _FALLBACK.search(before):
        return False  # a plain name is no field: what its call is given is mostly no secret
    spaced = any(c.isspace() for c in t.group())
    if not itself and (_ABOUT_FIELD.search(before) or spaced):
        return False
    if m.group("login") and not typed and not _IS_LOGIN.search(m.group("login")):
        return not spaced and _is_shown(t, _LOOK, "string")
    if m.group("login"):
        return _is_shown(t, _COMMAND if itself else _LOOK, "string")
    bare = t.group().strip("\\\"'`")
    if _PLACE.match(t.group()) or (not typed and (spaced or len(bare) < 8)):
        return False
    named = _NAME_OF_KEY.fullmatch(bare)
    return not (named and not (itself and typed)) and _is_shown(t, _LOOK, "string")


def _goes_on(text: str, start: int, at: int) -> re.Match[str] | None:
    """What joins the part of a value that ends at ``at`` to a next one."""
    if more := _GOES_ON.match(text, at):
        return more
    if "?" in text[start:at]:
        return _OTHERWISE.match(text, at)
    # NAME="a" "b" in a shell are two words
    return None if text[start - 1] == "=" else _BESIDE.match(text, at)


def _declared(text: str) -> set[str]:
    """The strings in ``text`` that are the value of a declaration (:data:`_DECLARED`)."""
    found: set[str] = set()
    for m in _DECLARED.finditer(text):
        depth, start = 0, m.start("value")
        if text[start - 1] == "=" and re.match(
            r"[\"']\s{1,8}\\{0,4}[\"']", text[start : start + 16]
        ):
            continue  # the end of a string: grep 'NAME=' "$file"
        at, end = start, start + _REACH
        while t := _TOKEN.search(text, at, end):
            if not (depth or m.group("typed")) and _QUOTE.search(text, at, t.start()):
                break  # a string without its end: what follows is no part of the value
            at = t.end()
            if t.group("open"):
                depth += 1
            elif t.group("close"):
                depth -= 1
            elif t.group() not in found and _is_declared(m, t, depth > 0):
                found.add(t.group())
            if depth <= 0:
                more = _goes_on(text, start, at)
                if depth < 0 or not more:
                    break
                at = more.end()
    return found


# "Basic <base64 of user:password>" anywhere, and whatever follows "Basic" in the header
_BASIC = re.compile(r"(?ia)\bbasic[ \t]{1,8}(?P<value>[a-z0-9+/_\-]{4,400})={0,2}")
_HEADER_IS = r"[\\\"']{0,4}[ \t]{0,8}[:=][ \t]{0,8}[\\\"']{0,4}"
_BASIC_HEADER = re.compile(
    rf"(?i)\bauthorization{_HEADER_IS}basic[ \t]{{1,8}}(?P<value>[^\s,;\"'\\=]{{4,400}})"
)
_BASE64 = re.compile(r"[A-Za-z0-9+/_\-]{4,400}")
# right behind "Basic" or what took its place: the same word elsewhere in the text is none
_BASIC_VALUE = re.compile(r"(?i)(?:\bbasic|\])[ \t]{1,8}(?P<value>[^\s,;\"'\\=]{4,400})={0,2}")
# every value of a cookie header; the rule for "name: value" has taken the first one by then
_COOKIE_NAME = r"[^\s=;,\"'\\]{1,100}"
_COOKIE_VALUE = r"=(?:\\{0,4}\"[^\"\r\n;]*\"|\\{0,4}'[^'\r\n;]*'|[^\s;\"'\\]*)"
_COOKIES = re.compile(
    rf"(?i)(?P<head>\b(?:set-)?cookie{_HEADER_IS})"
    rf"(?P<first>\[REDACTED[:\w]{{0,30}}\]{{1,2}}(?P<rest>,[^;\"'\\\r\n]{{0,200}}\\{{0,4}}[\"'](?=[\s;]|$))?"
    rf"|(?:{_COOKIE_NAME};[ \t]{{0,8}}){{0,8}}{_COOKIE_NAME}{_COOKIE_VALUE})"
    rf"(?P<more>(?:;[ \t]{{0,8}}{_COOKIE_NAME}(?:{_COOKIE_VALUE})?"
    rf"|,[ \t]{{0,8}}{_COOKIE_NAME}{_COOKIE_VALUE})*)"
)


def _names_a_user(value: str) -> bool:
    """Is ``value`` the base64 of ``user:password``, and not the word after "basic"?"""
    bare = value.replace("-", "+").replace("_", "/")
    if len(bare) % 4 == 1:
        return False
    said = base64.b64decode(bare + "=" * (-len(bare) % 4)).decode("utf-8", "replace")
    return ":" in said and said.isprintable() and "\ufffd" not in said


# what a guide writes where the reader puts the password: $DB_PASS, ${PASS}, <password>, {{ pw }}
_PLACEHOLDER = re.compile(
    r"\$\{?[A-Z_][A-Z0-9_]*\}?|\$\{[\w.]+\}|\$(?:\w*_)?(?:pass(?:word|wd)?|pwd?|secret|key|token)"
    r"|\$\(.*|<[^<>]*>?|\{\{.*|%\w+%"
)
# a method, a type, a version, a date, an address or the name of a variable: no password
_METHOD = re.compile(
    r"(?i:wpa\d?(?:[/\-]\w+)*|aes[\-\d]*(?:-\w+)?|tkip|ccmp|sha-?\d+|md5|bcrypt\d?|argon2\w*|oauth\d?"
    r"|oidc|jwt|http/?\d?|base64|(?:var)?char\(\d+\)?|v?\d+(?:\.\d+)+|\d{4}-\d\d-\d\d|#\d+)"
    r"|[A-Z]+(?:_[A-Z]+)+"
)


def _is_shown(m: re.Match[str], counts: int, group: str = "value") -> bool:
    bare = m.group(group).strip(".,;:!?)(\"'`*_ \t")
    if len(bare) < 3 or bare.lower() in _NOT_A_VALUE or _PLACEHOLDER.fullmatch(bare):
        return False
    if counts != _COMMAND and _METHOD.fullmatch(bare):
        return False
    return counts != _LOOK or any(c.isdigit() for c in bare) or any(c.isupper() for c in bare[1:])


def _in_layout(value: str, kind: int) -> bool:
    """Is ``value``, found in one of the layouts of :mod:`topcoat_hub.secret_layouts`, a secret?"""
    bare = _MARKER.sub("", value).strip(".,;:!?)(\"'`*_ \t")
    if len(bare) < 3 or bare.lower() in _NOT_A_VALUE or _PLACEHOLDER.fullmatch(bare):
        return False
    if kind in (secret_layouts.COMMAND, secret_layouts.DIGITS):
        return re.fullmatch(r"(?i)\$env:\w+", bare) is None
    return secret_layouts.mixed(bare) and not _METHOD.fullmatch(bare)


def _in_layout_or_text(value: str, kind: int) -> bool:
    """The same for a removal, where a whole text in quotes behind "password" goes."""
    return _in_layout(value, kind) or (kind == secret_layouts.SENTENCE and " " in value.strip())


# A hash-like word: seven or more hex characters with both letters and digits (a commit).
_COMMIT = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
# The assistant's own acts and words are not what the user said or confirmed.
_ABOUT_ASSISTANT = re.compile(
    r"^\W*(?:(?:der|die|das)\s*)?(?:ki|assistent(?:in)?|assistant|ai)\b", re.I
)
# A state of the moment: something is running, failing or unstable right now.
_NOW = r"(?:aktuell\w*|gerade|derzeit|momentan|currently|right now|at the moment|already|bereits)"
_STATE = (
    r"(?:l(?:ä|ae)uft|laufen|instabil|beendet|fehlgeschlagen|abgebrochen|running|failed|unstable|"
    r"down|stopped|crashed|in arbeit|in progress|implementiert|implemented|umgesetzt)"
)
_MOMENT = re.compile(rf"\b{_NOW}\b.{{0,60}}\b{_STATE}\b", re.I)
_PROGRESS = re.compile(
    r"\btests?\b.{0,80}\b(?:bestanden|passed|failed|fehlgeschlagen|l(?:ä|ae)uft|laufen|running)\b"
    r"|\b\d+(?:[.,]\d+)?\s*(?:sekunden|seconds)\b",
    re.I,
)
_STATUS_REPORT = re.compile(r"^\W*(?:system|server|dienst)?status\b", re.I)
_BRANCH = re.compile(r"\b(?:branch|zweig)\b.{0,60}\b(?:commit|auf)\b", re.I)
# A project's own state: a numbered task or issue, its status, what was just created or waits for
# a click. The project holds that itself; as a note it is stale as soon as the task moves on (live
# 2026-11-21: "Aufgabe 1.2 hat den Status 'todo'" was read out in every chat for ten days).
_TASK_REF = re.compile(
    r"\b(?:aufgabe|aufgaben|unteraufgaben?|teilaufgaben?|task|tasks|subtasks?|issue|issues|knoten|"
    r"topic)"
    r"\s+['\"„“]?\d+(?:\.\d+)*\b",
    re.I,
)
_TASK_STATUS = re.compile(
    r"\bstatus\s+['\"„“]?(?:todo|done|doing|open|offen|erledigt|in_review|in review|blocked)\b",
    re.I,
)
_EVENT = re.compile(
    r"\b(?:wurde|wurden|ist|sind|was|were|has been|have been)\s+(?:\S+\s+){0,6}?"
    r"(?:angelegt|erstellt|vorbereitet|aktualisiert|created|updated|prepared)\b"
    r"|\bwarte[tn]?\s+auf\s+(?:\S+\s+){0,2}(?:bestätigung|freigabe|klick)"
    r"|\bwaits?\s+for\s+(?:\S+\s+){0,2}(?:confirmation|approval)",
    re.I,
)
# A snapshot: true at the moment it was said ("the newest commit", "in the last 24 hours").
_SNAPSHOT = re.compile(
    r"\b(?:neueste[nrs]?|letzte[nrs]?|latest|last)\s+commit\b"
    r"|\bin\s+den\s+letzten\s+\d+\s+(?:stunden|tagen|minuten)\b"
    r"|\bin\s+the\s+last\s+\d+\s+(?:hours|days|minutes)\b"
    r"|\b(?:zurzeit|zur\s+zeit)\b",
    re.I,
)
# A note about other notes: what the memory says of itself is not a fact about the person.
_ABOUT_NOTES = re.compile(
    r"\b(?:notiz|notizen|note|notes|angaben|eintrag|einträge)\b.{0,80}"
    r"\b(?:widerspr\w*|veraltet\w*|contradict\w*|outdated)",
    re.I,
)


def transient(text: str) -> str | None:
    """Name of the rule that says ``text`` is not a memory, or None: a state of the moment (what
    runs, fails or is at which commit right now, how far a task or a test run is), a report on
    system status, or something the assistant did or said. Such a line is true for hours; as a
    note it comes back in unrelated chats as if it were still so. Also what a project holds itself
    (a numbered task, its status, that something was just created or waits for a click), a
    snapshot ("the newest commit", "in the last 24 hours") and a note about other notes. Used for
    what is learned from a chat; never for what the person asks to be noted."""
    if _COMMIT.search(text):
        return "commit"
    if _TASK_REF.search(text) or _TASK_STATUS.search(text):
        return "project_state"
    if _EVENT.search(text):
        return "event"
    if _SNAPSHOT.search(text):
        return "snapshot"
    if _ABOUT_NOTES.search(text):
        return "about_notes"
    if _ABOUT_ASSISTANT.search(text):
        return "assistant"
    if _STATUS_REPORT.search(text):
        return "status_report"
    if _BRANCH.search(text):
        return "branch"
    if _PROGRESS.search(text):
        return "progress"
    if _MOMENT.search(text):
        return "moment"
    return None


def check(text: str, prose: bool = False) -> str | None:
    """Name of the rule that says ``text`` contains a secret, or None.

    ``prose=True`` is for text that talks *about* a system, such as the knowledge base: the
    ``password`` rule then fires only when a value stands behind the word (see
    :func:`_password_in_prose`), every other rule is as strict as ever. Notes, answers and
    anything that leaves the hub always use the strict form."""
    if rule := _check(text, prose):
        return rule
    return "password" if secret_layouts.values(text, _in_layout) else None


def _check(text: str, prose: bool = False) -> str | None:
    for name, pattern in _PATTERNS:
        if name == "password" and prose:
            if _password_in_prose(text):
                return name
            continue
        if pattern.search(text):
            return name
    if not prose and _password_adjacent(text):
        return "password"
    if any(
        _is_shown(m, counts)
        for p, counts, _ in (*_APART, *_PAIRS, *_SHOWN)
        for m in p.finditer(text)
    ):
        return "password"
    if _declared(text):
        return "password"
    if any(_names_a_user(m.group("value")) for m in _BASIC.finditer(text)):
        return "token"
    for m in _IBAN.finditer(text):
        if _iban_ok(m.group()):
            return "iban"
    for m in _CARD.finditer(text):
        if _luhn_ok(m.group()):
            return "card_number"
    for m in _LONG_TOKEN.finditer(text):
        token = m.group()
        if re.search(r"[A-Za-z]", token) and re.search(r"\d", token) and not _UUID.match(token):
            return "long_token"
    return None


# --- removal for text that leaves the hub (E3-02) ---------------------------------------------

REDACTED = "[REDACTED]"
_MARKER = re.compile(r"\[REDACTED[^\]]*\]")
# private keys in files: the first line of a format and its own last line; in step with the node
# (tools/mask.go). Without a last line a key goes on to the end of the text.
_KEY_FORMATS = (
    # PEM, also of OpenSSH
    (r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", r"-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    (
        r"-----BEGIN PGP (?:PRIVATE|SECRET) KEY BLOCK-----",
        r"-----END PGP (?:PRIVATE|SECRET) KEY BLOCK-----",
    ),
    (
        r"---- BEGIN SSH2 [A-Z0-9 ]*PRIVATE KEY ----",
        r"---- END SSH2 [A-Z0-9 ]*PRIVATE KEY ----",
    ),
    # the private part of a PuTTY file
    (r"Private-Lines: \d+", r"Private-(?:MAC|Hash): *[0-9A-Fa-f]*"),
)
# each match is one whole key, the group its first line
PRIVATE_KEYS = tuple(re.compile(rf"({first})[\s\S]*?(?:{last}|\Z)") for first, last in _KEY_FORMATS)
_PEM_BLOCK, *_OTHER_KEYS = PRIVATE_KEYS
_KEY_CUT = re.compile(
    rf"(?:{'|'.join(first for first, _ in _KEY_FORMATS[1:])})(\\{{0,8}}[\"'])?[ \n]"
)
_KEY_MARKER = "[REDACTED:private_key]"


def _first_line(m: re.Match[str]) -> str:
    """A private key cut to its first line and one blank or line break (:data:`_KEY_CUT`), so that
    a value around it ends where it did. From a key without a last line the first quote stays too:
    it can close a value that began before the key."""
    line, more, _ = m.group()[len(m.group(1)) :].partition("\n")
    quote = re.search(r"\\{0,8}[\"']", line) if m.end() == len(m.string) else None
    return f"{m.group(1)}{quote.group() if quote else ''}{more or ' '}"


def without_private_keys(text: str) -> str:
    """``text`` with a marker for each private key. The marker stands apart from what is glued to
    the key, so that no other rule reads the two as one."""
    for key in PRIVATE_KEYS:
        text = key.sub(" " + _KEY_MARKER, text)
    return text


_URL_CREDENTIALS = re.compile(rf"({_SCHEME})[^\s:/@]+:[^\s@/]+@")
# `NAME=value`, `name: value`, `"name": "value"` where the name says the value is a secret
_NAME_HINTS = (
    r"pass(?:word|wd|phrase)?|pwd|secret|token|api[_-]?key|private[_-]?key|credential|"
    r"auth(?:orization)?|access[_-]?key|session[_-]?id|cookie"
)
_KEY_VALUE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.\-])(?=[A-Za-z0-9_.\-]*?(?:" + _NAME_HINTS + r"))"
    r"(?P<key>[A-Za-z0-9_.\-]++)"  # the whole name, read once
    r"(?P<sep>[\"']?[ \t]*[=:][ \t]*)"
    r"(?P<value>\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;}\]]+)"
)
_CLI_FLAG = re.compile(r"(?i)(--?(?:pass(?:word|wd)?|pwd|token|secret|api-?key)[ \t]+)(?!-)(\S+)")


_PATH_SEGMENT_MAX = 24
_WORD = re.compile(r"[A-Za-z0-9]+")
_TURN = re.compile(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[A-Z])(?=[a-z0-9])|(?<=[0-9])(?=[A-Za-z])")


def _random(part: str) -> bool:
    """Does a part of a path change between small letters, capitals and digits as often as a key
    does (``9mN1pQ3sT``, a hash), not as a name does (``backup-2026``, ``Season01``)?"""
    return any(len(w) >= 8 and 3 * len(_TURN.findall(w)) >= len(w) for w in _WORD.findall(part))


def is_path(token: str) -> bool:
    """A long run of path characters that is an absolute path (``/mnt/disk4/admin/backup-x``) and
    no key: it starts with one ``/`` (``//host/…`` is the rest of a URL, where a key can stand), has
    several short parts and none of them looks random."""
    parts = [p for p in token.split("/") if p]
    return (
        token.startswith("/")
        and not token.startswith("//")
        and len(parts) > 1
        and not any(c in token for c in "+=")
        and all(len(p) <= _PATH_SEGMENT_MAX for p in parts)
        and not any(_random(p) for p in parts)
    )


def without_paths(text: str) -> str:
    """``text`` for :func:`check_scrubbed` after a :func:`scrub` that kept its paths."""
    return _LONG_TOKEN.sub(lambda m: " " if is_path(m.group()) else m.group(), text)


def without_names(text: str) -> str:
    """``text`` without long runs that are the path of a link or the name of a branch: several short
    words, none of which looks random."""

    def names(m: re.Match[str]) -> str:
        words = [w for w in re.split(r"[/_\-]", m.group()) if w]
        short = len(words) > 1 and all(len(w) <= _PATH_SEGMENT_MAX for w in words)
        plain = not any(c in m.group() for c in "+=") and not any(_random(w) for w in words)
        return " " if short and plain else m.group()

    return _LONG_TOKEN.sub(names, text)


def _without_shown(text: str) -> tuple[str, int]:
    """``text`` without the values of :data:`_SHOWN`, and how many there were."""
    count = 0
    for pattern, counts, keep in _SHOWN:

        def shown(m: re.Match[str], counts: int = counts, keep: bool = keep) -> str:
            nonlocal count
            if "[REDACTED" in m.group("value") or not _is_shown(m, counts):
                return m.group()
            count += 1
            before = m.group()[: m.start("value") - m.start()] if keep else ""
            return f"{before}[REDACTED:password]"

        text = pattern.sub(shown, text)
    return text, count


def _apart(text: str) -> list[tuple[re.Pattern[str], str, set[str]]]:
    """The secrets of ``text`` that stand apart from their name: where, the rule, the values. Read
    before anything is removed, since the other rules take the name or what follows it."""
    found = [
        (place, "password", {m.group("value") for m in p.finditer(text) if _is_shown(m, counts)})
        for p, counts, place in _APART
    ]
    basic = {m.group("value") for m in _BASIC.finditer(text) if _names_a_user(m.group("value"))} | {
        m.group("value")
        for m in _BASIC_HEADER.finditer(text)
        if not _PLACEHOLDER.fullmatch(m.group("value"))
    }
    return [f for f in (*found, (_BASIC_VALUE, "token", basic)) if f[2]]


def _without_apart(
    text: str, found: list[tuple[re.Pattern[str], str, set[str]]]
) -> tuple[str, list[str]]:
    """``text`` without the values of :func:`_apart` and of cookie headers, and the rules that
    fired. The last step: removing a value any earlier could take the name of the next one."""
    fired: list[str] = []

    def element(m: re.Match[str]) -> str:
        """The rest of a value of which another rule took a part."""
        if "[REDACTED" not in m.group("value") or _MARKER.fullmatch(m.group("value")):
            return m.group()
        fired.append("password")
        return f"{m.group()[: m.start('value') - m.start()]}[REDACTED:password]"

    for place, name, values in found:

        def value(
            m: re.Match[str],
            name: str = name,
            values: set[str] = values,
            place: re.Pattern[str] = place,
        ) -> str:
            before, rest = m.group()[: m.start("value") - m.start()], ""
            if m.group("value") not in values:
                # the base64 ends where a bracket or the end of a sentence follows
                head = _BASE64.match(m.group("value")) if place is _BASIC_VALUE else None
                if not head or head.group() not in values:
                    return m.group()
                rest = m.group()[m.start("value") - m.start() + head.end() :]
            fired.append(name)
            return f"{before}[REDACTED:{name}]{rest}"

        text = place.sub(value, text)
    if "[REDACTED" in text:
        for pattern, _, place in _APART:
            if place is _IN_ELEMENT:
                text = pattern.sub(element, text)

    def cookies(m: re.Match[str]) -> str:
        taken = m.group("first").startswith("[REDACTED") and not m.group("rest")
        if taken and not m.group("more"):
            return m.group()
        fired.append("secret_value")
        return f"{m.group('head')}{REDACTED}"

    return _COOKIES.sub(cookies, text), fired


def _pairs(text: str) -> list[tuple[re.Pattern[str], set[str]]]:
    """The secrets of ``text`` in the forms of :data:`_PAIRS` and in declarations: where, the
    values. Read before anything is removed, like :func:`_apart`."""
    found = [
        (place, {m.group("value") for m in p.finditer(text) if _is_shown(m, counts)})
        for p, counts, place in _PAIRS
    ]
    if code := _declared(text):  # with its quotes a value is found again as it is
        ways = "|".join(re.escape(v) for v in sorted(code, key=len, reverse=True))
        found.append((re.compile(f"(?P<value>{ways})"), code))
    return [f for f in found if f[1]]


def _without_pairs(
    text: str, found: list[tuple[re.Pattern[str], set[str]]]
) -> tuple[str, list[str]]:
    """``text`` without the values of :func:`_pairs`, and the rules that fired. After every other
    rule, so that none of those finds less."""
    fired: list[str] = []
    bare = [v.strip("\\\"'` \r\n") for _, values in found for v in values]

    def gone(m: re.Match[str]) -> str:
        fired.append("password")
        return f"{m.group()[: m.start('value') - m.start()]}[REDACTED:password]"

    def rest(m: re.Match[str]) -> str:
        """The rest of a value of which another rule took a part."""
        value = m.group("value")
        return gone(m) if "[REDACTED" in value and not _MARKER.fullmatch(value) else m.group()

    def cut(m: re.Match[str]) -> str:
        left = m.group().strip("\\ \r\n")
        known = any(v.startswith(left) or v.endswith(left) for v in bare)
        if len(left) < 3 or not known:
            return m.group()
        fired.append("password")
        return "[REDACTED:password]"

    def rests(text: str) -> str:
        if "[REDACTED" in text:
            for pattern, _, _ in _PAIRS:
                text = pattern.sub(rest, text)
        return text

    text = rests(text)
    for place, values in found:

        def value(m: re.Match[str], values: set[str] = values) -> str:
            return gone(m) if m.group("value") in values else m.group()

        # before the next form: a string of code can hold the quote where a value ends
        text = rests(place.sub(value, text))
    return (_CUT.sub(cut, text) if bare else text), fired


def _without_layouts(text: str, found: set[str]) -> tuple[str, list[str]]:
    left = secret_layouts.without(text, found, "[REDACTED:password]")
    return left, ["password"] if left != text else []


def _without_long_values(text: str, hit: Callable[[str], None], keep_paths: bool) -> str:
    """``text`` without account and card numbers and long tokens; ``hit`` gets each rule."""

    def only_if(ok: Callable[[str], bool], name: str) -> Callable[[re.Match[str]], str]:
        def repl(m: re.Match[str]) -> str:
            if not ok(m.group()):
                return m.group()
            hit(name)
            return f"[REDACTED:{name}]"

        return repl

    text = _IBAN.sub(only_if(_iban_ok, "iban"), text)
    text = _CARD.sub(only_if(_luhn_ok, "card_number"), text)
    text = _LONG_TOKEN.sub(
        only_if(
            lambda t: bool(
                re.search(r"[A-Za-z]", t)
                and re.search(r"\d", t)
                and not _UUID.match(t)
                and not (keep_paths and is_path(t))
            ),
            "long_token",
        ),
        text,
    )
    return text


def scrub(text: str, keep_paths: bool = False) -> tuple[str, list[str]]:
    """``text`` with everything that looks like a secret **removed** (not pseudonymised), and
    the names of the rules that fired (never the values). Used by the redaction layer and the
    knowledge rules, where text leaves its source; it over-blocks on purpose, like :func:`check`.
    ``keep_paths``: a long absolute path stays (:func:`is_path`), for text a person reads."""
    fired: list[str] = []
    apart, pairs = _apart(text), _pairs(text)
    layouts = secret_layouts.values(text, _in_layout_or_text)

    def hit(name: str) -> None:
        if name not in fired:
            fired.append(name)

    def sub(
        pattern: re.Pattern[str], name: str, repl: str | Callable[[re.Match[str]], str]
    ) -> None:
        nonlocal text
        text, n = pattern.subn(repl, text)
        if n:
            hit(name)

    sub(_PEM_BLOCK, "private_key", _KEY_MARKER)
    # here the first line stays until the other rules are through: one that reads it as part of a
    # value (`-u user:…`) finds it, and the marker comes after them
    for key in _OTHER_KEYS:
        sub(key, "private_key", _first_line)
    sub(_URL_CREDENTIALS, "url_credentials", rf"\1{REDACTED}@")
    for name, pattern in _PATTERNS:
        if name not in ("private_key", "url_credentials"):
            sub(pattern, name, f"[REDACTED:{name}]")

    def key_value(m: re.Match[str]) -> str:
        if m.group("value").startswith("[REDACTED"):
            return m.group()
        hit("secret_value")
        return f"{m.group('key')}{m.group('sep')}{REDACTED}"

    text, shown = _without_shown(text)
    if shown:
        hit("password")
    text = _KEY_VALUE.sub(key_value, text)
    sub(_CLI_FLAG, "secret_value", rf"\1{REDACTED}")

    text = _without_long_values(text, hit, keep_paths)
    text, more = _without_apart(text, apart)
    text = _KEY_CUT.sub(rf"{_KEY_MARKER}\1", text)
    text, last = _without_pairs(text, pairs)
    text, others = _without_layouts(text, layouts)
    for name in (*more, *last, *others):
        hit(name)
    return text, fired


def check_scrubbed(text: str) -> str | None:
    """Last line of defence: the rule that still finds a secret in text that went through
    :func:`scrub` (the removal markers themselves do not count)."""
    if rule := _check(_MARKER.sub("", text)):
        return rule
    # with the markers: without them, the next line would stand where the value was
    return "password" if secret_layouts.values(text, _in_layout) else None
