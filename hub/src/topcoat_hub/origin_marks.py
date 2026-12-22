"""Where the statements of a checked answer come from: listed under it, not written into it.

The model tags what it says after a check (``CHECK_RULES`` in chat.py): ``[live]`` with the result
that shows it (``[live E1]``, ``(E1)``), ``[doc]``, ``[web]``, ``[assumption]``. The hub needs these
marks (answer_guard, citation_check), the person does not want to read or hear them (Lu,
2026-12-22). So they leave the answer while it streams (:class:`CheckedFilter`), and what they said
is stored with it as ``report.origins``: what was looked at just now, what the knowledge base and
the web gave, and the sentences that are only assumed.

Code stays as it is: a page of the knowledge base shown in a code block keeps its own marks.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from topcoat_hub.citation_check import cited

KINDS = ("live", "doc", "web", "assumption")
MAX_ITEMS = 8  # of one origin; the rest is counted
MAX_ITEM_CHARS = 200

_REF = r"E\d{1,2}"
_JOIN = r"(?:[ \t,;/&+\u2013-]|und\b|and\b)"
_REFS = rf"{_REF}(?:{_JOIN}+E?\d{{1,2}})*"
_TAG = r"(?:live|doc|web|assumption)"
_WORD = r"(?:basis|quellen?|sources?|evidenz|evidence|belege?)"
# the chord E7/9 is no pair of references
_NO_CHORD = r"(?!E\d{1,2}/\d)"
# [live] · [live E1, E2] · [live (E1)] · [live, doc] · [doc: plex.md] · [assumption, not verified]
# · [web https://…]
_TAGGED = (
    rf"\[(?P<tag>{_TAG})\b(?:(?:{_JOIN}|[:()]|{_REF}|(?:{_TAG}|{_WORD})\b)*"
    r"|(?::|[ \t]*[,;\u2013\u2014]|[ \t]-[ \t])[ \t]*(?P<named>[^\]\n]{1,150})|[ \t]+(?P<url>https?://[^\]\s]{1,150}))\]"
)
_SEVERAL = (
    rf"\[{_WORD}:?[ \t]+{_REFS}\]|\[{_NO_CHORD}{_REF}{_JOIN}+E?\d{{1,2}}(?:{_JOIN}+E?\d{{1,2}})*\]"
)
_LEADS = rf"(?:siehe|see|vgl\.?|live|doc|web|{_WORD})"
_PAREN = rf"\((?:{_LEADS}[:,]?[ \t]+)?{_NO_CHORD}{_REFS}\)"
_ONE = rf"\[{_REF}\]"


def _mark(at_the_end: bool) -> str:
    """The pattern of one mark with the blank and the emphasis around it. ``at_the_end``: what
    comes after the mark is not known yet, so nothing is asked about it."""
    # "[doc](https://…)" is a link, "[E7]Dust in the" a chord
    link = "" if at_the_end else r"(?!\((?![ \t]*E\d))"
    chord = "" if at_the_end else r"(?![(\w\[])"
    body = rf"{_TAGGED}{link}|{_SEVERAL}{link}|(?P<paren>{_PAREN})|(?P<one>{_ONE}){chord}"
    if at_the_end:
        return rf"\(?(?:\*\*?|_)?(?:{body})(?:\*\*?|_)?\)?"
    return rf"[ \t]?(?P<em>\*\*|[*_])?(?:{body})(?(em)(?P=em))"


_MARK = re.compile(_mark(False), re.I)
# the end of a streamed text that may still be, or become, a mark
_GROWING = re.compile(
    rf"(?:[ \t]*(?:{_mark(True)})(?:[ \t]*(?:[,;/&+]|u(?:nd?)?|a(?:nd?)?))?)*[ \t]*(?:\*\*?|_)?"
    rf"(?:\(?(?:\*\*?|_)?\[(?:[a-z]{{0,10}}|(?:{_TAG}|{_WORD})\b[^\]\n]{{0,160}}|E\d{{0,2}}[^\]\n]{{0,80}})"
    rf"|\((?:[a-z.]{{0,8}}|{_LEADS}[:, \t][^()\[\]\n]{{0,80}}"
    r"|E\d{0,2}[^()\[\]\n]{0,80}))?(?:\*\*?|_)?\Z",
    re.I,
)
_HELD = 600  # characters of a streamed text looked at for that: a model that repeats its marks
_CHORDS = frozenset({"E5", "E6", "E7", "E9", "E11", "E13"})
_TICKS = re.compile(r"`+|\n")
# the end of a sentence; "z. B." is none
_STOP = re.compile(r"(?<![ (]\w)[.!?](?=[ \t])|\n")
# what stands between two marks and goes with them: "(E1), (E2)", "[live] und [doc]"
_BETWEEN = re.compile(r"[ \t]*(?:[,;/&+]|und|and)?[ \t]*", re.I)
_LEAD = re.compile(r"^\s*(?:(?:[-*+>]|#+|\d+[.)])\s+)*")
_FENCED = -1


@dataclass(frozen=True)
class Source:
    """A result of the check as the list names it."""

    kind: str  # live | doc | web
    name: str


def _scan(text: str, code: int) -> tuple[list[tuple[str, bool]], int]:
    """The text in pieces, each with whether it is code. ``code``: what is open where it starts
    (0 nothing, ``_FENCED`` a block, else the backticks of an inline code)."""
    out: list[tuple[str, bool]] = []
    pos = 0
    for m in _TICKS.finditer(text):
        n = len(m[0])
        if m[0] == "\n":
            if code > 0:  # inline code ends with its line
                out.append((text[pos : m.start()], True))
                pos, code = m.start(), 0
        elif code == 0:
            out.append((text[pos : m.start()], False))
            pos, code = m.start(), _FENCED if n >= 3 else n
        elif code == n or (code == _FENCED and n >= 3):
            out.append((text[pos : m.end()], True))
            pos, code = m.end(), 0
    out.append((text[pos:], code != 0))
    return out, code


def _goes(m: re.Match[str], known: frozenset[str]) -> bool:
    """Is this a mark, not a chord of a sheet or a cell of a table?"""
    if m["paren"]:
        refs = cited(m["paren"])
        return len(refs) > 1 or not known.isdisjoint(refs)
    if m["one"]:
        ref = m["one"].strip("[]").upper()
        return ref in known and ref not in _CHORDS
    return True


def _clean(plain: str, known: frozenset[str], before: str = "") -> str:
    """``before``: the character in front of ``plain`` in the answer."""
    # only this matters of it: may "**" at the start of ``plain`` open an emphasis?
    text = ("" if not before or before.isspace() or before == "(" else "x") + plain
    cut = len(text) - len(plain)
    runs: list[tuple[int, int, str]] = []  # from, to, and what stands there instead
    for m in _MARK.finditer(text):
        if not _goes(m, known):
            continue
        if m["named"] and m["tag"].lower() == "assumption":  # its words are the statement itself
            blank = " " if m[0][0] in " \t" else ""
            runs.append((m.start(), m.end(), f"{blank}({m['named'].strip()})"))
        elif runs and not runs[-1][2] and _BETWEEN.fullmatch(text, runs[-1][1], m.start()):
            runs[-1] = (runs[-1][0], m.end(), "")
        else:
            runs.append((m.start(), m.end(), ""))
    out: list[str] = []
    pos = cut
    for start, end, instead in runs:
        if not instead:
            start, end = _around(text, start, end)
        out += [text[pos:start], instead]
        pos = end
    return "".join(out) + text[pos:]


def _around(text: str, start: int, end: int) -> tuple[int, int]:
    """What goes with the marks at ``start:end``: the brackets that hold nothing else, and the
    blank behind them where "**" or "(" opens in front of them ("**[live] Plex** runs")."""
    if text[start - 1 : start] == "(" and text[end : end + 1] == ")":
        start, end = start - 1, end + 1
        return (start - 1 if text[start - 1 : start] in (" ", "\t") else start), end
    first = start
    while first > 0 and start - first < 2 and text[first - 1] in "*_":
        first -= 1
    opens = first < start and (first == 0 or text[first - 1].isspace() or text[first - 1] == "(")
    if opens or text[start - 1 : start] == "(":
        while text[end : end + 1] in (" ", "\t"):
            end += 1
    return start, end


def strip(text: str, known: Iterable[str] = ()) -> str:
    """The text without its marks. ``known``: the references of the check (``E1`` …); only one of
    them counts as a mark when it stands alone, as "(E1)"."""
    refs = frozenset(known)
    return _strip(_scan(text, 0)[0], refs, "")


def _strip(pieces: list[tuple[str, bool]], known: frozenset[str], before: str) -> str:
    out: list[str] = []
    for piece, code in pieces:
        out.append(piece if code else _clean(piece, known, before))
        before = piece[-1:] or before
    return "".join(out)


class CheckedFilter:
    """:func:`strip` for a streamed answer: text that may still turn into a mark is held back.
    ``written`` keeps the answer as the model wrote it, for the hub's own checks of it."""

    def __init__(self, known: Iterable[str] = ()) -> None:
        self._known = frozenset(known)
        self._held = ""
        self._code = 0
        self._before = ""  # the last character that was let through
        self.written = ""

    def feed(self, chunk: str) -> str:
        self.written += chunk
        text = self._held + chunk
        ready = text.rstrip("`")  # a run of backticks may still grow
        if ready == text:
            pieces, _ = _scan(text, self._code)
            tail, in_code = pieces[-1]
            if not in_code and (m := _GROWING.search(tail, max(len(tail) - _HELD, 0))):
                ready = text[: len(text) - len(m[0])]
        self._held = text[len(ready) :]
        return self._pass(ready)

    def flush(self) -> str:
        text, self._held = self._held, ""
        return self._pass(text)

    def _pass(self, text: str) -> str:
        pieces, self._code = _scan(text, self._code)
        out = _strip(pieces, self._known, self._before)
        self._before = text[-1:] or self._before
        return out


