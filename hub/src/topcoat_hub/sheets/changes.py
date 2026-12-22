"""What changed between two texts of a sheet, as a person reads it: part by part, line by line, down
to the chord. The approval card, the sheet's window and the history show the same answer.

It is data, no sentences: the web build words it in the person's language. Everything that differs
is in ``notes``; what the reader of a sheet cannot tell apart (``complete`` false) is said to be
left out, never passed over in silence."""

import difflib
import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from typing import Any

from topcoat_hub.sheets import chordpro
from topcoat_hub.sheets.chordpro import Line, Section, Sheet
from topcoat_hub.sheets.render import render

Pair = tuple[int | None, int | None]  # an index before, an index after; None: not there

ALIKE = 0.34  # two lines or parts less alike than this are one removed and one new
MAX_CELLS = 2_500  # a longer run of changed lines is paired in order, not by likeness
JUNK_FROM = 1_000  # difflib's shortcut for long lists, where its exact way takes too long
CHORD_WEIGHT = 0.3
LABEL_WEIGHT = 0.4
SHIFTS = (1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6)
FIELDS = ("title", "artist", "key", "capo")


@dataclass(frozen=True)
class View:
    """How the person's sheet is shown: the chords are named as they stand there."""

    instrument: str = "guitar"
    capo_view: bool = True
    transpose: int = 0


def compare(old: str, new: str, view: View = View()) -> dict[str, Any]:
    """The change from ``old`` to ``new`` (stored ChordPro texts). ``parts`` pairs the parts and
    lines of ``before`` and ``after`` by index, in the order of the sheet."""
    a, b = chordpro.parse(old), chordpro.parse(new)
    # with another capo the same sound has other shapes: then the chords are named as they sound
    sounding = a.capo != b.capo
    before, after = (_shown(s, view, sounding) for s in (a, b))
    shift = _shift(a, b)
    # a song moved as a whole: the lines are compared, and named, as they are after the move
    base = a.transpose(shift) if shift else a
    moved = _shown(base, view, sounding) if shift else before
    pairs = _pair(base.sections, b.sections, _part_key, _part_likeness)
    notes = _head_notes(a, b, before, after, shift)
    parts = []
    for i, j in pairs:
        part, found = _part(base, b, moved, after, i, j, pairs)
        parts.append(part)
        notes += found
    exact = old == chordpro.write(a) and new == chordpro.write(b)
    return {
        "before": before,
        "after": after,
        "sounding": sounding,
        "shift": shift,
        "parts": parts,
        "notes": notes,
        "same_fields": [f for f in FIELDS if _field(a, f) == _field(b, f) and _named(a, f)],
        "same_parts": _same_parts(base, parts),
        "complete": exact and _same_order(a, b) and (bool(notes) or old == new),
    }


def _same_parts(old: Sheet, parts: list[dict[str, Any]]) -> int:
    """How many parts the change leaves alone. The repeat of a changed part is none."""
    same = {p["old"] for p in parts if p["state"] == "same"}
    repeats = (old.sections[i].repeat_of for i in same)
    return sum(1 for of in repeats if of is None or of in same)


def _same_order(a: Sheet, b: Sheet) -> bool:
    """Whether the further facts of the head (``meta``) that both have stand in the same order: no
    note names another order."""
    return [k for k in a.meta if k in b.meta] == [k for k in b.meta if k in a.meta]


def _shown(sheet: Sheet, view: View, sounding: bool) -> dict[str, Any]:
    out = render(sheet, view.instrument, view.capo_view and not sounding, view.transpose)
    return {k: out[k] for k in ("title", "artist", "key", "capo", "sections")}


def _field(sheet: Sheet, name: str) -> Any:
    return getattr(sheet, name)


def _named(sheet: Sheet, name: str) -> bool:
    return name == "capo" or bool(_field(sheet, name))


# --- pairing --------------------------------------------------------------------------------------


def _line_key(line: Line) -> tuple[Hashable, ...]:
    if line.comment is not None:
        return ("comment", line.comment)
    return tuple((s.chord, s.raw, s.text) for s in line.segments)


def _part_key(part: Section) -> tuple[Hashable, ...]:
    repeats = part.repeat_of is not None
    return (part.kind, part.label, repeats, tuple(_line_key(ln) for ln in part.lines))


def _names(line: Line) -> list[str]:
    """The chords of a line, and what stands in brackets without being one, as they sound."""
    marks = [s.chord.name() if s.chord else s.raw for s in line.segments]
    return [m for m in marks if m is not None]


def _alike(a: Counter[Any], b: Counter[Any]) -> float:
    total = a.total() + b.total()
    return 2 * (a & b).total() / total if total else 0.0


