"""The quote of a claim: the passage of a tool's excerpt that shares the most words with it, as it
stands there (shortened, never reworded). Was part of the hand-over's file (D65); the results of
the applications quote their evidence with it (``message_result.py``). D142 retired the rest."""

from __future__ import annotations

import re

QUOTE_CHARS = 320

_WORD = re.compile(r"[\wäöüß]{4,}", re.I)


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ0-9`\"(\[])")
_ESCAPED_BREAK = re.compile(re.escape(chr(92)) + "[nrt]")


def _passages(line: str, limit: int) -> list[str]:
    """A line as the passages best_quote chooses from. A short line is one passage. A web page
    arrives as one long line (menus first, the text later): it is cut into sentences, so the
    sentence that shares the claim's words is found and not the start of the page. Every passage
    is a literal part of the line."""
    if len(line) <= limit:
        return [line]
    parts: list[str] = []
    for piece in _ESCAPED_BREAK.split(line):
        parts += [p.strip() for p in _SENTENCE_END.split(piece) if p.strip()]
    return parts or [line]


def _window_start(text: str, wanted: set[str]) -> int:
    """Where a too long passage is quoted from: a few words before the first word of the claim, at
    a word boundary. A web page's menu has no sentence end, so its sentence starts with the menu."""
    for match in _WORD.finditer(text):
        if match.group(0).lower() in wanted:
            back = text.rfind(" ", 0, max(match.start() - 40, 0))
            return back + 1 if back >= 0 else 0
    return 0


def best_quote(claim: str, excerpt: str, limit: int = QUOTE_CHARS) -> str:
    """The passage of ``excerpt`` that shares the most words with ``claim``, as it stands there
    (whitespace folded, shortened with an ellipsis, never reworded); the start of the excerpt
    when no word is shared; empty for an empty excerpt."""
    lines = [" ".join(line.split()) for line in re.split(r"[\r\n]+", excerpt) if line.strip()]
    lines = [part for line in lines for part in _passages(line, limit)]
    if not lines:
        return ""
    wanted = {w.lower() for w in _WORD.findall(claim)}
    scored = [
        (len(wanted & {w.lower() for w in _WORD.findall(line)}), -i, line)
        for i, line in enumerate(lines)
    ]
    score, _, best = max(scored)
    chosen = best if score > 0 else lines[0]
    if len(chosen) <= limit:
        return chosen
    start = _window_start(chosen, wanted) if score > 0 else 0
    window = chosen[start:]
    return window if len(window) <= limit else window[: limit - 1].rstrip() + "…"
