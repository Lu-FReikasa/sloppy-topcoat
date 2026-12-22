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
    r"ausgeführt|abgeschlossen|erledigt|gestartet|neugestartet|vorgenommen|importiert|aufgenommen|"
    r"eingerichtet|veröffentlicht)"
)
_EN = (
    r"(?:created|saved|stored|changed|deleted|removed|added|inserted|updated|adjusted|corrected|"
    r"edited|replaced|transposed|renamed|moved(?! on\b)|set(?! (?:out|up|aside))|released|applied|"
    r"completed|carried out|executed|restarted|started|fixed|imported|published)"
)
# the assistant (or the employee) says it did it: this can only be about its own work
_BY_ME = [
    re.compile(rf"\b(?:(?:ich|wir) haben?|(?:habe|hab|haben) (?:ich|wir))\b{_SPAN}\b{_DE}\b", re.I),
    re.compile(rf"^\W*(?:habe|hab)\b{_SPAN}\b{_DE}\b", re.I),  # "Habe das Lied angelegt."
    re.compile(
        rf"\b(?:i|we)(?:'ve|\u2019ve| have)?(?: just| now| also| already| successfully"
        rf"| went ahead and)* "
        rf"(?:{_EN}|made (?:\w+ ){{0,3}}changes?)\b{_SPAN}(?=[.!?;:,]|$)",
        re.I,
    ),
    # a sentence that is nothing but the report: "Erledigt.", "It's done!", "Saved: capo 3"
    re.compile(
        r"^\W{0,4}(?:(?:ja|yes|ok|okay)\W{1,2})?(?:erledigt|fertig|gespeichert|all done|all set|"
        r"done|saved|it(?:['\u2019]s| is) (?:all )?done)\b\W{0,3}(?=[.!:,]|$)",
        re.I,
    ),
    re.compile(r"^\W{0,4}(?:angelegt|erstellt|created|added)\b\W{0,2}:", re.I),
]
# the same without a subject, as an employee ends its work: "Three lines removed.", "Created the …"
_BARE = [
    re.compile(rf"^[^.!?,;:\n]{{2,80}}\b(?:{_DE}|{_EN})[.!]?$", re.I),
    # "Added Clean fans to the project.", "Task added to the project."
    re.compile(
        r"^(?:[^.!?,;:\n]{2,80} )?(?:added|saved|moved) (?:[^.!?,;:\n]{1,80} )?(?:to|in|into) "
        r"(?:the|your) [^.!?,;:\n]{1,60}[.!]?$",
        re.I,
    ),
    re.compile(
        r"^(?:successfully )?(?:created|saved|changed|deleted|removed|added|inserted|updated|"
        r"adjusted|corrected|edited|replaced|transposed|renamed|moved) "
        r"(?:the|a|an|your|all|both|\d+|[\"“'`])"
        rf"{_SPAN}(?=[.!?;:,]|$)",
        re.I,
    ),
]
# what is: true of an earlier change as well as of this one
_IS_DONE = [
    re.compile(rf"\b(?:wurden?|ist|sind)\b{_SPAN}\b{_DE}\b", re.I),
    re.compile(
        rf"(?:\b(?:was|were|has been|have been|is|are)\b|\w['\u2019]s\b(?: been\b)?)"
        rf"{_SPAN}\b{_EN}\b",
        re.I,
    ),
    re.compile(r"\bchanges? (?:was|were|has been|have been) (?:now |all )?made\b", re.I),
    re.compile(r"\b(?:steht|stehen|liegt|liegen) (?:jetzt|nun|ab sofort)\b[^.!?;:\n]{0,80}", re.I),
    re.compile(r"\b(?:is|are) now (?:in|on|part of)\b[^.!?;:\n]{0,80}", re.I),
    # the answer to "is it in there now?"
    re.compile(
        r"^\W*(?:ja|yes)\b[^.!?;:\n]{0,80}?(?:\b(?:ist|sind|liegt|steht|is|are)\b|['\u2019]s\b)"
        r"[^.!?;:\n]{0,40}\b(?:in (?:deine[mnr]?|der|dem|your|the)|drin|da|dabei|"
        r"vorhanden|there)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:ist|sind) (?:jetzt |nun )?drin\b|\bfindest du (?:es |sie )?(?:jetzt|nun)\b", re.I
    ),
    re.compile(r"\b(?:existiert jetzt|exists? now|now exists?)\b", re.I),
]
# a finite verb makes "… wird gespeichert" or "how it is saved" no bare report
_FINITE = re.compile(
    r"\b(?:ist|sind|war|waren|wird|werden|wurden?|hat|haben|habe|kann|können|soll|sollen|muss|"
    r"müssen|bleib\w*|is|are|was|were|be|been|has|have|had|will|can|could|should|must|gets?|"
    r"how|wie|to|zu)\b",
    re.I,
)
_TO_THE = re.compile(r"\bto (?=(?:the|your)\b)", re.I)  # "added to the project" names a place
# within the claim itself: it speaks of the card, of something written in the chat, or says no
_OTHER_THING = re.compile(
    r"karte\b|karten\b|vorschl[aä]g|entwurf|entwürfe|änderungssatz|\blisten?\b|übersicht|"
    r"überblick|zusammenfassung|tabelle|analyse|vorbereitet|bestätig|"
    r"\bantwort|\baussage|\bfrage\b|\banswer\b|\bstatement\b|\bconfirm|"
    r"\bcards?\b|proposal|\bdrafts?\b|"
    r"change ?set|\blist\b|overview|summary|\btable\b|analysis|prepared|"
    r"\b(?:nicht|nichts|kein\w*|noch nie|not|nothing|none|never|no)\b|n't\b|n\u2019t\b",
    re.I,
)
# a list is written in the chat, but something else is put on it or taken off it
_LISTS = re.compile(r"\blisten?\b|\blist\b|tabelle|\btable\b", re.I)
_ON_A_LIST = re.compile(
    r"\b(?:hinzugefügt|eingetragen|umbenannt|gelöscht|entfernt|aufgenommen|"
    r"added|removed|deleted|renamed|moved)\b",
    re.I,
)
# a title may hold any word ("If I Fell"), and an offer at the end takes nothing back
_TITLE = re.compile(r"„[^“”\"\n]{1,120}[“”\"]|“[^”\n]{1,120}”|\"[^\"\n]{1,120}\"")
_OFFER = re.compile(
    r"\s*[,;\u2013\u2014-]\s*(?:(?:und|and|aber|but) )?(?:let me know|sag\w* |"
    r"gib (?:mir )?bescheid|"
    r"wenn du (?:willst|möchtest|magst|noch)|falls du|if you(?: want| need| like|'d like)|"
    r"möchtest du|willst du|soll ich|would you like|do you want|shall i|should i)\b.*$",
    re.I,
)
# what a card inside the hub can be about; "the backup is stored on the NAS" is none of it
_HUB_THING = re.compile(
    r"\b(?:lied\w*|song\w*|sheets?|strophe\w*|refrain\w*|akkorde?\w*|zeilen?|vers\w*|chorus|chords?|"
    r"lines?|aufgaben?|unteraufgabe\w*|projekte?\w*|tasks?|subtasks?|projects?|akten?|notiz\w*|notes?|"
    r"seiten?|pages?|artikel|articles?|wiki|handbuch|wissensbasis|knowledge base|eintrag|einträge|"
    r"entry|entries|ordner|folders?|änderung\w*|changes?|anpassung\w*)\b",
    re.I,
)
_PRONOUN = re.compile(
    r"\b(?:es|sie|das|alles|it|they|that|this|everything|all of it) (?:ist|sind|wurden?|"
    r"is|are|was|were|has|have)\b|\b(?:it|that|everything)['\u2019]s\b"
    r"|\b(?:ist|sind|wurden?) (?:es|sie|das|alles)\b|^\W*(?:ja|yes)\W+(?:ist|sind|wurde|is|are)\b",
    re.I,
)
# anywhere in the sentence: it tells what will be, or asks
_CONDITION = re.compile(
    r"\b(?:sobald|wenn|falls|nachdem|erst|solange|soll ich|möchtest du|willst du|kann ich|"
    r"nach (?:deinem|dem|einem) klick|nach (?:deiner|der) (?:bestätigung|freigabe)|"
    r"mit (?:deinem|einem) klick|once|when|if|until|unless|"
    r"after (?:you|your)|after (?:the )?(?:confirmation|click|approval)|"
    r"shall i|should i|would you|do you want)\b"
    r"|^\W*(?:bestätige|klick\w*|confirm|click|approve)\b"
    r"|^\W*(?:how|wie (?!gewünscht|besprochen|gesagt|du ))",
    re.I,
)
# told of the past: a date, a time, an author, "already"
_HISTORY = re.compile(
    r"\b(?:am \d|um \d|vor \w+ (?:sekund|minut|stund|tag|woche|monat|jahr)\w*|seit|bereits|schon|"
    r"damals|früher|zuvor|ursprünglich|gestern|heute|zuletzt|already|earlier|previously|"
    r"originally|yesterday|today|since|ago|last|at \d|on \d|(?:19|20)\d\d|von [A-ZÄÖÜ]\w+|"
    r"by [A-Z]\w+)\b"
)