def _line_likeness(a: Line, b: Line) -> float:
    if (a.comment is None) != (b.comment is None):
        return 0.0
    words = [Counter((ln.comment or ln.lyrics).split()) for ln in (a, b)]
    chords = [Counter(_names(ln)) for ln in (a, b)]
    if not words[0] and not words[1]:
        return _alike(*chords)
    if not words[0] or not words[1]:
        return _alike(*chords) / 2  # words were added to a line of chords, or taken from it
    if not chords[0] and not chords[1]:
        return _alike(*words)
    return (1 - CHORD_WEIGHT) * _alike(*words) + CHORD_WEIGHT * _alike(*chords)


def _part_likeness(a: Section, b: Section) -> float:
    if (a.repeat_of is None) != (b.repeat_of is None):
        return 0.0
    same_name = LABEL_WEIGHT if (a.kind, a.label) == (b.kind, b.label) else 0.0
    if a.repeat_of is not None:
        return same_name
    lines = [Counter(_line_key(ln) for ln in s.lines) for s in (a, b)]
    words = [Counter(w for ln in s.lines for w in ln.lyrics.split()) for s in (a, b)]
    return same_name + (1 - LABEL_WEIGHT) * max(_alike(*lines), _alike(*words))


def _pair[T](
    a: Sequence[T], b: Sequence[T], key: Callable[[T], Hashable], likeness: Callable[[T, T], float]
) -> list[Pair]:
    """``a`` and ``b`` side by side, in order: equal ones first, then the changed ones between
    them by likeness."""
    keys = [key(x) for x in a], [key(x) for x in b]
    junk = max(len(a), len(b)) > JUNK_FROM
    out: list[Pair] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, *keys, autojunk=junk).get_opcodes():
        if tag == "equal":
            out += zip(range(i1, i2), range(j1, j2), strict=True)
        else:
            out += _pair_changed(a, b, range(i1, i2), range(j1, j2), likeness)
    return out


def _pair_changed[T](
    a: Sequence[T], b: Sequence[T], old: range, new: range, likeness: Callable[[T, T], float]
) -> list[Pair]:
    n, m = len(old), len(new)
    if n * m > MAX_CELLS:
        both = min(n, m)
        rest: list[Pair] = []
        for i, j in zip(old[:both], new[:both], strict=True):
            # nothing in common (or of two kinds, as a line and a comment): no note of a changed
            # line or part could say what went and what came
            rest += [(i, j)] if likeness(a[i], b[j]) > 0 else [(i, None), (None, j)]
        rest += [(i, None) for i in old[both:]]
        rest += [(None, j) for j in new[both:]]
        return rest
    # best[i][j]: how alike the rest from i and j can be made, keeping the order
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    like = [[likeness(a[i], b[j]) for j in new] for i in old]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            taken = like[i][j] + best[i + 1][j + 1] if like[i][j] >= ALIKE else 0.0
            best[i][j] = max(taken, best[i + 1][j], best[i][j + 1])
    out: list[Pair] = []
    i = j = 0
    while i < n and j < m:
        if like[i][j] >= ALIKE and best[i][j] == like[i][j] + best[i + 1][j + 1]:
            out.append((old[i], new[j]))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            out.append((old[i], None))
            i += 1
        else:
            out.append((None, new[j]))
            j += 1
    return [*out, *((k, None) for k in old[i:]), *((None, k) for k in new[j:])]


def _shift(a: Sheet, b: Sheet) -> int:
    """The semitones the whole song was moved by, 0 when it was not: more than half of its lines
    with chords are the old ones that much higher."""

    def lines(sheet: Sheet) -> Counter[Any]:
        return Counter(_line_key(ln) for s in sheet.sections for ln in s.lines if ln.chords)

    now = lines(b)
    if (lines(a) & now).total() * 2 > now.total():
        return 0
    for n in SHIFTS:
        if (lines(a.transpose(n)) & now).total() * 2 > now.total():
            return n
    return 0


# --- the notes ------------------------------------------------------------------------------------


def _note(op: str, what: str, **more: Any) -> dict[str, Any]:
    return {"op": op, "what": what, **more}


def _head_notes(
    a: Sheet, b: Sheet, before: dict[str, Any], after: dict[str, Any], shift: int
) -> list[dict[str, Any]]:
    out = []
    follows = bool(shift and a.key and a.key.transpose(shift) == b.key)  # the key moved along
    if shift:
        keys = {"old": before["key"] or "", "new": after["key"] or ""} if follows else {}
        out.append(_note("changed", "shift", count=shift, **keys))
    for name in FIELDS:
        if _field(a, name) != _field(b, name) and not (name == "key" and follows):
            # the capo as the sheet has it: the piano's view shows none
            sides = (a.capo, b.capo) if name == "capo" else (before[name], after[name])
            was, now = (str(side or "") for side in sides)
            out.append(_note("changed", "field", field=name, old=was, new=now))
    for name in sorted(a.meta.keys() | b.meta.keys()):
        old, new = a.meta.get(name), b.meta.get(name)
        if old != new:
            op = "added" if old is None else "removed" if new is None else "changed"
            out.append(_note(op, "field", field=name, old=old or "", new=new or ""))
    return out


