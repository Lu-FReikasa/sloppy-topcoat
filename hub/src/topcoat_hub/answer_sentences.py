"""An answer sentence by sentence, for guards that change single sentences (claims, causes).

Code blocks and quoted lines are left as they are: a command or a quote is no statement of the
answer. The start of a line (a bullet, a number, a heading) is no part of its sentence."""

import re
from collections.abc import Callable

_FENCE = re.compile(r"^\s*(```|~~~)")
_QUOTE = re.compile(r"^\s*>")
_LEAD = re.compile(r"^\s*(?:(?:[-*+•]|\d{1,3}[.)]|#{1,6})\s+)?")
# the dots of "z. B.", "d. h." and "u. a." end no sentence; "It is in G." does
SENTENCE_END = re.compile(
    r"(?<=[.!?…])(?<!\b[zdu]\.)(?<!\bz\. B\.)(?<!\bz\.B\.)(?<!\bd\. h\.)(?<!\bd\.h\.)"
    r"(?<!\bu\. a\.)(?<!\bu\.a\.)\s+(?=\S)"
)


# the bars of a table row; "\\|" is a character of its cell
_BAR = re.compile(r"(?<!\\)\|")


def _table_row(line: str, change: Callable[[str], str | None]) -> str:
    """A row cell by cell: words put before its first bar would end the table."""
    out = []
    for cell in _BAR.split(line):
        words = cell.strip()
        changed = (change(words) or "") if words else words
        out.append(cell if changed == words else f" {changed} ")
    return "|".join(out)


def rewrite(text: str, change: Callable[[str], str | None]) -> str:
    """``text`` with each sentence as ``change`` returns it; ``None`` takes the sentence out, and
    its line with it when nothing else stands there."""
    out: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and line.strip() and not _QUOTE.match(line):
            if line.lstrip().startswith("|"):
                out.append(_table_row(line, change))
                continue
            lead = _LEAD.match(line)
            start = lead.end() if lead else 0
            parts = SENTENCE_END.split(line[start:])
            changed = [change(p) for p in parts]
            if changed != parts:
                kept = [p for p in changed if p]
                if not kept:
                    continue
                bold = line.count("**") % 2
                line = line[:start] + " ".join(kept)
                if line.count("**") % 2 != bold:  # the sentence took one end of the bold with it
                    line = line.replace("**", "")
        out.append(line)
    return "\n".join(out)
