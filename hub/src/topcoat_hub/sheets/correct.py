"""What a research corrects by itself, each correction with the sources that say so.

Only what others vouch for is changed, everything else stays a doubt (``checks.py``):

- an umlaut a page writes out ("glaenzend") when a recording or another page has the same word with
  its umlaut, and no more of them write it plainly;
- a word, when at least two independent sources sing another one at that place and none sings it as
  printed there. A place is the two words before and after; one that a song sings in several ways
  is left.

Independent means another artist (recordings) or another site (pages): copies count once.
"""

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from topcoat_hub.sheets.chordpro import Line, Sheet

MIN_SOURCES = 2  # for another word
MAX_SOURCES = 5  # named per correction
MAX_WORDS = 3000  # read of one text: more is no song

_WORD = re.compile(r"[^\W\d_]+(?:['\N{RIGHT SINGLE QUOTATION MARK}][^\W\d_]+)*")
_APOSTROPHES = str.maketrans("", "", "'\N{RIGHT SINGLE QUOTATION MARK}")
_WRITTEN_OUT = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}
_FOLD = str.maketrans(_WRITTEN_OUT)


@dataclass(frozen=True)
class Witness:
    """A text to check against. ``by``: who it is from (texts with the same one count once)."""

    by: str
    title: str
    url: str | None
    lyrics: str