def _part(
    a: Sheet,
    b: Sheet,
    before: dict[str, Any],
    after: dict[str, Any],
    i: int | None,
    j: int | None,
    pairs: list[Pair],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """One part with its lines paired, and what is to say about it."""
    if i is None or j is None:
        sheet, op = (b, "added") if i is None else (a, "removed")
        at = i if i is not None else j or 0
        part = sheet.sections[at]
        n = len(part.lines)
        lines = [_line(op, k if j is None else None, k if i is None else None) for k in range(n)]
        note = _note(
            op,
            "repeat" if part.repeat_of is not None else "part",
            **_name(part),
            **_place(sheet, at),
            count=n,
            chords=any(ln.chords for ln in part.lines),
        )
        if n:  # all of them, however many: the note leaves nothing of the part unsaid
            note["lines"] = (after if i is None else before)["sections"][at]["lines"]
        return {"state": op, "old": i, "new": j, "lines": lines}, [note]
    old, new = a.sections[i], b.sections[j]
    notes = []
    if (old.kind, old.label) != (new.kind, new.label):
        was = {"old": old.label, "old_kind": old.kind, "new": new.label}
        notes.append(_note("changed", "label", **_name(new), **was))
    if old.repeat_of is not None and (old.repeat_of, new.repeat_of) not in pairs:
        notes.append(_note("changed", "repeat", **_name(new)))
    lines = []
    for k, m in _pair(old.lines, new.lines, _line_key, _line_likeness):
        both = k is not None and m is not None
        same = both and _line_key(old.lines[k or 0]) == _line_key(new.lines[m or 0])
        state = "added" if k is None else "removed" if m is None else "same" if same else "changed"
        lines.append(_line(state, k, m))
        if not same:
            was_shown = before["sections"][i]["lines"][k] if k is not None else None
            now_shown = after["sections"][j]["lines"][m] if m is not None else None
            at = (m if m is not None else k or 0) + 1
            notes.append(_line_note(state, was_shown, now_shown) | _name(new) | {"line": at})
    state = "changed" if notes else "same"
    return {"state": state, "old": i, "new": j, "lines": lines if notes else []}, notes


def _line(state: str, old: int | None, new: int | None) -> dict[str, Any]:
    return {"state": state, "old": old, "new": new}


def _name(part: Section) -> dict[str, str]:
    return {"part": part.label, "kind": part.kind}


def _place(sheet: Sheet, at: int) -> dict[str, str]:
    """Where a part stands: behind the one before it, or before the next at the start."""
    near = at - 1 if at else at + 1
    if near >= len(sheet.sections):
        return {}
    part = sheet.sections[near]
    return {"side": "after" if at else "before", "near": part.label, "near_kind": part.kind}


def _line_note(
    state: str, old: dict[str, Any] | None, new: dict[str, Any] | None
) -> dict[str, Any]:
    """What happened to one line, in the chord names the sheet shows (``render``'s lines)."""
    if old is None or new is None:
        line = new or old or {}
        text, marks = _said(line)
        what = "comment" if "comment" in line else "line"
        side = "new" if old is None else "old"
        return _note(state, what, **{side: text, f"{side}_chords": _join(marks)})
    (was, had), (now, has) = _said(old), _said(new)
    if "comment" in new:
        return _note(state, "comment", old=was, new=now)
    names = [m for _, m in had], [m for _, m in has]
    moved = _moved(was, had, now, has)
    said = {"moved": " ".join(moved)} if moved else {}
    if was == now:
        if names[0] == names[1]:
            return _note(state, "place", new_chords=" ".join(moved))
        return _note(state, "chords", **_chords(had, has), **said)
    if names[0] == names[1] and not moved:
        what = "spacing" if was.split() == now.split() else "text"
        return _note(state, what, old=was, new=now)
    chords = {"old_chords": _join(had), "new_chords": _join(has)}
    return _note(state, "both", old=was, new=now, **chords, **said)


Marks = list[tuple[int, str]]  # where in the words a chord stands, and its name


def _said(line: dict[str, Any]) -> tuple[str, Marks]:
    if "comment" in line:
        return line["comment"], []
    text, marks = "", []
    for seg in line["segments"]:
        if seg["chord"] is not None:
            marks.append((len(text), seg["chord"] or "[]"))
        text += seg["text"]
    return text, marks


def _join(marks: Marks) -> str:
    return " ".join(name for _, name in marks)


def _chords(had: Marks, has: Marks) -> dict[str, Any]:
    """Which chords became which. One of several alike is named by its place in the line."""
    if [at for at, _ in had] != [at for at, _ in has]:
        return {"old_chords": _join(had), "new_chords": _join(has)}
    diff = [k for k in range(len(had)) if had[k][1] != has[k][1]]
    stay = {had[k][1] for k in range(len(had)) if had[k][1] == has[k][1]}
    if len(diff) > 1 and any(had[k][1] in stay for k in diff):
        # some of the chords alike change and others stay: only the whole line tells which
        return {"old_chords": _join(had), "new_chords": _join(has)}
    out: dict[str, Any] = {
        "old_chords": " ".join(had[k][1] for k in diff),
        "new_chords": " ".join(has[k][1] for k in diff),
        "count": len(diff),
    }
    if len(diff) == 1 and sum(name == had[diff[0]][1] for _, name in had) > 1:
        out["nth"] = diff[0] + 1
    return out


def _moved(was: str, had: Marks, now: str, has: Marks) -> list[str]:
    """The chords of the new line that stand in another place than before: those that kept their
    name, and those that took the place of another when as many went as came."""
    same = _same_place(was, now)

    def likeness(a: tuple[int, str], b: tuple[int, str]) -> float:
        return 0.0 if a[1] != b[1] else 1.0 if same(a[0], b[0]) else 0.99

    found = _pair_changed(had, has, range(len(had)), range(len(has)), likeness)
    pairs = [(i, j) for i, j in found if i is not None and j is not None]
    gone = [i for i, j in found if i is not None and j is None]
    new = [j for i, j in found if j is not None and i is None]
    if len(gone) == len(new):
        pairs += zip(gone, new, strict=True)
    return [
        has[j][1] for i, j in sorted(pairs, key=lambda p: p[1]) if not same(had[i][0], has[j][0])
    ]


def _same_place(was: str, now: str) -> Callable[[int, int], bool]:
    """Whether a place in the old words is that place in the new ones. Between words that stayed,
    another number of words leaves only the first and the last place to tell."""
    old, new = ([(m.start(), m.group()) for m in re.finditer(r"\S+", t)] for t in (was, now))
    starts = [at for at, _ in old], [at for at, _ in new]
    texts = [w for _, w in old], [w for _, w in new]
    # no line of a song is as long as JUNK_FROM words: rather too many places named than one missed
    if was == now or max(len(old), len(new)) > JUNK_FROM:
        return lambda at, to: at == to
    blocks = difflib.SequenceMatcher(None, *texts, autojunk=False).get_matching_blocks()
    # the words that stayed, as indexes before and after, with the edges of the line around them
    kept = [(-1, -1), *((b.a + k, b.b + k) for b in blocks for k in range(b.size))]
    ends = [*kept[1:], (len(old), len(new))]
    kept_at = [i for i, _ in kept], [j for _, j in kept]

    def place(side: int, at: int) -> tuple[int, int, int]:
        """The last word that stayed before the place, the word counted from there, and how far
        into it (0: at its start)."""
        word = max(bisect_right(starts[side], at) - 1, 0)
        into = max(at - starts[side][word], 0) if starts[side] else 0
        last = bisect_right(kept_at[side], word if into else word - 1) - 1
        return last, word - kept_at[side][last], into

    def same(at: int, to: int) -> bool:
        (last, i, into), (new_last, j, new_into) = place(0, at), place(1, to)
        if last != new_last:
            return False
        if i == 0 or j == 0:  # inside a word that stayed, or behind it
            return (i, into) == (j, new_into)
        sizes = [ends[last][s] - kept[last][s] for s in (0, 1)]
        if sizes[0] == sizes[1]:  # word for word
            if i != j or not into or not new_into:
                return i == j and into == new_into
            words = texts[0][kept[last][0] + i], texts[1][kept[last][1] + j]
            return _same_letter(words[0], into, words[1], new_into)
        first = (i == 1 and not into), (j == 1 and not new_into)
        final = (i == sizes[0] and not into), (j == sizes[1] and not new_into)
        return all(first) or all(final) or not any(first + final)

    return same


def _same_letter(was: str, at: int, now: str, to: int) -> bool:
    """Whether a place in a word is that place in the word it became, as far as the letters that
    stayed tell."""
    shortest = min(len(was), len(now))
    head = next((k for k in range(shortest) if was[k] != now[k]), shortest)
    left = shortest - head
    tail = next((k for k in range(left) if was[-1 - k] != now[-1 - k]), left)
    if at != to and (at < head or to < head):
        return False
    in_tail = at > len(was) - tail or to > len(now) - tail
    return not in_tail or len(was) - at == len(now) - to
