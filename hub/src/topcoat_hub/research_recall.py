"""A question about an earlier research is answered from its report (#818).

Live 2026-12-08 (Recherche): "I started a research on Blu-ray menus in Plex or Jellyfin earlier,
can you summarize the results?" started a new research, and a second report on the same topic was
filed although the report of four hours before was in the library. Whether to look in the library
is no choice of a model here: before the chat starts (or offers) a research, the hub reads the
person's own reports and, when the question refers back to one ("vorhin", "my research on ...",
"the report about ...") and one report fits its topic, the chat answers from that report with its
link. A new research runs when nothing fits, or when the person asks for a new one.

Everything here is pure (no I/O): the chat reads the reports and starts the answer."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

# the thing referred to: a research or its report, as nouns ("berichten", "researchers" and the
# verb "research" in "research what changed in the last release" are none; see _verbs_out)
_WORK = (
    r"(?:recherche[n]?|bericht(?:e|es|s)?|ausarbeitung(?:en)?|research(?:es)?|reports?)"
    r"(?![\w-])"
)
# words that point back at something that is already there
_BACK = (
    r"(?:vorhin|vorher|früher|neulich|gestern|letzte[nmrs]?|schon|bereits|gestartet|gemacht|"
    r"angefangen|lief|earlier|previous(?:ly)?|before|already|started|last|yesterday|did|ran)"
)
_REFERS = re.compile(
    rf"\b{_BACK}\b[^.?!;]{{0,60}}\b{_WORK}|\b{_WORK}[^.?!;]{{0,60}}\b{_BACK}\b"
    rf"|\b(?:meine[nmrs]?|unsere[nmrs]?|deine[nmrs]?|my|our|your)\s+(?:\w+\s+)?{_WORK}"
    rf"|\b(?:de[mnr]|die|das|im|the)\s+{_WORK}\s+(?:zu[mr]?|über|about|on)\b",
    re.I,
)
# "research" is a noun only after one of these (or after one of these and one more word: "the
# Plex research"); otherwise it is the verb of a new ask
_NOUN_BEFORE = frozenset(
    [
        "the",
        "my",
        "our",
        "your",
        "this",
        "that",
        "a",
        "an",
        "earlier",
        "previous",
        "last",
        "recent",
        "old",
        "first",
        "yesterday's",
        "today's",
    ]
)
_EN_RESEARCH = re.compile(r"\bresearch(?:es)?\b", re.I)
_WORDS_BEFORE = re.compile(r"(?:([\w']+)\s+)?([\w']+)\s+$")
# the person asks for a new one: "neue Recherche", "research ... again", "do a research",
# "schreib mir den Bericht über ...", "update my research"
_NEW = re.compile(
    r"\bneue[nmrs]?\s+(?:\w+\s+)?recherche|\bnew\s+(?:\w+\s+)?research|\bnochmal\s+recherch"
    r"|\brecherchier\w*\s+(?:\w+\s+)?(?:neu|erneut|nochmal|noch\s+einmal)\b"
    r"|\bresearch\b[^.?!]{0,60}\bagain\b|\bfrom\s+scratch\b|\bvon\s+vorne\b"
    r"|\b(?:schreib|erstell|verfass|mach|start)\w*\s+(?:\w+\s+){0,2}?(?:eine?n?|die|den)\s+"
    r"(?:\w+\s+)?(?:recherche|bericht)"
    r"|\b(?:write|create|draft|prepare|make|do|start|run|begin)\s+(?:me\s+|us\s+)?(?:an?|the)\s+"
    r"(?:\w+\s+)?(?:research|report)\b"
    r"|\b(?:redo|update|refresh)\s+(?:\w+\s+)?(?:research|report)|\b(?:aktualisier|wiederhol|erneuer)\w*",
    re.I,
)


def _verbs_out(text: str) -> str:
    """The text with the verb "research" blanked out, so only the noun can refer back."""

    def keep(match: re.Match[str]) -> str:
        # two words back are enough: a window keeps a long message linear
        before = _WORDS_BEFORE.search(text, max(0, match.start() - 60), match.start())
        words = [w.casefold() for w in (before.groups() if before else ()) if w]
        noun = any(w in _NOUN_BEFORE for w in words)
        return match.group(0) if noun else "_" * len(match.group(0))

    return _EN_RESEARCH.sub(keep, text)


# words of the question that say nothing about its topic
_STOP_WORDS = """
aber alle alles also auch auf aus bei bitte dann das dass dem den der des die dies diese
diesem dieser dir doch dort du ein eine einem einen einer eines er es etwas für gab gibt habe
haben hast hat hatte hier ich ihr ihre im in ist ja jetzt kann kannst können könntest mal man
mein meine meinem meinen meiner mich mir mit nach noch nur ob oder sein sich sie sind so über
um und uns unsere von vor war was welche wenn wer wie wir wird zu zum zur zwischen thema themen
ergebnis ergebnisse zusammen zusammenfassen zusammenfassung fasse fass zeig zeige sag sage
erkläre erklär nochmal kurz gestartet gemacht angefangen vorhin vorher früher neulich gestern
letzte letzten schon bereits recherche recherchen bericht berichte berichts
a about all also an and any are as at be been before but by can could did do does earlier
for from give had has have how i in into is it its last me my of on or our please previous
previously research report reports result results show started summarize summary tell than
that the their them then there these this to topic was we what when which who will with would
you your already yesterday
"""
_STOP = frozenset(_STOP_WORDS.split())
_WORD = re.compile(r"[a-zäöüß0-9]+", re.I)
# how much of a word must match: "menüs" fits "menüunterstützung", "jellyfins" fits "jellyfin"
_STEM = 4
# a report fits when it shares this many topic words with the question (or all, when it has fewer)
MIN_SHARED = 2


@dataclass(frozen=True)
class Candidate:
    id: str
    title: str
    question: str
    created_at: datetime


def refers_back(text: str) -> bool:
    """Whether the message refers to an earlier research or report and does not ask for a new
    one."""
    return bool(text) and bool(_REFERS.search(_verbs_out(text))) and not _NEW.search(text)


def topic_words(text: str) -> list[str]:
    """The words of a text that name its topic (no function words, no words about the research
    itself), lower case, each once."""
    out: list[str] = []
    for w in _WORD.findall(text.casefold()):
        if len(w) >= 3 and w not in _STOP and not w.isdigit() and w not in out:
            out.append(w)
    return out


def _fits(word: str, words: Sequence[str]) -> bool:
    stem = word[:_STEM]
    return any(
        w.startswith(stem) or (len(w) >= _STEM and word.startswith(w[:_STEM])) for w in words
    )


def shared(question: str, report: Candidate) -> int:
    """How many topic words of the question the report's title or question names."""
    have = topic_words(f"{report.title} {report.question}")
    return sum(1 for w in topic_words(question) if _fits(w, have))


def best(question: str, reports: Sequence[Candidate]) -> Candidate | None:
    """The report the question refers to: the one that shares the most topic words (at least
    ``MIN_SHARED``, or all when the question names fewer), the newest on a tie; ``None`` when none
    fits."""
    wanted = topic_words(question)
    if not wanted:
        return None
    need = min(MIN_SHARED, len(wanted))
    scored = [(shared(question, r), r.created_at, r) for r in reports]
    fitting = [s for s in scored if s[0] >= need]
    if not fitting:
        return None
    return max(fitting, key=lambda s: (s[0], s[1]))[2]
