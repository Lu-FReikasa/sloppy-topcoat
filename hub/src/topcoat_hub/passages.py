"""Long texts for fast readers (issues 2.61, 2.62): cut a text into pieces without losing a
character, and pass on of a model's answer only what stands in its piece.

A small model may find the passages of a long chat, report or log that touch a question; it may
not invent one. The finder numbers the lines of each piece and the model names line ranges
(``ranges_found``): the hub cuts the lines out itself, so nothing goes on that is not in the text.
Quoting the text back (``verified``) was the first way; live 2026-12-16 it broke on every text
with a double quote in it: the 9B model did not escape it, the schema's grammar took it for the
end of the string, and the quote was cut there. First draft by the local pipeline (Qwen4),
finished by hand.
"""

import json
import re
from typing import Any

MIN_QUOTE = 8
MAX_WHY = 300
MAX_RANGE = 30  # lines one range may hold: "1-400" is no finding
_NUMBERED = re.compile(r"^\d+\| ", re.MULTILINE)
_RANGE = re.compile(r"^\s*(\d+)\s*(?:[-\u2013]\s*(\d+))?\s*$")
# the quote marks of German, English and French texts
_QUOTE_MARKS = "\"'\u201e\u201c\u201d\u00ab\u00bb\u201a\u2018\u2019"
_ELLIPSIS = re.compile(r"^(?:\.\.\.|…)+|(?:\.\.\.|…)+$")


def split(text: str, size: int = 12000) -> list[tuple[int, str]]:
    """Pieces of at most ``size`` characters, each ``(first line from 1, text)``; joined they are
    ``text``. A piece ends at the latest good place past half its size: before a heading line
    (``#``), else after a blank line, else after a line break, else at ``size``."""
    if not text:
        return []
    pieces: list[tuple[int, str]] = []
    start = 0
    while start < len(text):
        if start + size >= len(text):
            end = len(text)
        else:
            end = _cut(text, start + size // 2, start + size)
        pieces.append((1 + text.count("\n", 0, start), text[start:end]))
        start = end
    return pieces


def _cut(text: str, lo: int, hi: int) -> int:
    """The latest good place in ``(lo, hi]``: the start of a heading line, else the end of a blank
    line, else the end of a line."""
    region = text[lo:hi]
    for pattern in (r"\n(?=#)", r"\n\n", r"\n"):
        found = list(re.finditer(pattern, region))
        if found:
            return lo + found[-1].end()
    return hi


def _answer_items(answer: str) -> list[Any]:
    """The JSON list of the answer, also inside a ```json block, or one JSON object per line (a
    small model's answer without a schema); anything else: []."""
    text = answer.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    for candidate in (text, fenced.group(1) if fenced else None):
        if candidate is None:
            continue
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, list):
            return data
    items: list[Any] = []
    for line in (fenced.group(1) if fenced else text).splitlines():
        try:
            item = json.loads(line.strip().rstrip(","))
        except ValueError:
            continue
        if isinstance(item, dict):
            items.append(item)
    return items


def _clean(quote: str) -> str:
    """The quote without the marks and ellipses a model puts around it."""
    before = None
    while before != quote:
        before = quote
        quote = _ELLIPSIS.sub("", quote.strip()).strip()
        if len(quote) >= 2 and quote[0] in _QUOTE_MARKS and quote[-1] in _QUOTE_MARKS:
            quote = quote[1:-1]
    return quote


def _squeezed(text: str) -> tuple[str, list[int]]:
    """``text`` with every run of whitespace as one space, and for each of its characters the
    index in ``text`` it comes from."""
    chars: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        if ch.isspace():
            if chars and chars[-1] == " ":
                continue
            ch = " "
        chars.append(ch)
        origin.append(i)
    return "".join(chars), origin