# --- what the marks said --------------------------------------------------------------------------


def _kind(capability: str, tag: str) -> str:
    """The hub's own word for where a result comes from, not the model's: a page of the knowledge
    base is no look at a machine, whatever tag stands beside it."""
    if capability.startswith(("knowledge.", "kb.", "wiki.")) or capability == "topcoat.guide":
        return "doc"
    if capability.startswith("web."):
        return "web"
    return tag if tag in ("doc", "web") else "live"


def source(
    capability: str, node: str = "", call_input: Any = None, tag: str = "live", url: str = ""
) -> Source:
    """The list's entry for one result: the page or the search words for what was read, the tool
    and the machine for what was looked at."""
    asked = call_input if isinstance(call_input, dict) else {}
    kind = _kind(capability, tag)
    if kind != "live":
        for key in ("path", "name", "url", "title"):
            if isinstance(asked.get(key), str) and asked[key].strip():
                url = url or asked[key].strip()
        if url:
            return Source(kind, _cut(url))
        if isinstance(asked.get("query"), str) and asked["query"].strip():
            return Source(kind, _cut(f"“{asked['query'].strip()}”"))
    beside = node and capability.split(".")[0] != node
    return Source(kind, _cut(f"{capability} @ {node}" if beside else capability))


def of_evidence(evidence: Sequence[Any]) -> dict[str, Source]:
    """The results of a check (``AgentEvidence``) by their reference."""
    out: dict[str, Source] = {}
    for e in evidence:
        s = e.source or {}
        out[e.ref] = source(
            str(s.get("capability") or ""),
            str(s.get("node") or ""),
            s.get("input"),
            e.tag,
            str(s.get("url") or ""),
        )
    return out