@dataclass
class Correction:
    kind: str  # umlaut | word | artist
    old: str
    new: str
    # none: the person's own request says so (the artist they searched for)
    sources: list[dict[str, str | None]] = field(default_factory=list)

    def text(self) -> str:
        return f"{self.old} → {self.new}"

    def stored(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class _Word:
    line: Line
    start: int
    text: str
    first: bool  # of its line


def _plain(word: str) -> str:
    return word.lower().translate(_APOSTROPHES)


def _key(word: str) -> str:
    """A word to compare by: umlauts written out, no apostrophes."""
    return _plain(word).translate(_FOLD)


def _named(witnesses: list[Witness]) -> list[dict[str, str | None]]:
    return [{"title": w.title, "url": w.url} for w in witnesses[:MAX_SOURCES]]


def _independent(witnesses: list[Witness]) -> list[Witness]:
    return list({w.by: w for w in reversed(witnesses)}.values())[::-1]


def _sheet_words(sheet: Sheet) -> list[_Word]:
    return [
        _Word(ln, m.start(), m.group(), n == 0)
        for sec in sheet.sections
        if sec.repeat_of is None and sec.kind != "tab"
        for ln in sec.lines
        if ln.comment is None
        for n, m in enumerate(_WORD.finditer(ln.lyrics))
    ]


def _heard_words(lyrics: str) -> list[tuple[str, bool]]:
    out = [
        (m.group(), n == 0) for ln in lyrics.split("\n") for n, m in enumerate(_WORD.finditer(ln))
    ]
    return out[:MAX_WORDS]


def _put(line: Line, start: int, end: int, new: str) -> None:
    """``new`` in place of the lyrics from ``start`` to ``end``; every chord keeps its place."""
    pos, placed = 0, False
    for seg in line.segments:
        size = len(seg.text)
        a, b = max(start - pos, 0), min(end - pos, size)
        if a < b:
            seg.text = seg.text[:a] + ("" if placed else new) + seg.text[b:]
            placed = True
        pos += size


def words(sheet: Sheet, witnesses: list[Witness]) -> tuple[list[Correction], list[str]]:
    """Correct the lyrics of ``sheet`` in place. Returns what was changed, and the sheet's words
    that enough sources sing just as it does (a reference that differs there is the odd one)."""
    heard = [(w, _heard_words(w.lyrics)) for w in witnesses]
    done = _umlauts(sheet, heard)
    more, vouched = _other_words(sheet, heard)
    return done + more, vouched


_Heard = list[tuple[Witness, list[tuple[str, bool]]]]


def _umlauts(sheet: Sheet, heard: _Heard) -> list[Correction]:
    # by the word written out: how each source spells it
    spelled: dict[str, dict[str, list[Witness]]] = {}
    for w, said in heard:
        for plain in {_plain(word) for word, _ in said}:
            spelled.setdefault(plain.translate(_FOLD), {}).setdefault(plain, []).append(w)
    done: dict[str, Correction] = {}
    for word in reversed(_sheet_words(sheet)):  # from the end: the places before stay right
        old = _plain(word.text)
        ways = spelled.get(old.translate(_FOLD), {})
        votes = {way: _independent(ws) for way, ws in ways.items()}
        best = max((v for v in votes if re.search("[äöü]", v)), key=lambda v: len(votes[v]),
                   default=None)  # fmt: skip
        if best is None or old != old.translate(_FOLD):  # it has its umlauts
            continue
        if len(votes.get(old, [])) >= len(votes[best]) or len(old) != len(word.text):
            continue
        new, at, places = "", 0, []
        for c in best:
            size = len(_WRITTEN_OUT.get(c, c))
            if size == 2:
                places.append((at, c.upper() if word.text[at].isupper() and c != "ß" else c))
                new += places[-1][1]
            else:
                new += word.text[at]
            at += size
        for a, c in reversed(places):
            _put(word.line, word.start + a, word.start + a + 2, c)
        done.setdefault(word.text, Correction("umlaut", word.text, new, _named(votes[best])))
    return list(done.values())[::-1]


def _places(keys: list[str]) -> list[tuple[str, ...] | None]:
    """The place of each word: the two words before and after it (``None`` at the ends)."""
    return [
        (*keys[i - 2 : i], *keys[i + 1 : i + 3]) if 2 <= i < len(keys) - 2 else None
        for i in range(len(keys))
    ]


def _other_words(sheet: Sheet, heard: _Heard) -> tuple[list[Correction], list[str]]:
    mine = _sheet_words(sheet)
    keys = [_key(w.text) for w in mine]
    places = _places(keys)
    printed: dict[tuple[str, ...], set[str]] = {}
    for place, key in zip(places, keys, strict=True):
        if place is not None:
            printed.setdefault(place, set()).add(key)
    # per place: what is sung there, by whom, and the word as they write it
    sung: dict[tuple[str, ...], dict[str, list[tuple[Witness, str, bool]]]] = {}
    runs: set[tuple[str, ...]] = set()  # three words in a row, as anyone sings them
    for w, said in heard:
        theirs = [_key(word) for word, _ in said]
        runs.update(zip(theirs, theirs[1:], theirs[2:], strict=False))
        for place, key, (word, first) in zip(_places(theirs), theirs, said, strict=True):
            if place in printed and place is not None:
                sung.setdefault(place, {}).setdefault(key, []).append((w, word, first))
    done: dict[tuple[str, str], Correction] = {}
    vouched: dict[str, None] = {}
    changes: list[tuple[_Word, str]] = []
    for mine_word, key, place in zip(mine, keys, places, strict=True):
        said_here = sung.get(place, {}) if place is not None else {}
        if key in said_here:
            if len(said_here) > 1 and _count(said_here[key]) >= MIN_SOURCES:
                vouched[_plain(mine_word.text)] = None
            continue
        if len(said_here) != 1 or place is None or len(printed[place]) != 1:
            continue
        if (*place[:2], key) in runs or (key, *place[2:]) in runs:
            continue  # sung as printed, by one who goes on otherwise
        ((other, by),) = said_here.items()
        if _count(by) < MIN_SOURCES or f"{other}g" == key or f"{key}g" == other:
            continue  # "singin'" is the same word
        new = _cased(mine_word, *Counter((w, first) for _, w, first in by).most_common(1)[0][0])
        changes.append((mine_word, new))
        sources = _named(_independent([w for w, _, _ in by]))
        done.setdefault((mine_word.text, new), Correction("word", mine_word.text, new, sources))
    for at, new in reversed(changes):
        _put(at.line, at.start, at.start + len(at.text), new)
    return list(done.values()), list(vouched)


def _count(by: list[tuple[Witness, str, bool]]) -> int:
    return len({w.by for w, _, _ in by})


def _cased(word: _Word, new: str, first: bool) -> str:
    """``new`` as it is written, but for the capital a line starts with."""
    if word.first == first or re.match(r"I\b", new):
        return new
    return (new[0].upper() if word.text[0].isupper() else new[0].lower()) + new[1:]


def in_force(sheet: Sheet, stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The corrections the sheet still holds: a person may have changed or restored it since."""
    there = {w.text for w in _sheet_words(sheet)}
    return [
        c for c in stored
        if (c.get("new") == sheet.artist if c.get("kind") == "artist" else c.get("new") in there)
    ]  # fmt: skip
