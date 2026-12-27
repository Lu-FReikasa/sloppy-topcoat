"""Which verses of a song are usually sung.

A page prints every verse a song has; an old song has eight and is sung with three or four. What
is usual is read from the recordings lrclib.net has of the title: a verse most of them sing stays.
The sheet is only shortened when at least three recordings speak clearly; otherwise the person is
asked (``checks.py``). The full text stays in the sheet's history.
"""

import itertools
import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from topcoat_hub.sheets.chordpro import Section, Sheet

MANY = 4  # more verses than this are questioned
MIN_RECORDINGS = 3
CLOSE = 0.75  # how alike a sung line must be to the verse's first line
# what is compared, of texts from the web: more is no song and would hold up the hub
MAX_VERSES = 100
MAX_LINES = 300
MAX_LINE = 200


def wants_all(wish: str) -> bool:
    """Whether the person asked for every verse ("bitte alle Strophen")."""
    return bool(
        re.search(r"\b(?:all|alle|every|sämtliche)\b.*\b(?:verses?|strophen)\b", wish, re.I)
    )


def unnamed(sec: Section) -> bool:
    return (
        sec.kind == "other"
        and re.fullmatch(r"(?:other\s*\d*)?", sec.label.strip(), re.I) is not None
    )


def sung_lines(sec: Section) -> int:
    return sum(1 for ln in sec.lines if ln.comment is None and _key(ln.lyrics))


def verse_parts(sheet: Sheet) -> list[int]:
    """The indices of the sheet's sung verses, in order. A page that names no verse has them as
    unnamed parts; one whose first line comes again is its chorus."""
    parts = [(i, s) for i, s in enumerate(sheet.sections) if s.repeat_of is None and first_line(s)]
    named = [i for i, s in parts if s.kind == "verse"]
    if named:
        return named
    plain = [(i, _key(first_line(s))) for i, s in parts if unnamed(s) and sung_lines(s) >= 3]
    firsts = [line for _, line in plain]
    return [i for i, line in plain if firsts.count(line) == 1]


def first_line(sec: Section) -> str:
    return next(
        (ln.lyrics.strip() for ln in sec.lines if ln.comment is None and _key(ln.lyrics)), ""
    )


def _key(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.lower().replace("'", "")))


def _sings(lines: list[str], verse: str) -> bool:
    # a recording breaks its lines as it likes: one line, or two joined
    spans = [*lines, *(f"{a} {b}" for a, b in itertools.pairwise(lines))]
    sm = SequenceMatcher(None, "", verse[:MAX_LINE], autojunk=False)
    for span in dict.fromkeys(s[:MAX_LINE] for s in spans):
        sm.set_seq1(span)
        # the first two are cheap upper bounds of the third
        if min(sm.real_quick_ratio(), sm.quick_ratio()) >= CLOSE and sm.ratio() >= CLOSE:
            return True
    return False


@dataclass
class Use:
    recordings: int
    sung: list[int]  # per verse of ``verse_parts``: how many recordings sing it

    def usual(self) -> list[int] | None:
        """The places (in ``verse_parts``) of the usual verses, or ``None``: not clear."""
        n = self.recordings
        if len(self.sung) <= MANY or n < MIN_RECORDINGS or any(2 * s == n for s in self.sung):
            return None
        kept = [i for i, s in enumerate(self.sung) if 2 * s > n]
        return kept if 2 <= len(kept) < len(self.sung) and kept[0] == 0 else None


def use(sheet: Sheet, references: list[dict[str, Any]]) -> Use:
    """A recording counts when it sings at least two of the verses, each artist once."""
    firsts = [_key(first_line(sheet.sections[i])) for i in verse_parts(sheet)]
    seen: set[str] = set()
    sung = [0] * len(firsts)
    if len(firsts) > MAX_VERSES:
        return Use(0, sung)
    for ref in references:
        artist = _key(str(ref.get("artist") or ""))
        lines = [k for k in map(_key, str(ref.get("lyrics") or "").split("\n")) if k]
        if artist in seen:
            continue
        which = [_sings(lines[:MAX_LINES], f) for f in firsts]
        if sum(which) < 2:
            continue
        seen.add(artist)
        sung = [a + b for a, b in zip(sung, which, strict=True)]
    return Use(len(seen), sung)


def _said(sec: Section) -> tuple[str, list[str]]:
    """What a part says, to find it written out again: its words, or its chords and comments when
    it has none."""
    words = [k for ln in sec.lines if ln.comment is None and (k := _key(ln.lyrics))]
    return sec.kind, words or [
        ln.comment if ln.comment is not None else " ".join(c.name() for c in ln.chords)
        for ln in sec.lines
    ]


def keep(sheet: Sheet, sections: Iterable[int], note: str) -> Sheet:
    """The sheet with, of its verses, only those at the section indices ``sections``. A repeat
    that follows a dropped verse goes with it, also one written out in full (a page often prints
    the chorus after every verse). ``note`` (``"4/8"`` or ``"all"``) is written into
    the sheet: the question is answered."""
    wanted = set(sections)
    drop = set(verse_parts(sheet)) - wanted
    out: list[Section] = []
    new_index: dict[int, int] = {}
    dropping = False
    for i, sec in enumerate(sheet.sections):
        if i in drop or (dropping and sec.repeat_of is not None):
            dropping = True
            continue
        if dropping and i not in wanted:
            said = _said(sec)
            twin = next(
                (n for n, s in enumerate(out) if s.repeat_of is None and _said(s) == said), None
            )
            if twin is not None:
                new_index[i] = twin  # a later repeat of this copy plays the one that stays
                continue
        dropping = False
        new_index[i] = len(out)
        out.append(sec)
    result = sheet.transpose(0)
    result.sections = []
    last: int | None = None  # the chorus a ``{chorus}`` written next repeats
    for sec in out:
        copy = Section(sec.kind, sec.label, list(sec.lines), sec.repeat_of)
        if copy.repeat_of is not None:
            copy.repeat_of = new_index.get(copy.repeat_of)
            chorus = result.sections[copy.repeat_of] if copy.repeat_of is not None else None
            if last is not None and chorus and _said(chorus) != _said(result.sections[last]):
                # written as ``{chorus}`` it would play the last one: another chorus
                copy.repeat_of, copy.lines = None, list(chorus.lines)
        if copy.kind == "chorus" and copy.repeat_of is None:
            last = len(result.sections)
        result.sections.append(copy)
    result.meta["x_verses"] = note
    return result
