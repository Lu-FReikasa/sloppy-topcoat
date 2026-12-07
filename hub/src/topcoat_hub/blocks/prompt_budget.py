"""A block step's prompt fitted to the context of the node that serves it (#604).

The agent loop fits its prompt to the loaded context (``agent_loop._fit_to_context``); an ``ask``
step of a block program did not, so the lead of an issue investigation (up to 40,000 characters of
findings plus the wiki excerpt and decisions) overflowed a model loaded with 8k or 16k tokens in
its late rounds. Here the step's longest message is cut to a character budget from the
reservation's context length: the start and the newest text stay whole, and of the part between
only the lines that quote a ``path:line`` are kept (what the findings point at), the newest first.
"""

from __future__ import annotations

import re

CHARS_PER_TOKEN = 3.0  # a careful estimate: code and file paths take more tokens than prose
MARGIN_TOKENS = 512  # chat template, role markers and the rounding of the estimate
MIN_CHARS = 2000  # below this nothing useful is left; the call goes out and the node says so
SMALLEST_CONTEXT = 4096  # a prompt that fits this fits every node: no reservation needed

# a file path with an extension and a line number (``hub/src/x.py:12``, ``x.go:3``), not a time
QUOTE = re.compile(r"[\w-]*(?:/[\w.-]+)*\.[A-Za-z]\w*:\d+")
MARKER = "[... {n} characters left out to fit the model's context; their path:line quotes follow]"
END = "[... the newest part follows]"


def tokens(chars: int) -> int:
    return int(chars / CHARS_PER_TOKEN)


def message_chars(messages: list[dict[str, str]]) -> int:
    return sum(len(m.get("content") or "") for m in messages)


def may_overflow(messages: list[dict[str, str]], max_tokens: int) -> bool:
    """Could the step need more than the smallest context a node loads? Only then is it worth a
    reservation to learn the real one."""
    return tokens(message_chars(messages)) + max_tokens + MARGIN_TOKENS > SMALLEST_CONTEXT


def budget_chars(context_length: int, max_tokens: int) -> int:
    """How many characters of prompt fit next to the answer in ``context_length`` tokens."""
    room = context_length - max_tokens - MARGIN_TOKENS
    return max(int(room * CHARS_PER_TOKEN), MIN_CHARS)


def trim_text(text: str, chars: int) -> str:
    """``text`` cut to about ``chars``: its first quarter and its last half stay, and of the
    middle only the ``path:line`` quote lines, the newest when they do not all fit."""
    if len(text) <= chars:
        return text
    head_end = text.rfind("\n", 0, chars // 4) + 1 or chars // 4
    tail_start = text.find("\n", len(text) - chars // 2)
    tail_start = tail_start + 1 if tail_start >= 0 else len(text) - chars // 2
    if tail_start <= head_end:
        return text[:head_end] + text[len(text) - (chars - head_end) :]
    middle = text[head_end:tail_start]
    marker = MARKER.format(n=len(middle))
    room = chars - head_end - (len(text) - tail_start) - len(marker) - len(END) - 3
    quotes: list[str] = []
    for line in reversed(middle.splitlines()):
        line = line.strip()
        if not line or not QUOTE.search(line):
            continue
        if len(line) + 1 > room:
            break
        quotes.append(line)
        room -= len(line) + 1
    quotes.reverse()
    parts = [text[:head_end].rstrip("\n"), marker, *quotes, END, text[tail_start:]]
    return "\n".join(parts)


def fit(messages: list[dict[str, str]], chars: int) -> tuple[list[dict[str, str]], int]:
    """The messages with their longest one cut so all of them fit ``chars``; also how many
    characters were left out (0: they fit as they were). A system message (the step's rules) is
    never cut."""
    total = message_chars(messages)
    others = [i for i, m in enumerate(messages) if m.get("role") != "system"]
    if total <= chars or not others:
        return messages, 0
    longest = max(others, key=lambda i: len(messages[i].get("content") or ""))
    text = messages[longest].get("content") or ""
    room = max(chars - (total - len(text)), MIN_CHARS)
    cut = trim_text(text, room)
    if len(cut) >= len(text):
        return messages, 0
    out = list(messages)
    out[longest] = {**messages[longest], "content": cut}
    return out, len(text) - len(cut)
