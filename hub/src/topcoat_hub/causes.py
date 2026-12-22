"""A cause nobody saw is a guess, and it must say so (live 2026-12-22).

"The PC was loud because the audio interface …": the check had listed the audio devices, nothing it
read said a word about noise. A small model joins what the person asked about with whatever a tool
returned, and writes the link down as a fact. That two things stand in the results proves no link
between them, and whether a result *means* it cannot be settled without a model. What can be
settled by reading is the reverse, and that is what this module does. A stated cause is a guess when

- the cause itself stands in nothing that was read, or
- the symptom it explains is one a result would show (noise, heat, a crash, slowness …) and no
  result shows anything of that kind.

Such a sentence is marked in place, never cut: it may still be right. A sentence that says itself
that it guesses, advice, and a cause the person named themselves are left alone. German answers
stand on English logs, so both sides are also compared by topic ("Speicher" and "OOMKilled")."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from topcoat_hub import answer_sentences

MARK = {"de": "*Vermutung, nicht geprüft:* ", "en": "*A guess, not checked:* "}
MAX_SENTENCE = 600
MAX_MARKED = 5

# (pattern, which side of the match is the cause: "after" or "before")
_LINKS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r",?\s*\b(?:because(?: of)?|due to|owing to|caused by|triggered by)\b", re.I),
        "after",
    ),
    (
        re.compile(r",?\s*\b(?:weil|aufgrund|wegen|infolge)\b|,\s+(?:da|denn)\b|^Da\b", re.I),
        "after",
    ),
    (
        # "liegt am selben Ort", "am Montag", "an drei Orten" say where and when
        re.compile(
            r"\b(?:lag|liegt|lagen|liegen) (?:\w+ ){0,3}?(?:an|am|daran)\b"
            r"(?! (?:\w+ )?(?:ort|orten|stellen?|platz)\b| \w*tag\b| \d)",
            re.I,
        ),
        "after",
    ),
    (
        re.compile(
            r"\b(?:durch|von|vom)\b(?=[^.!?]{0,120}\b(?:verursacht|ausgelöst|hervorgerufen)\b)"
            r"|\b(?:ist|sind|war|waren|geht|gehen|ging) auf\b"
            r"(?=[^.!?]{0,120}\b(?:zurückzuführen|zurück)\b)"
            r"|\b(?:das|dies|es|that|this|it) (?:kommt|kam|comes|came) (?:vom|von|from)\b"
            r"|\b(?:stems?|stemmed) from\b|\bthe result of\b"
            r"|\b(?:dafür|daran) (?:schuld|verantwortlich) (?:ist|war|sind|waren)\b"
            r"|\b(?:schuld|verantwortlich) (?:dafür|daran) (?:ist|war|sind|waren)\b",
            re.I,
        ),
        "after",
    ),
    (
        re.compile(
            r"\b(?:(?:haupt)?(?:ursache|grund)|auslöser|schuld)\b[^.!?:]{0,60}?(?:\b(?:ist|war|sind|waren)\b|:)"
            r"|\b(?:cause|reason|culprit)\b[^.!?:]{0,60}?(?:\b(?:is|was|were|are)\b|:)",
            re.I,
        ),
        "after",
    ),
    (
        re.compile(
            r"\b(?:caused|triggered|led to|resulted in|deshalb|deswegen|dadurch|daher|"
            r"that is why|that's why|therefore|as a result|führten? (?:dazu|zu[mr]?))\b"
            r"|\bhat(?:te)?\b(?=[^.!?]{0,120}\b(?:verursacht|ausgelöst)\b)"
            r"|\bverursachten?\b|\blösten?\b(?=[^.!?]{0,120}\baus\b)"
            r"|\b(?:ist|war|sind|waren) (?:daran |dafür )?(?:schuld|verantwortlich)\b(?=\W*$)"
            r"|\b(?:is|was|are|were) (?:to blame|responsible for (?:this|that|the (?:\w+ )?"
            r"(?:noise|heat|crash|freeze|slowdown|outage|failure|problem|error|restart)))\b",
            re.I,
        ),
        "before",
    ),
]  # fmt: skip
_NOUN = re.compile(r"ursache|(?<!auf)grund\b|auslöser|schuld|(?<!be)cause\b|reason|culprit", re.I)
# the sentence says itself that it is no finding, or is advice, an offer or about the answer itself
_NOT_STATED = re.compile(
    r"\b(?:vermut\w*|wahrscheinlich\w*|möglicherweise|eventuell|vielleicht|womöglich|wohl|"
    r"könnten?|dürften?|müssten?|annahme|unklar|unbekannt|falls|wenn|ob|"
    r"sollte\w*|empfehl\w*|nicht (?:\w+ )?(?:ersichtlich|erkennbar|feststell\w*|herausfind\w*|"
    r"geprüft|belegt|bekannt|sicher|eindeutig|klar|zu sehen)|"
    r"zeig\w* (?:[^,.:;]{0,60} )?(?:nicht|keine?)|"
    r"cannot|can't|(?:do|does|did)(?: not|n't) (?:show|say|tell|reveal|explain|name)|"
    r"keine? (?:hinweis|beleg|ursache|grund)\w*|"
    r"probabl[ey]|likely|possibl[ey]|perhaps|maybe|might|may|could|would|should|sonst|ansonsten|otherwise|assum\w*|"
    r"presumabl[ey]|suspect\w*|unclear|unknown|if|whether|recommend\w*|guess\w*|"
    r"not (?:visible|determined|found|identified|recorded|"
    r"checked|verified|clear|known|shown|proven)|no (?:cause|evidence|sign|reason))\b",
    re.I,
)
# "I could not check that because …", "Restart it, because …": about the answer, not the thing. The
# words before a colon or "that" are another clause: "I checked: it was loud because …"
_ABOUT_ME = re.compile(r"\b(?:ich|i|i'm|i've|kann|können|can)\b", re.I)
_CLAUSE = re.compile(r"[:;]|,?\s\b(?:dass|that)\b")
_ASIDE = re.compile(r",\s*(?:wie|as|ich|i)\b[^,]*$", re.I)
# that something is absent stands in no result by its name: there only the symptom is held against
# what was read
_ABSENT = re.compile(
    r"\b(?:kein\w*|ohne|fehl(?:t|te|en|ten|ende\w*)|no|without|missing|lacks?)\b", re.I
)
_STOP_WORDS = """
aber alle auch auf aus bei beim damit dann dass dein deine deinem deinen deiner denn der des dem
den die das dies diese diesem diesen dieser dieses dort durch eine einem einen einer eines etwas
gerade gestern habe haben hatte hatten heute hier immer jetzt kein keine mehr mein meine mit
nach nicht noch nur oder ohne sehr sein seine sich sind stark über und unter viel viele vom von
vor war waren weil wieder wird wurde wurden zeit zu zum zur zwischen about after again all also
and any are because been before being both but does during each from had has have into its
itself just more most much not now off only other over same some such than that the their them
then there these they this those through too under until very was were what when where which
while with your problem ursache grund cause reason computer rechner server system pc device
gerät geräte dienst service läuft lief running run ran
"""
_STOP = frozenset(_STOP_WORDS.split())
_WORD = re.compile(r"[^\W_][\w.@-]{2,}")

# what both languages call the same thing
_TOPICS = [
    re.compile(p, re.I)
    for p in (
        r"speicher|\bram\b|memory|\boom|\bheap\b|\bswap",
        r"festplatte|platte\b|datenträger|\bdis[kc]s?\b|\bdrive|\bssd|\bhdd|nvme|filesystem|"
        r"dateisystem|speicherplatz|no space|\bvoll\b|\bfull\b",
        r"netzwerk|\bnetz\b|network|verbindung|connection|erreichbar|refused|\blan\b|wlan|wi-?fi|unreachable",
        r"treiber|driver|nvlddmkm|\.sys\b",
        r"grafik|\bgpu|graphics|nvidia|\bcuda|\bvram|display|bildschirm|monitor",
        r"\baudio|\bsound|\bton\b|soundkarte|speaker|mikrofon|microphone",
        r"energie|strom\b|stromversorgung|netzteil|power|\bpsu\b|spannung|voltage",
        r"aktualisier|\bupdate|upgrade|\bpatch",
        r"zertifikat|certificate|\btls\b|\bssl\b|x509",
        r"berechtigung|rechte\b|permission|denied|forbidden|zugriff verweigert|\b403\b",
        r"konfiguration|einstellung|config|setting",
        r"datenbank|database|\bsql|postgres|sqlite|\bdb\b",
        r"sicherung|backup|snapshot",
        r"passwort|anmeldung|password|credential|\bauth|\blogin|\b401\b",
        r"lüfter|\bfans?\b|\brpm\b|kühlung|cooling",
        r"temperatur|hitze|heiß|überhitz|temp\b|temperature|thermal|overheat|°c",
        r"zeitüberschreitung|time-?out|timed out|deadline exceeded",
        r"neustart|neu gestartet|\brestart|\breboot|heruntergefahren|shut ?down|abgeschaltet|"
        r"ausgeschaltet|power(?:ed)?[ -]?off",
        r"namensauflösung|\bdns\b|resolve|no such host",
        r"zeitplan|geplant|aufgabenplan|schedul|\bcron|\btimer",
        r"last\b|auslastung|\bload|\bcpu\b|prozessor|utili[sz]ation|usage",
        r"ruhezustand|standby|energiespar|\bsleep|hibernat|suspend",
        r"gelöscht|entfernt|deleted|removed|missing|fehlt|not found|no such file",
        r"untertitel|subtitle",
        r"beschädigt|defekt|corrupt|damaged|bad sector|i/o error",
        r"virenscan|virenschutz|defender|antivirus|malware",
        r"spiel\b|\bgame",
    )
]
# a symptom, and what a result that shows it would hold
_SYMPTOMS = [
    (re.compile(symptom, re.I), re.compile(shown, re.I))
    for symptom, shown in (
        (
            # "laut" is also "according to" ("laut Log"): only as what something is
            r"\blaut(?=\s*(?:[,.!?)]|$|und\b|war|wurde|wird|ist|sind|geworden|gewesen))|"
            r"\blaut(?:e[rnsm]?|er|stark)\b|\blärm|geräusch|dröhn|brumm|\bloud|\bnois[ey]",
            r"lüfter|\bfan(?:s|_|\b)|\brpm\b|lautst|\blaut\b|geräusch|\bnoise|\bloud|\bpwm\b|"
            r"cooling|kühl",
        ),
        (
            r"\bheiß|überhitz|\bhot\b|overheat",
            r"temp|°\s?c|celsius|thermal|overheat|\bheiß|überhitz|throttl",
        ),
        (
            r"abgestürzt|absturz|abstürz|stürzte? |crash|bluescreen|blue screen",
            r"absturz|abgestürzt|crash|bugcheck|blue ?screen|kernel-power|unexpected|unerwartet|"
            r"\bdump|fault|fatal|panic|exit|killed|terminat|restart|reboot|neu ?start|\boom|"
            r"\b41\b|\b6008\b|\bwhea|exception",
        ),
        (
            r"\blangsam|\bträge|\bruckel|\bslow|sluggish|\blaggy|stutter",
            r"langsam|slow|latenc|time-?out|timed out|\bload|\bcpu|iowait|memory|speicher|\bram\b|"
            r"%|queue|busy|throttl|\d\s?m?s\b|bandwidth|retr[iy]|usage|auslastung",
        ),
        (
            r"eingefroren|\bhängt\b|\bhing\b|\bfr[eo]ez|\bfroze|\bhung\b",
            r"\bhang|\bhung|fr[eo]ez|froze|eingefroren|watchdog|time-?out|not respond|"
            r"reagiert nicht|stall|blocked|deadlock",
        ),
        (
            r"aufgewacht|aufgeweckt|\bwoke\b|\bwakes?\b",
            r"\bwake|\bwoke|aufgewacht|aufgeweckt|power|sleep|standby|resum",
        ),
        (
            r"stromverbrauch|power (?:use|usage|draw|consumption)",
            r"\bwatt|\d\s?w\b|power|strom",
        ),
    )
]
_MACHINE = re.compile(
    r"\b(?:pcs?|servern?|servers|rechner\w*|computer\w*|laptop\w*|notebook\w*|nas|router\w*|container\w*|"
    r"heimserver\w*|homeserver\w*|drucker\w*|printers?|vms?|nodes?|docker|plex|windows|linux|unraid|"
    r"dienste?|services?|backups?|updates?|festplatten?|platten?|dis[ck]s?|drives?|gpus?|cpus?|"
    r"grafikkarten?|lüfter|fans?|netzwerk|network|wlan|wi-?fi|internet|vpn|\w+-(?:pc|server|nas))\b",
    re.I,
)
# the person asks why, about a thing of their own
_WHY = re.compile(
    r"\b(?:warum|wieso|weshalb|weswegen|woran|wodurch|ursache|grund|why|how come|"
    r"what(?: has| is|'s)? (?:caus|ma[dk])\w*|cause|reason)\b",
    re.I,
)
_OWN = re.compile(
    r"\b(?:mein\w*|unser\w*|my|our|(?:der|die|das|den|the) (?:pc|server|rechner|computer|laptop|"
    r"nas|router|container|heimserver|homeserver|drucker|printer)|gestern|vorhin|heute|"
    r"letzte nacht|last night|yesterday|today|earlier|this morning)\b",
    re.I,
)


@dataclass(frozen=True)
class Sources:
    """What a cause may rest on: what was read, and what the person said. ``asked``: their
    question, which says what "it" is in "it was the audio interface"."""

    read: str
    # sentences that name a cause and may be repeated: the person's, and the checked findings
    stated: tuple[str, ...] = ()
    told: str = ""  # what was made of what was read: names a cause, shows no symptom
    asked: str = ""

    @cached_property
    def topics(self) -> list[re.Pattern[str]]:
        return [t for t in _TOPICS if t.search(self.read) or t.search(self.told)]

    @cached_property
    def unseen(self) -> list[re.Pattern[str]]:
        """The symptoms of which no result shows anything."""
        return [symptom for symptom, shown in _SYMPTOMS if not shown.search(self.read)]


def known(
    read: Sequence[str],
    person: Sequence[str] = (),
    asked: str = "",
    told: Sequence[str] = (),
    findings: Sequence[str] = (),
) -> Sources:
    """The sources without what was only guessed before: a guess is no evidence for the next
    answer. What the person asks ("is it my mods?") is no statement either."""
    marks = tuple(m.strip() for m in MARK.values())

    def sentences(texts: Sequence[str]) -> list[str]:
        parts = (
            s for t in texts for line in t.split("\n")
            for s in answer_sentences.SENTENCE_END.split(line)
        )  # fmt: skip
        return [s for s in parts if s.strip() and not any(m in s for m in marks)]

    said = [s for s in sentences(person) if not s.rstrip().endswith("?") and not _WHY.search(s)]
    stated = sentences(findings)
    return Sources(
        "\n".join(sentences(read)).casefold(),
        tuple(s.casefold() for s in [*said, *(f for f in stated if sides(f) is not None)]),
        "\n".join(sentences(told)).casefold(),
        asked,
    )


def _of_the_thing(effect: str, cause: str) -> tuple[str, str] | None:
    """Both sides, None when the sentence is about the assistant or the person's next step."""
    cause = _ASIDE.sub("", cause)
    if _ABOUT_ME.search(_CLAUSE.split(effect)[-1]) or _ABOUT_ME.search(cause):
        return None
    return effect, cause