MAX_SENTENCE = 600
SURE, OPEN = "sure", "open"


def _found(patterns: list[re.Pattern[str]], sentence: str) -> bool:
    for m in filter(None, (p.search(sentence) for p in patterns)):
        # with what stands before the verb in its clause: "the card is created", "nothing was saved"
        start = max(sentence.rfind(c, 0, m.start()) for c in ",;:") + 1
        clause = sentence[start : m.end()]
        if _ON_A_LIST.search(clause):
            clause = _LISTS.sub("", clause)
        if not _OTHER_THING.search(clause):
            return True
    return False


def claimed(sentence: str) -> str:
    """``sure``: the sentence says the assistant just did it; ``open``: it says that something is
    done, by whom and when stays open; "" for neither."""
    sentence = sentence[:MAX_SENTENCE]  # a "sentence" without an end is a dump, not a report
    sentence = _OFFER.sub("", _TITLE.sub("„“", sentence.replace("**", "")))
    if sentence.rstrip().endswith("?") or _CONDITION.search(sentence):
        return ""
    if _found(_BY_ME, sentence):
        return SURE
    if _found(_BARE, sentence) and not _FINITE.search(_TO_THE.sub(" ", sentence)):
        return SURE
    return OPEN if _found(_IS_DONE, sentence) else ""


