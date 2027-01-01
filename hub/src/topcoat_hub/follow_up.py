"""Is a message a follow-up about what an employee found? Rules, no model call.

Live 2027-01-01: Administration reported restarts of a service, the person asked to have that
problem explained, and the routing model gave it to Development, which has no tool for a machine.
It searched notes and issues for many minutes and never saw what had been found."""

from __future__ import annotations

import re

_WORD = re.compile(r"[^\W_][\w-]{4,}")
# words every follow-up has: they say nothing about what it is about
_COMMON = frozenset(
    [
        "about",
        "again",
        "bitte",
        "before",
        "could",
        "detail",
        "details",
        "detailliert",
        "detaillierte",
        "erklär",
        "erkläre",
        "erklären",
        "erklärung",
        "explain",
        "explanation",
        "fehler",
        "finding",
        "found",
        "genau",
        "genauer",
        "issue",
        "läuft",
        "nochmal",
        "problem",
        "probleme",
        "problems",
        "please",
        "prüfe",
        "result",
        "server",
        "should",
        "there",
        "these",
        "those",
        "warum",
        "what's",
        "which",
        "why",
        "would",
        "wieso",
    ]
)
_CODE = re.compile(
    r"\b(code\w*|quell(?:code|text)\w*|source|repo\w*|branch|commit|pull request|PR|"
    r"klasse|class|implement\w*|programmier\w*|entwicklung|development|"
    r"im hub|in topcoat|in the hub)\b",
    re.I,
)


def words(text: str) -> set[str]:
    """The words of ``text`` that can name a thing."""
    return {w for w in (m.group(0).casefold() for m in _WORD.finditer(text)) if w not in _COMMON}


def about(said: str, finding: str) -> bool:
    """Does ``said`` name something the finding is about?"""
    return bool(words(said) & words(finding))


def asks_for_code(text: str) -> bool:
    """Does the person's own message ask about source code or name Development?"""
    return bool(_CODE.search(text))