def sides(sentence: str) -> tuple[str, str] | None:
    """(what is explained, the cause it names) of a sentence that states a cause, else None."""
    if len(sentence) > MAX_SENTENCE or sentence.rstrip().endswith("?"):
        return None
    if _NOT_STATED.search(sentence):
        return None
    for pattern, side in _LINKS:
        m = pattern.search(sentence)
        if m is None:
            continue
        before, after = sentence[: m.start()], sentence[m.end() :]
        if side == "before":
            return _of_the_thing(after, before)
        # "the cause of the noise was …": what is explained stands in the link itself
        if _NOUN.search(m[0]):
            return _of_the_thing(sentence[: m.end()], after)
        if not re.search(r"\w", before):  # "Because the disk was full, the backup failed."
            cause, _, effect = after.partition(",")
            return _of_the_thing(effect, cause)
        return _of_the_thing(before, after)
    return None


def _terms(side: str) -> list[str]:
    words = (w.strip(".-").casefold() for w in _WORD.findall(side))
    return [w for w in words if w not in _STOP and (len(w) > 3 or any(c.isdigit() for c in w))]


def _stem(word: str) -> str:
    """Long enough to mean the word, short enough for its other forms."""
    return word if any(c.isdigit() for c in word) else word[: max(4, min(len(word) - 2, 9))]