def _about_the_card(sentence: str, own: bool, asked: str) -> bool:
    """The thing that "is saved" is one a card in the hub can hold. "It" is what was asked about."""
    if _HUB_THING.search(sentence):
        return True
    return bool(_PRONOUN.search(sentence)) and (own or bool(_HUB_THING.search(asked)))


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
    asked: str = "",
) -> tuple[str, bool]:
    """``text`` as it may stand while ``waiting`` cards wait, and whether a sentence in it still
    says that something is done (then :func:`still_waits` belongs under it).
    ``own``: the text reports the work that made the cards. ``only``: nothing else can be meant
    by "it is saved" (no change of the conversation was made, no card is about a machine).
    ``asked``: the person's message, which says what "it" is."""
    if waiting <= 0:
        return text, False
    told = left = False

    def change(sentence: str) -> str | None:
        nonlocal told, left
        how = claimed(sentence)
        if not how:
            return sentence
        named = only and not _HISTORY.search(sentence) and _about_the_card(sentence, own, asked)
        if not (named or (how == SURE and (own or only))):
            left = True
            return sentence
        colon = sentence.rstrip().endswith(":")
        if told and not colon:
            return None
        told = True
        return _instead(language, waiting, colon)

    out = answer_sentences.rewrite(text, change)
    return out, left and not told