def of_activity(items: Sequence[Mapping[str, Any]] | None) -> dict[str, Source]:
    """The same from the stored steps of an answer (activity.py), for one without ``origins``."""
    out: dict[str, Source] = {}
    for item in items or []:
        data = item.get("data") or {}
        if item.get("kind") == "tool" and item.get("status") == "ok" and data.get("ref"):
            capability, _, node = str(item.get("title") or "").partition(" @ ")
            out[str(data["ref"])] = source(capability, node, data.get("input"))
    return out


def _cut(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= MAX_ITEM_CHARS else line[: MAX_ITEM_CHARS - 1].rstrip() + "…"


def _marks(written: str, known: frozenset[str]) -> list[re.Match[str]]:
    """The marks outside of code; their positions are those in ``written``."""
    masked = "".join("\0" * len(p) if code else p for p, code in _scan(written, 0)[0])
    return [m for m in _MARK.finditer(masked) if _goes(m, known)]


def _sentence_at(text: str, start: int, end: int) -> str:
    """The sentence a mark belongs to: the one it stands in, else the one it follows ("It is old.
    [assumption]"), unless its line opens with a mark: there each stands before its sentence."""
    stops = [m.end() for m in _STOP.finditer(text, 0, end) if m.end() <= start]
    line = text[text.rfind("\n", 0, start) + 1 : start]
    if line.rstrip(" \t")[-1:] in (".", "!", "?") and not _MARK.match(_LEAD.sub("", line)):
        begin = max((s for s in stops if text[s:start].strip()), default=0)
        return text[begin:start]
    after = _STOP.search(text, end)
    return text[stops[-1] if stops else 0 : after.end() if after else len(text)]


def assumed(written: str, known: Iterable[str] = ()) -> list[str]:
    """The sentences the model marked as not verified, without marks and list signs."""
    refs = frozenset(known)
    out: list[str] = []
    for m in _marks(written, refs):
        if (m["tag"] or "").lower() == "assumption":
            sentence = _LEAD.sub("", strip(_sentence_at(written, m.start(), m.end()), refs)).strip()
            if re.search(r"\w", sentence) and sentence not in out:
                out.append(sentence)
    return out


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[*_`]", "", text).split())


def origins(written: str, shown: str, sources: Mapping[str, Source]) -> list[dict[str, Any]]:
    """What stands under the answer: ``[{"from": "live", "items": [...], "more": 0}, …]`` in the
    order of :data:`KINDS`, empty when the answer carries no mark. A mark that names its results
    lists those; one that names none stands for all results of its kind. ``shown``: the answer as
    it is stored, an assumption the hub cut from it is not listed."""
    known = frozenset(sources)
    names: dict[str, list[str]] = {k: [] for k in KINDS}
    unnamed: set[str] = set()
    for m in _marks(written, known):
        refs = [r for r in cited(m[0].upper()) if r in sources]
        for r in refs:
            names[sources[r].kind].append(sources[r].name)
        tag = (m["tag"] or "").lower()
        free = m["url"] or m["named"]
        if tag in ("doc", "web") and free:
            names[tag].append(_cut(free))
        elif tag and not refs:
            unnamed.add(tag)
    for kind in unnamed - {"assumption"}:
        if not names[kind]:
            names[kind] = [s.name for s in sources.values() if s.kind == kind]
    text = _plain(shown)
    names["assumption"] = [_cut(_plain(s)) for s in assumed(written, known) if _plain(s) in text]
    out: list[dict[str, Any]] = []
    for kind in KINDS:
        items = list(dict.fromkeys(names[kind]))
        if items or (kind in unnamed and kind != "assumption"):
            out.append(
                {"from": kind, "items": items[:MAX_ITEMS], "more": max(len(items) - MAX_ITEMS, 0)}
            )
    return out


def assumed_line(report: Mapping[str, Any] | None) -> str:
    """The assumptions listed under a stored answer, for a model that judges the answer."""
    for o in (report or {}).get("origins") or []:
        if o["from"] == "assumption":
            return "\n\nListed under the answer as assumed, not checked: " + " · ".join(o["items"])
    return ""