def _in(side: str, text: str, topics: Sequence[re.Pattern[str]]) -> bool:
    return any(_stem(w) in text for w in _terms(side)) or any(t.search(side) for t in topics)


def _said(effect: str, cause: str, stated: Sequence[str]) -> bool:
    """One sentence of the person, or one checked finding, names both sides."""
    for text in stated:
        topics = [t for t in _TOPICS if t.search(text)]
        if _in(cause, text, topics) and (not _terms(effect) or _in(effect, text, topics)):
            return True
    return False


def guessed(sentence: str, sources: Sources, cites: bool = False) -> bool:
    """The sentence states a cause that nothing read shows. ``cites``: it names its result, so
    a cause this module cannot find there by its words may only be put in other words."""
    found = sides(sentence)
    if found is None:
        return False
    effect, cause = found
    if not _terms(cause) and not any(t.search(cause) for t in _TOPICS):
        return False  # "because of that"
    if _said(effect, cause, sources.stated):
        return False
    about = effect if _terms(effect) else f"{effect} {sources.asked}"
    if any(symptom.search(about) for symptom in sources.unseen):
        return True
    return (
        not cites
        and not _ABSENT.search(cause)
        and not _in(cause, f"{sources.read}\n{sources.told}", sources.topics)
    )


def mark(
    answer: str, sources: Sources, language: str, cited: Sequence[str] = ()
) -> tuple[str, list[str]]:
    """The answer with each guessed cause marked as a guess, and those sentences. ``cited``: the
    sentences that name a result, as the person reads them."""
    prefix = MARK.get(language, MARK["en"])
    names = {" ".join(c.split()) for c in cited}
    found: list[str] = []

    def change(sentence: str) -> str:
        if not guessed(sentence, sources, " ".join(sentence.split()) in names):
            return sentence
        found.append(sentence)
        return prefix + sentence

    return answer_sentences.rewrite(answer, change), found[:MAX_MARKED]