def verified(answer: str, piece: str, first_line: int = 1) -> list[dict[str, Any]]:
    """The quotes of ``answer`` (a JSON list of ``{"quote", "why"}``) that stand in ``piece``,
    word for word or with other whitespace: ``{"quote": <as in the piece>, "why", "line"}``,
    by line. Short ones (under ``MIN_QUOTE`` characters) and repeats of a place are left out."""
    squeezed, origin = _squeezed(piece)
    found: dict[int, dict[str, Any]] = {}
    for item in _answer_items(answer):
        if not isinstance(item, dict) or not isinstance(item.get("quote"), str):
            continue
        quote = _clean(item["quote"])
        if len(quote) < MIN_QUOTE:
            continue
        at = piece.find(quote)
        if at >= 0:
            text = quote
        else:
            short = _squeezed(quote)[0].strip()
            hit = squeezed.find(short)
            if hit < 0 or not short:
                continue
            at = origin[hit]
            text = piece[at : origin[hit + len(short) - 1] + 1]
        if at in found:
            continue
        why = item.get("why")
        found[at] = {
            "quote": text,
            "why": why[:MAX_WHY] if isinstance(why, str) else "",
            "line": first_line + piece.count("\n", 0, at),
        }
    return [found[at] for at in sorted(found)]


def numbered(piece: str, first_line: int = 1) -> str:
    """The piece with each line headed by its number in the whole text: ``120| text``."""
    return "\n".join(f"{first_line + n}| {line}" for n, line in enumerate(piece.split("\n")))


def unnumbered(text: str) -> str:
    """The piece ``numbered`` made, as it was."""
    return _NUMBERED.sub("", text)


def ranges_found(
    answer: str, piece: str, first_line: int = 1, max_lines: int = MAX_RANGE
) -> list[dict[str, Any]]:
    """The line ranges of ``answer`` (a JSON list of ``{"lines": "12-15", "why"}``) that lie in
    ``piece`` (whose first line is ``first_line``), cut to the piece and to ``max_lines`` lines,
    overlapping ones merged: ``{"first", "last", "why", "text"}`` with the piece's own lines."""
    lines = piece.split("\n")
    last_line = first_line + len(lines) - 1
    spans: list[tuple[int, int, str]] = []
    for item in _answer_items(answer):
        if not isinstance(item, dict):
            continue
        m = _RANGE.match(str(item.get("lines", "")))
        if m is None:
            continue
        a = int(m.group(1))
        b = int(m.group(2) or a)
        a, b = max(min(a, b), first_line), min(max(a, b), last_line)
        if a > b:
            continue  # wholly outside the piece: a line the model made up
        b = min(b, a + max_lines - 1)
        why = item.get("why")
        spans.append((a, b, why[:MAX_WHY] if isinstance(why, str) else ""))
    merged: list[list[Any]] = []
    for a, b, why in sorted(spans):
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
            if why and why not in merged[-1][2]:
                merged[-1][2] = f"{merged[-1][2]}; {why}" if merged[-1][2] else why
        else:
            merged.append([a, b, why])
    return [
        {
            "first": a,
            "last": b,
            "why": why,
            "text": "\n".join(lines[a - first_line : b - first_line + 1]),
        }
        for a, b, why in merged
    ]


def ranges_text(found: list[dict[str, Any]]) -> str:
    """Each range as a head (``Zeilen 27-31 (why):``) and its lines, indented, a blank between."""
    parts = []
    for f in found:
        where = (
            f"Zeile {f['first']}"
            if f["first"] == f["last"]
            else (f"Zeilen {f['first']}-{f['last']}")
        )
        head = f"{where} ({f['why']}):" if f.get("why") else f"{where}:"
        body = "\n".join(f"  {line}" for line in str(f["text"]).split("\n"))
        parts.append(f"{head}\n{body}")
    return "\n\n".join(parts)


def as_text(found: list[dict[str, Any]]) -> str:
    """One line per passage: the line, the quote in guillemets, a dash and why."""
    lines = []
    for f in found:
        quote = str(f.get("quote", "")).replace("\n", " / ")
        why = str(f.get("why") or "")
        lines.append(f"Zeile {f.get('line')}: «{quote}»" + (f" – {why}" if why else ""))  # noqa: RUF001
    return "\n".join(lines)
