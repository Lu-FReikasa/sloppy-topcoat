"""Does a claim cite a read of the source it names? A check of a draft without a model (#530).

Live 2026-12-06 (Administration, house model): the answer said "access to the journal failed so
far [E3]" while the journal was never read and E3 was a ``logs.search``. The cited result exists,
so the citation check finds nothing wrong, and a claim about one source rests on a read of another.

This module takes the sentences of a draft (the summary and each finding) that cite reads and name
a source: a capability by its name (``docker.inspect``) or one of a few sources by their common
words (the journal, a container's log). When none of the cited reads is a read of a source the
sentence names, the sentence is reported, and the draft goes back once like a claim about passing
tests that no test run backs (agent_loop._sent_back). A sentence that names no source, cites
nothing, or cites a mark this run does not have is left alone (citation_check.py covers those)."""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from topcoat_hub import citation_check, protocol

Read = tuple[str, dict[str, Any]]  # a read as the evidence records it: capability, input


def _where(read: Read, *places: str) -> bool:
    return str(read[1].get("where") or "all") in places


def _digest_of(read: Read, kind: str) -> bool:
    """A ``logs.digest`` read that summarised this kind of log: without ``source`` it read every
    configured source, and a node's default ones are ``journal`` and ``containers`` (PROTOCOL,
    ``config.tools.log_sources``); with one, a source of that name. Unlike a search, a digest's
    answer is the source itself, summed up (totals by level, templates, events)."""
    if read[0] != "logs.digest":
        return False
    source = read[1].get("source")
    return not source or (isinstance(source, str) and kind in source.lower())


@dataclass(frozen=True)
class Source:
    """A source a claim can name in words, and which reads show it."""

    name: str  # how the note to the model calls it
    words: re.Pattern[str]
    shows: Callable[[Read], bool]
    read_with: str  # the read the note suggests


# A logs.search over everything (where=all, the default) also scans the journal, but its answer
# is a list of matching lines, not the journal: the live claim "access to the journal failed
# [E3]" rested on such a search. So a search counts for the journal only when it searched nothing
# else (where=journal or one unit); the same for container logs. The price: a true "no error in
# the journal [E3]" backed by a search over all goes back once too (one step; #562 names it).
SOURCES = (
    Source(
        "the journal",
        re.compile(r"\bjournal(?:ctl|s)?\b", re.IGNORECASE),
        lambda r: (
            r[0] == "journal.logs"
            or (r[0] == "logs.search" and (_where(r, "journal") or bool(r[1].get("unit"))))
            or _digest_of(r, "journal")
        ),
        "journal.logs (or logs.search with where=journal)",
    ),
    Source(
        "a container's log",
        re.compile(r"\b(?:docker|container)[ -]?logs?\b", re.IGNORECASE),
        lambda r: (
            r[0] in ("docker.logs", "compose.logs")
            or (r[0] == "logs.search" and (_where(r, "containers") or bool(r[1].get("container"))))
            or _digest_of(r, "container")
            or _digest_of(r, "docker")
        ),
        "docker.logs (or logs.search with where=containers)",
    ),
)
_NAMES = frozenset(c.name for c in protocol.CAPABILITIES)
# a name may end its sentence ("... from docker.inspect."): only a dot that goes on is part of it
_CAPABILITY = re.compile(r"(?<![\w.])[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*(?!\w|\.\w)")
_REF = re.compile(r"\bE\d+\b")
# a sentence ends at . ! ? before a space or the end, so a capability name ("docker.inspect") or a
# number ("1.5") stays inside it (citation_check._SENTENCE would cut "docker." off the sentence)
_SENTENCE = re.compile(r"(?:[^.!?\n]|[.!?](?!\s|$))+(?:[.!?]+(?=\s|$)|\n|$)")
MAX_REPORTED = 3


def _is(name: str) -> Callable[[Read], bool]:
    return lambda read: read[0] == name


def _named(sentence: str) -> list[Source]:
    """The sources a sentence names: capabilities by name, then the sources of ``SOURCES``."""
    out: list[Source] = []
    for name in dict.fromkeys(m for m in _CAPABILITY.findall(sentence) if m in _NAMES):
        out.append(Source(name, re.compile(re.escape(name)), _is(name), name))
    # a capability's name holds the word too ("journal.logs"): count each source once
    plain = _CAPABILITY.sub(" ", sentence)
    out += [s for s in SOURCES if s.words.search(plain)]
    return out


def _claims(summary: str, findings: Iterable[Mapping[str, Any]]) -> list[tuple[str, list[str]]]:
    """(sentence, the marks it cites) for every sentence of the draft that cites a read."""
    out: list[tuple[str, list[str]]] = []
    for raw in _SENTENCE.findall(summary or ""):
        sentence = " ".join(raw.split())
        refs = citation_check.cited(sentence)
        if refs:
            out.append((sentence, refs))
    for x in findings:
        claim = " ".join(str(x.get("claim") or "").split())
        given = x.get("evidence")
        refs = [r for v in (given if isinstance(given, list) else []) for r in _REF.findall(str(v))]
        refs += citation_check.cited(claim)
        if claim and refs:
            out.append((claim, list(dict.fromkeys(refs))))
    return out


def mismatched(
    summary: str, findings: Iterable[Mapping[str, Any]], reads: Mapping[str, Read]
) -> list[tuple[str, list[str], list[Source]]]:
    """The claims whose cited reads show none of the sources the claim names: (sentence, its
    marks, the sources it names). ``reads`` maps a mark (``E3``) to the read behind it; a claim
    that cites a mark without a read (a note, a page, a mark the run does not have) is left out."""
    out: list[tuple[str, list[str], list[Source]]] = []
    for sentence, refs in _claims(summary, findings):
        named = _named(sentence)
        if not named or any(r not in reads for r in refs):
            continue
        if not any(src.shows(reads[r]) for r in refs for src in named):
            out.append((sentence, refs, named))
        if len(out) >= MAX_REPORTED:
            break
    return out


def wrong_source(
    summary: str, findings: Iterable[Mapping[str, Any]], reads: Mapping[str, Read]
) -> str:
    """The note that sends a draft back for claims citing a read of another source, or ``""``."""
    found = mismatched(summary, findings, reads)
    if not found:
        return ""
    lines = []
    for sentence, refs, named in found:
        what = ", ".join(f"{r} is {reads[r][0]}" for r in refs)
        lines.append(
            f'"{sentence[:200]}" names {" / ".join(s.name for s in named)}, but {what}: '
            f"a read of {named[0].read_with} would show it."
        )
    return (
        "Your draft cites reads that do not show what the claim is about:\n- "
        + "\n- ".join(lines)
        + "\nMake that read now, or say plainly that you did not look at it and drop the mark. "
        "A mark backs a claim only when the read it points to is a read of what the claim names. "
        "Then finish again."
    )


def reads_of(rows: Iterable[Any]) -> dict[str, Read]:
    """Mark -> (capability, input) of the evidence rows of a task that come from a tool call."""
    out: dict[str, Read] = {}
    for e in rows:
        source = e.source if isinstance(e.source, dict) else {}
        capability = source.get("capability")
        if isinstance(capability, str) and capability:
            given = source.get("input")
            out[e.ref] = (capability, given if isinstance(given, dict) else {})
    return out