def applies(application: str | None) -> bool:
    """Answers about the person's machines and what happened there. Research names its pages and
    has its own check (report_doc.py), Development explains code, Projekte plans."""
    return application in (None, "admin", "chat")


def asks_why(question: str, earlier: Sequence[str] = ()) -> str:
    """The question about the cause of something that happened to a thing of the person's, "" when
    it is none. Without a look only their machines count: "why does my cat purr" has an answer in
    general knowledge. "And what was the cause?" asks on about one of their ``earlier`` messages."""
    if not _WHY.search(question):
        return ""

    def own(text: str) -> bool:
        return bool(_OWN.search(text) and _MACHINE.search(text))

    if own(question):
        return question
    before = next((e for e in reversed(earlier) if _WHY.search(e) and own(e)), "")
    return f"{before}\n{question}" if before else ""


def check_diagnosis(
    diagnosis: dict[str, Any], results: Sequence[str], asked: str, language: str
) -> None:
    """The same for what a check hands over, in place: a finding whose cause no result shows is an
    assumption, and the summary marks it. The answer and an order's report are written from this,
    so a guess that passes here as "live" is a fact from then on."""
    sources = known(results, [asked], asked)
    guesses = 0
    for finding in diagnosis.get("findings") or []:
        if finding.get("tag") in ("live", "doc") and guessed(
            str(finding.get("claim") or ""), sources, bool(finding.get("quote"))
        ):
            finding["tag"], finding["downgraded"] = "assumption", True
            guesses += 1
    # a page of the web names causes in words of its own
    web = any(f.get("tag") == "web" for f in diagnosis.get("findings") or [])
    summary = str(diagnosis.get("summary") or "")
    if not web:
        diagnosis["summary"], _ = mark(summary, sources, language)
    if guesses:
        diagnosis["notes"].append(
            f"{guesses} claim(s) named a cause that no result shows and became assumptions"
        )
