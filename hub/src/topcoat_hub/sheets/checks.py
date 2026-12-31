"""What is doubtful about a sheet, computed, so a bad import or research shows at once.

Each finding is data (``code`` and ``detail``); the GUI puts it into words. The text checks work on
any sheet, also a pasted or old one; those about sources need a research's.
"""

import re
from difflib import SequenceMatcher
from typing import Any

from topcoat_hub.sheets import verses
from topcoat_hub.sheets.chordpro import Line, Sheet
from topcoat_hub.sheets.chords import parse_chord

MAX_DETAIL = 6
FRAGMENTS = 4  # unnamed parts of one line: verses cut into lines
LONG_CHORUS = 10  # lines; a verse may have run into it
MAX_WORDS = 1500  # compared with the reference on every read: a long, repetitive text takes seconds
# the whole name: "Unknown Mortal Orchestra" and "Various Cruelties" are bands
_PLACEHOLDER = re.compile(
    r"^(?:misc\b.*|various(?: artists?)?|(?:unknown|unbekannt(?:e[rs]?)?)(?: (?:artist|interpret|"
    r"künstler))?|anonym(?:ous|us)?)$",
    re.I,
)
# common German words a page may write without umlauts ("fuer"); "neue" or "Feuer" are none, nor
# are "blueberry", "blue moon" in one word, or the Spanish "fuera", "fuerte", "fuerza", "fueron"
_ASCII_UMLAUT = re.compile(
    r"\b\w*(?:fuer(?!a|on|t|z)|(?<!bl)ueber|schoen|maed|gruen|gruess|roeck|floeck|glaenz|gluec|glueh|koenig|moecht|"
    r"spaet|waer|oeffn|muess|kuess|blaett|bluem(?!oo)|baeum|traeum|staend|haend|naecht|froehl)\w*",
    re.I,
)
_LEFTOVER = re.compile(
    r"^\s*(?:solo|intro|outro|tip+|note)\s*:|\bplay (?:the|it|this|refrain|chorus)\b|"
    r"https?://|={4,}|\bring ?out\b",
    re.I,
)


def is_placeholder(artist: str) -> bool:
    return _PLACEHOLDER.match(artist.strip()) is not None


def _lyric_lines(sheet: Sheet) -> list[str]:
    return [
        ln.lyrics.strip()
        for s in sheet.sections
        if s.repeat_of is None and s.kind != "tab"
        for ln in s.lines
        if ln.comment is None and ln.lyrics.strip()
    ]


def _chord_run(line: str) -> bool:
    """Two chord names standing apart in a sung line ("F      G ..."): a chord line read as text."""
    apart = re.findall(r"(?:^|(?<=\s\s))([A-H][#b]?(?:m|7|m7|sus[24])?)(?=\s\s|$)", line)
    return sum(1 for t in apart if parse_chord(t) is not None) >= 2


def _lone_chord(ln: Line) -> bool:
    """A chord name as the only word under the line's chords ("Bm      [Em]")."""
    return bool(ln.chords) and parse_chord(ln.lyrics.strip()) is not None


def _words(text: str) -> list[str]:
    return re.findall(
        r"[^\W\d_]+", text.replace("'", "").replace("\N{RIGHT SINGLE QUOTATION MARK}", "")
    )


def _plain(text: str) -> str:
    return " ".join(_words(text)).lower()


def _differences(lines: list[str], reference: str, vouched: list[str]) -> list[str]:
    """Single words the sheet sings otherwise than the reference ("winter → christmas"), without
    those other sources sing as the sheet does (``correct.py``): a typo of the reference."""
    mine, theirs = _words(" ".join(lines))[:MAX_WORDS], _words(reference)[:MAX_WORDS]
    sm = SequenceMatcher(
        None, [w.lower() for w in mine], [w.lower() for w in theirs], autojunk=False
    )
    out = [
        f"{' '.join(mine[a:b])} → {' '.join(theirs[c:d])}"
        for tag, a, b, c, d in sm.get_opcodes()
        if tag == "replace"
        and b - a == d - c
        and b - a <= 2
        and not all(w.lower() in vouched for w in mine[a:b])
    ]
    return list(dict.fromkeys(out))


def findings(sheet: Sheet, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(code: str, detail: list[str] | None = None) -> None:
        out.append({"code": code, "detail": (detail or [])[:MAX_DETAIL]})

    lines = _lyric_lines(sheet)
    sung = ""  # the reference's words: what it sings is no leftover ("play the game")
    if sources:
        chosen = next((s for s in sources if s.get("chosen")), None)
        if len(sources) == 1:
            add("single_source")
        if chosen is not None:  # a research from before the reference was kept says nothing here
            if chosen.get("excluded"):
                add("unverified", [str(f) for f in chosen.get("flags") or []])
            reference = chosen.get("reference")
            if reference is None:
                add("no_reference")
            else:
                lyrics = str(reference.get("lyrics") or "")
                sung = f" {_plain(lyrics)} "
                if differ := _differences(lines, lyrics, chosen.get("vouched") or []):
                    add("lyrics_differ", differ)
    if is_placeholder(sheet.artist):
        add("placeholder_artist", [sheet.artist])
    if ascii_words := [m.group() for ln in lines for m in _ASCII_UMLAUT.finditer(ln)]:
        add("ascii_umlauts", list(dict.fromkeys(ascii_words)))
    if left := [ln for ln in lines if _LEFTOVER.search(ln) and f" {_plain(ln)} " not in sung]:
        add("leftover_lines", left)
    lone = [
        ln.lyrics.strip()
        for s in sheet.sections
        if s.repeat_of is None and s.kind != "tab"
        for ln in s.lines
        if ln.comment is None and _lone_chord(ln)
    ]
    if run := [ln for ln in lines if _chord_run(ln)] + lone:
        add("chords_in_lyrics", run)
    own = [s for s in sheet.sections if s.repeat_of is None]
    single = [s for s in own if verses.unnamed(s) and verses.sung_lines(s) == 1]
    if len(single) >= FRAGMENTS and 2 * len(single) > len(own):
        add("fragmented", [str(len(single))])
    if long := [s for s in own if s.kind == "chorus" and verses.sung_lines(s) >= LONG_CHORUS]:
        add("long_chorus", [f"{s.label} ({verses.sung_lines(s)})" for s in long])
    note = sheet.meta.get("x_verses", "")
    count = len(verses.verse_parts(sheet))
    if re.fullmatch(r"\d+/\d+", note):
        add("shortened", [note])
    elif not note and count > verses.MANY:
        add("many_verses", [str(count)])
    return out


def verse_choice(sheet: Sheet, sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What the person picks from when the verses are questioned: every verse with how many
    recordings sing it (as the research counted)."""
    parts = verses.verse_parts(sheet)
    if sheet.meta.get("x_verses") or len(parts) <= verses.MANY:
        return None
    counted: dict[str, Any] = next((s["verses"] for s in sources if s.get("verses")), {})
    sung = counted.get("sung") or {}
    total = int(counted.get("recordings") or 0)
    out = []
    for i in parts:
        line = verses.first_line(sheet.sections[i])
        n = sung.get(line)
        keep = n is None or total < verses.MIN_RECORDINGS or 2 * n >= total
        out.append(
            {"index": i, "label": sheet.sections[i].label, "line": line, "sung": n, "keep": keep}
        )
    return {"recordings": total, "verses": out}
