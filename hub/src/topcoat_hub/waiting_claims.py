"""An answer that says "created" while the change waits on a card (live 2026-12-22).

``claims.py`` writes the true state under such an answer. A person who reads the first sentence
only has read the wrong one, so here the sentence itself goes: the hub's own words stand in its
place ("Prepared, not done yet: …"). That is done only where the record leaves no doubt: a card
waits, and the sentence tells of an action just taken. A sentence that may speak of something else
(an earlier change of the conversation, the state of a machine, "already") keeps its words, and
the hub adds what still waits.

The patterns read the end of the action, not a topic: "I created a list for you", "the card is
created", "once you click, the song is saved" and "nothing is saved yet" are no claims."""

import re

from topcoat_hub import answer_sentences

# up to the verb: a dot inside "3.1.1" ends nothing, a clause of its own ("I saw that …") does
_SPAN = (
    r"(?:(?!,\s+(?:dass|das|die|der|den|was|ob|welche\w*|wann|that|which|who|what)\b)[^.!?;:\n]"
    r"|(?<=\w)\.(?=\w)){0,140}?"
)
_DE = (
    r"(?:angelegt|erstellt|gespeichert|abgespeichert|geändert|gelöscht|entfernt|ergänzt|eingefügt|"
    r"hinzugefügt|eingetragen|übernommen|aktualisiert|angepasst|korrigiert|bearbeitet|ersetzt|"
    r"überarbeitet|transponiert|umbenannt|verschoben|gesetzt|freigegeben|umgesetzt|durchgeführt|"
    r"ausgeführt|abgeschlossen|erledigt|gestartet|neugestartet)"
)
_EN = (
    r"(?:created|saved|stored|changed|deleted|removed|added|inserted|updated|adjusted|corrected|"
    r"edited|replaced|transposed|renamed|moved|set(?! (?:out|up|aside))|released|applied|"
    r"completed|carried out|executed|restarted|started|fixed)"
)
# the assistant (or the employee) says it did it: this can only be about its own work
_BY_ME = [
    re.compile(rf"\b(?:(?:ich|wir) haben?|(?:habe|hab|haben) (?:ich|wir))\b{_SPAN}\b{_DE}\b", re.I),
    re.compile(
        rf"\b(?:i|we)(?:'ve|\u2019ve| have)?(?: just| now| also| already| successfully)* {_EN}\b"
        rf"{_SPAN}(?=[.!?;:,]|$)",
        re.I,
    ),
    # a sentence that is nothing but the report: "Erledigt.", "Done!", "Saved: capo 3"
    re.compile(r"^\W{0,4}(?:erledigt|gespeichert|all done|done|saved)\b\W{0,3}(?=[.!:,]|$)", re.I),
]
# the same without a subject, as an employee ends its work: "Three lines removed.", "Created the …"
_BARE = [
    re.compile(rf"^[^.!?,;:\n]{{2,80}}\b(?:{_DE}|{_EN})[.!]?$", re.I),
    re.compile(
        r"^(?:created|saved|changed|deleted|removed|added|inserted|updated|adjusted|corrected|"
        r"edited|replaced|transposed|renamed|moved) (?:the|a|an|your|all|both|\d+|[\"“'`])"
        rf"{_SPAN}(?=[.!?;:,]|$)",
        re.I,
    ),
]
# what is: true of an earlier change as well as of this one
_IS_DONE = [
    re.compile(rf"\b(?:wurden?|ist|sind)\b{_SPAN}\b{_DE}\b", re.I),
    re.compile(
        rf"\b(?:was|were|has been|have been|is|are)\b(?: just| now| already| successfully)*"
        rf"{_SPAN}\b{_EN}\b",
        re.I,
    ),
    re.compile(r"\b(?:steht|stehen|liegt|liegen) (?:jetzt|nun|ab sofort)\b[^.!?;:\n]{0,80}", re.I),
    re.compile(r"\b(?:is|are) now (?:in|on|part of)\b[^.!?;:\n]{0,80}", re.I),
]
# a finite verb makes "… wird gespeichert" or "how it is saved" no bare report
_FINITE = re.compile(
    r"\b(?:ist|sind|war|waren|wird|werden|wurden?|hat|haben|habe|kann|können|soll|sollen|muss|"
    r"müssen|bleib\w*|is|are|was|were|be|been|has|have|had|will|can|could|should|must|gets?|"
    r"how|wie|to|zu)\b",
    re.I,
)
# within the claim itself: it speaks of the card, of something written in the chat, or says no
_OTHER_THING = re.compile(
    r"karte\b|karten\b|vorschl[aä]g|entwurf|entwürfe|änderungssatz|\blisten?\b|übersicht|"
    r"überblick|zusammenfassung|tabelle|analyse|vorbereitet|\bcards?\b|proposal|\bdrafts?\b|"
    r"change ?set|\blist\b|overview|summary|\btable\b|analysis|prepared|"
    r"\b(?:nicht|nichts|kein\w*|noch nie|not|nothing|none|never|no)\b|n't\b|n\u2019t\b",
    re.I,
)
# anywhere in the sentence: it tells what will be, or asks
_CONDITION = re.compile(
    r"\b(?:sobald|wenn|falls|nachdem|erst|solange|soll ich|möchtest du|willst du|kann ich|"
    r"nach (?:deinem|dem|einem) klick|mit (?:deinem|einem) klick|once|when|if|until|unless|"
    r"after (?:you|your)|shall i|should i|would you|do you want)\b"
    r"|^\W*(?:how|wie (?!gewünscht|besprochen|gesagt|du ))",
    re.I,
)
# told of the past: a date, a time, an author, "already"
_HISTORY = re.compile(
    r"\b(?:am \d|um \d|vor \w+ (?:sekund|minut|stund|tag|woche|monat|jahr)\w*|seit|bereits|schon|"
    r"damals|früher|zuvor|ursprünglich|gestern|heute|zuletzt|already|earlier|previously|"
    r"originally|yesterday|today|since|ago|last|at \d|on \d|in (?:19|20)\d\d|von [A-ZÄÖÜ]\w+|"
    r"by [A-Z]\w+)\b"
)

