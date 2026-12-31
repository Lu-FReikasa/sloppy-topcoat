"""What a research corrects by itself, each correction with the sources that say so.

Only what others vouch for is changed, everything else stays a doubt (``checks.py``):

- an umlaut a page writes out ("glaenzend") when a recording or another page has the same word with
  its umlaut, and no more of them write it plainly;
- a word, when at least two independent sources sing the same other one at that place, and three
  times as many as sing it as printed or in a third way. A place is the two words before and the
  first letters after; one that the sheet itself sings in several ways is left.

Independent means another artist (recordings) or another site (pages): copies count once.
"""

import itertools
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from topcoat_hub.sheets.chordpro import Line, Sheet

MIN_SOURCES = 2  # for another word
CLEAR = 3  # … and this many for each one against it
AFTER = 4  # letters that must follow alike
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
    done += _other_words(sheet, heard)
    return done, _vouched(sheet, heard)


_Heard = list[tuple[Witness, list[tuple[str, bool]]]]


def _umlauts(sheet: Sheet, heard: _Heard) -> list[Correction]:
    # by the word written out: how each source spells it
    spelled: dict[str, dict[str, list[Witness]]] = {}
    for w, said in heard:
        theirs = [_plain(word) for word, _ in said]
        # two words in a row as one, too: "hell glänzend" for "hellglaenzend"
        for plain in {*theirs, *map("".join, itertools.pairwise(theirs))}:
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


def _places(keys: list[str]) -> list[tuple[str, str] | None]:
    """The place of each word: the two words before it and the letters that follow, without the
    spaces (one page writes "brightshining", another "bright shining"). ``None`` at the ends."""
    out: list[tuple[str, str] | None] = []
    for i in range(len(keys)):
        after = "".join(keys[i + 1 : i + 1 + AFTER])[:AFTER]
        out.append((keys[i - 2] + keys[i - 1], after) if i >= 2 and len(after) == AFTER else None)
    return out


@dataclass
class _Sung:
    """What one word at one place has for it: who sings it, and how they write it."""

    by: list[Witness] = field(default_factory=list)
    written: Counter[tuple[str, bool]] = field(default_factory=Counter)

    def count(self) -> int:
        return len({w.by for w in self.by})


def _sung_at(
    places: list[tuple[str, str] | None], heard: _Heard
) -> tuple[dict[tuple[str, str], dict[str, _Sung]], list[tuple[str, str]]]:
    """What the sources sing at the sheet's places, and each one's words without the spaces."""
    wanted = {p for p in places if p is not None}
    sung: dict[tuple[str, str], dict[str, _Sung]] = {}
    letters = []
    for w, said in heard:
        theirs = [_key(word) for word, _ in said]
        letters.append((w.by, "".join(theirs)))
        for there, key, written in zip(_places(theirs), theirs, said, strict=True):
            if there is not None and there in wanted:
                entry = sung.setdefault(there, {}).setdefault(key, _Sung())
                entry.by.append(w)
                entry.written[written] += 1
    return sung, letters


def _other_words(sheet: Sheet, heard: _Heard) -> list[Correction]:
    mine = _sheet_words(sheet)
    keys = [_key(w.text) for w in mine]
    places = _places(keys)
    printed: dict[tuple[str, str], set[str]] = {}
    for place, key in zip(places, keys, strict=True):
        if place is not None:
            printed.setdefault(place, set()).add(key)
    sung, letters = _sung_at(places, heard)
    done: dict[tuple[str, str], Correction] = {}
    changes: list[tuple[_Word, str]] = []
    for at, key, place in zip(mine, keys, places, strict=True):
        others = {k: v for k, v in sung.get(place, {}).items() if k != key} if place else {}
        if place is None or not others or len(printed[place]) != 1:
            continue
        other = max(others, key=lambda k: others[k].count())
        # against it: who sings it as printed (however they go on), and who sings a third word
        no = Counter(by for by, text in letters if place[0] + key in text)
        no.update(w.by for k, v in others.items() if k != other for w in v.by)
        # one odd transcription among many of the same artist is no vote against it
        yes = Counter(w.by for w in others[other].by)
        against = [by for by, n in no.items() if n * CLEAR > yes[by]]
        votes = others[other].count()
        if votes < MIN_SOURCES or votes < CLEAR * len(against):
            continue
        if f"{other}g" == key or f"{key}g" == other:
            continue  # "singin'" is the same word
        new = _cased(at, *others[other].written.most_common(1)[0][0])
        changes.append((at, new))
        sources = _named(_independent(others[other].by))
        done.setdefault((at.text, new), Correction("word", at.text, new, sources))
    for at, new in reversed(changes):
        _put(at.line, at.start, at.start + len(at.text), new)
    return list(done.values())


def _vouched(sheet: Sheet, heard: _Heard) -> list[str]:
    """The words of the corrected sheet that someone sings otherwise, but enough sources sing as
    the sheet does, wherever that is so."""
    mine = [w.text for w in _sheet_words(sheet)]
    keys = [_key(w) for w in mine]
    places = _places(keys)
    sung, letters = _sung_at(places, heard)
    fine: dict[str, bool] = {}
    for word, key, place in zip(mine, keys, places, strict=True):
        if place is None or not any(k != key for k in sung.get(place, {})):
            continue
        by = {by for by, text in letters if place[0] + key + place[1] in text}
        fine[_plain(word)] = fine.get(_plain(word), True) and len(by) >= MIN_SOURCES
    return [word for word, ok in fine.items() if ok]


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