MAX_SENTENCE = 600
SURE, OPEN = "sure", "open"


def _found(patterns: list[re.Pattern[str]], sentence: str) -> bool:
    for m in filter(None, (p.search(sentence) for p in patterns)):
        # with what stands before the verb in its clause: "the card is created", "nothing was saved"
        start = max(sentence.rfind(c, 0, m.start()) for c in ",;:") + 1
        if not _OTHER_THING.search(sentence[start : m.end()]):
            return True
    return False


def claimed(sentence: str) -> str:
    """``sure``: the sentence says the assistant just did it; ``open``: it says that something is
    done, by whom and when stays open; "" for neither."""
    sentence = sentence[:MAX_SENTENCE]  # a "sentence" without an end is a dump, not a report
    if sentence.rstrip().endswith("?") or _CONDITION.search(sentence):
        return ""
    if _found(_BY_ME, sentence):
        return SURE
    if _found(_BARE, sentence) and not _FINITE.search(sentence):
        return SURE
    return OPEN if _found(_IS_DONE, sentence) else ""


def _instead(language: str, waiting: int, colon: bool) -> str:
    one = waiting == 1
    if language == "de":
        what = "die Änderung wartet" if one else f"{waiting} Änderungen warten"
        where = "auf der Karte" if one else "auf den Karten"
        if colon:
            return f"Vorbereitet, aber noch nicht ausgeführt ({what} auf deinen Klick):"
        return f"Vorbereitet, aber noch nicht ausgeführt: {what} auf deinen Klick {where}."
    what = "the change waits" if one else f"{waiting} changes wait"
    if colon:
        return f"Prepared, not done yet ({what} for your click):"
    return f"Prepared, not done yet: {what} for your click on the card{'' if one else 's'}."


def still_waits(language: str, waiting: int) -> str:
    """The hub's line under an answer in which a claim kept its words."""
    one = waiting == 1
    if language == "de":
        what = "Eine Änderung wartet" if one else f"{waiting} Änderungen warten"
        until = "wird sie nicht" if one else "werden sie nicht"
        return f"\n\nHinweis des Hubs: {what} noch auf deinen Klick; bis dahin {until} ausgeführt."
    what = "One change still waits" if one else f"{waiting} changes still wait"
    return (
        f"\n\nNote from the hub: {what} for your click; until then "
        f"{'it is' if one else 'they are'} not made."
    )


def corrected(
    language: str,
    text: str,
    waiting: int,
    *,
    own: bool,
    only: bool,
) -> tuple[str, bool]:
    """``text`` as it may stand while ``waiting`` cards wait, and whether a sentence in it still
    says that something is done (then :func:`still_waits` belongs under it).
    ``own``: the text reports the work that made the cards. ``only``: nothing else can be meant
    by "it is saved" (no change of the conversation was made, no card is about a machine)."""
    if waiting <= 0:
        return text, False
    told = left = False

    def change(sentence: str) -> str | None:
        nonlocal told, left
        how = claimed(sentence)
        if not how:
            return sentence
        if not ((how == SURE and (own or only)) or (only and not _HISTORY.search(sentence))):
            left = True
            return sentence
        colon = sentence.rstrip().endswith(":")
        if told and not colon:
            return None
        told = True
        return _instead(language, waiting, colon)

    out = answer_sentences.rewrite(text, change)
    return out, left and not told
