"""Does a message ask where something is, or how something is done, in Topcoat's own interface?

The GUI map answers these (``topcoat.guide``, :mod:`topcoat_hub.gui_map`). A small model that only
had the guide in the list of groups it could load never opened it: it looked at the person's sheets
and said there is no such button (live 2026-12-22). So the hub recognises the question itself, loads
the tool from the first step and names it in the task. Pure functions.
"""

import re

# a part of a page; "the tabs for Wonderwall" and "the button of the remote" are other things
_PART = (
    r"(?:kn[oö]pf\w*|button\w*|schaltfl[äa]che\w*|reiter|tabs?(?! (?:for|to|of|f[üu]r|von|zu)\b)|"
    r"men[üu]\w*|menus?|schalter|ansicht)"
)
_THING = (
    r"(?:sheets?|setlist\w*|akten?|ablagen?|nodes?|freigaben?|karten?|cards?|themes?|chats?|"
    r"ged[äa]chtnis\w*|memory|wiki|handbuch|handbook|bibliothek|library|"
    r"archiv\w*|archive|[üu]bergaben?|handovers?|approvals?|vorschl[äa]g\w*|proposals?|"
    r"stimmen?|voices?|personas?|(?:sprach|voice)[- ]?chats?|live-?gespr[äa]ch\w*)"
)
_DOES = (
    r"(?:benenne|nenne|l[öo]sche|verschiebe|[öo]ffne|best[äa]tige|schlie[ßs]+e|[äa]ndere|"
    r"stelle|schalte|lege|rename|delete|move|open|confirm|approve|close|change|switch|create)"
)
_FIND = r"(?:finde|sehe|find|see)"
_END = r"\s*(?:[?!.]|$)"  # "wo finde ich das Sheet Wonderwall?" asks for a sheet, not for a page
_SETTING = r"(?:einstellung\w*|settings?)(?! (?:files?|von|vom|of|from)\b)"
# the "where" of such a sentence asks for the place itself; "…, und wo steht der Refrain?" and
# "…, and where can I find the config file?" ask for something else
_PLACE = rf"(?:{_THING}|{_SETTING}|{_PART}|option|stelle|seite|punkt|right|place|page)\b"
_NO_OTHER = (
    r"(?!\s+(?:\w+\s+){0,2}?(?:"
    rf"(?:de[nr]|die|das|eine?n?|meine?n?)\s+(?!{_PLACE})(?-i:[A-ZÄÖÜ])"  # "das umstelle" is fine
    rf"|(?:the|my|an?)\s+(?!{_PLACE})\w))"
)
_WHERE = (
    r"\b(?:wo|wohin|where)(?:\s+(?:genau|exactly|(?:kann |finde |stelle |muss )?(?:ich|man)|"
    rf"(?:do|can) i)\b{_NO_OTHER}|\s*(?:[?!.]|$))"
)
_ASK = re.compile(
    rf"\bwo\b[^.?!]{{0,60}}\b{_PART}\b"
    rf"|\bwhere\b[^.?!]{{0,60}}\b{_PART}\b"
    rf"|\bwo {_DOES} (?:ich|man)\b[^.?!]{{0,60}}\b{_THING}\b"
    rf"|\bwo {_FIND} (?:ich|man)\b[^.?!]{{0,60}}\b{_THING}{_END}"
    rf"|\bwhere (?:do|can|could) (?:i|you) {_DOES}\b[^.?!]{{0,60}}\b{_THING}\b"
    rf"|\bwhere (?:do|can|could) (?:i|you) {_FIND}\b[^.?!]{{0,60}}\b{_THING}{_END}"
    rf"|\b(?:wie|how) (?:{_DOES} (?:ich|man)|(?:do|can) i (?:{_DOES}))\b"
    rf"[^.?!]{{0,60}}\b{_THING}\b"
    rf"|\b(?:wo|wie) kann (?:ich|man)\b[^.?!]{{0,60}}\b{_THING}\b[^.?!]{{0,30}}"
    r"\b(?:um|ver|be|ein|aus|an)?(?:benennen|l[öo]schen|schieben|[öo]ffnen|best[äa]tigen|"
    r"schlie[ßs]+en|[äa]ndern|stellen|schalten|legen|(?<=be)arbeiten|w[äa]hlen|wechseln|geben)\b"
    rf"|\bwo\b[^.?!]{{0,60}}\b(?:oberfl[äa]che|{_SETTING})\b"
    rf"|\bwhere (?:do i|can i|is|are)\b[^.?!]{{0,60}}\b(?:{_SETTING}|interface)\b"
    # said in one breath: "kann ich in den Einstellungen die Stimme wechseln, und wo genau?"
    rf"|\b{_SETTING}\b[^?!]{{0,100}}\b{_THING}\b[^?!]{{0,60}}{_WHERE}"
    rf"|\boption(?:en)?\b[^?!]{{0,60}}\b{_THING}\b[^?!]{{0,120}}{_WHERE}",
    re.I,
)
# the same words about something else: other programs and systems, code, data structures, a shop, a
# room. The question then goes its normal way; a missed one costs less than a wrong "I did not
# find it" about the person's own things
_SYSTEM = (
    r"(?:plex|jellyfin|windows|linux|ubuntu|debian|android|iphone|ios|macos|unraid|docker|"
    r"kubernetes|k8s|audacity|nginx|"
    r"vs ?code|excel|word|outlook|browser|firefox|chrome|spotify|whatsapp|grafana|"
    r"home ?assistant|router|fritz\w*|bios|uefi)"
)
_ELSEWHERE = re.compile(
    # "in Plex", "vom Router", "the Plex settings"; a name alone may stand in Topcoat's own pages
    # ("wo ist der Reiter Docker?")
    rf"\b(?:in|im|on|under|of|from|auf|unter|von|vom|bei)\s+(?:(?:the|a|my|dem|der|meine[mrn]?)\s+)?"
    rf"{_SYSTEM}\b"
    rf"|\b{_SYSTEM}[ -](?:settings?|einstellung\w*|men[üu]\w*|themes?|app)\b"
    r"|\b(?:code|quellcode|repo|repository|render\w*|linked list|tree|baum|cluster|in a graph|"
    r"leaks?|usage|auslastung|network|netzwerk\w*|tar|zip|"
    r"kaufe\w*|buy|bought|konzert\w*|concert\w*|ticket\w*|licht\w*|lampe\w*|lights?|"
    r"gespeichert|stored|singen|singing|gesang|klonen|cloning|clone)\b",
    re.I,
)
_TOPCOAT = re.compile(r"\btopcoat\b", re.I)
FOCUS = (
    "The person asks where something is or how it is done in Topcoat's own interface. Call "
    'topcoat.guide first, with the question as its input "question", and answer from it: the '
    "way through the interface, with the names as they stand on the screen in the person's "
    "language. What the other tools can or cannot do says nothing about the interface. If the "
    "guide does not name it, say that you did not find it, never that it does not exist."
)


# which nodes are up, which models are loaded: the hub holds the answer itself. As an order to
# Administration it took more than two minutes (live 2026-12-23, in a spoken talk too). The rule
# undoes an order, so the whole message must be this one question: "… offline? Wecke sie auf",
# "… online und wie voll sind sie?" and "… on Hugging Face" need more than this look.
# Node-RED and the Node Exporter are services, and "is node running?" may mean Node.js
_NODE = r"(?:nodes?(?:-(?!(?:red|exporter|js)\b)[\w-]+)?|knoten)"
_NODE_IS = (
    r"(?:online|offline|an|aus|on|off|verbunden|erreichbar|verf[üu]gbar|aktiv|laufen|l[äa]uft|"
    r"connected|reachable|available|active|running|up|down|pausiert|paused)"
)
_MODEL = r"(?:modelle?|models?)"
_MODEL_IS = r"(?:geladen|verf[üu]gbar|aktiv|laufen|l[äa]uft|loaded|available|active|running)"
_ONES = r"(?:alle|all|beide|both|of|von|my|the|die|der|das|ein|a|any|meine[nr]?)"
_SMALL = (
    r"(?:sind|ist|are|is|nicht|not|gerade|jetzt|aktuell|momentan|derzeit|zurzeit|im moment|"
    r"zur zeit|right now|now|currently|at the moment|noch|wieder|still|again|denn|alle|all|"
    r"(?:auf|on) node-[\w-]+)"
)


def _asked(what: str, state: str, whether: str) -> str:
    """Patterns of "which are …?" (``state``) and of "is it …?" (``whether``)."""
    small = rf"(?:\s+{_SMALL})"
    which = rf"{what}{small}{{0,5}}\s+{state}{small}{{0,3}}"
    is_it = rf"{what}{small}{{0,5}}\s+{whether}{small}{{0,3}}"
    return (
        rf"(?:welche[rs]?|wie ?viele|which|what|how many)\s+(?:{_ONES}\s+){{0,3}}{which}"
        rf"|(?:sind|ist|are|is)\s+(?:{_SMALL}\s+){{0,2}}(?!node\s)(?:{_ONES}\s+){{0,3}}{is_it}"
    )


# how a person starts to say it, in a spoken talk too. No "ja", "ok" or "bitte" of its own: after
# "Soll ich sie wecken?" that is a yes, and the look would drop it
_LEAD = (
    r"(?:hey|hallo|hi|topcoat|[äa]hm?|hm+|um|uh|und|also|and|so|wei(?:ß|ss)t du|do you know|"
    r"sag mal|(?:bitte |please )?(?:(?:sag|zeig) mir|tell me|show me)(?: bitte| please)?|"
    r"kannst du mir(?: bitte)? sagen|(?:can|could) you(?: please)? tell me)"
)
# "is the model available?" goes on about any model (a phone, a car): only "loaded" is ours there
# a short tail about the form of the answer is still the one question: "… Nenne nur die Namen."
# (live 2026-12-26: without it the question became an order that ran for four minutes)
_SHAPE = (
    r"(?:(?:(?:bitte|please)\s+)?(?:(?:nenne?|sag|gib|zeig|name|list|give|tell)"
    r"(?:\s+(?:mir|me))?(?:\s+(?:bitte|please))?\s+)?(?:(?:nur|just|only)\s+)?"
    r"(?:(?:die|ihre|deren|the|their)\s+)?(?:namen|names)"
    r"|(?:und|and)\s+(?:wie\s+hei(?:ß|ss)en\s+(?:sie|die)|welche|which(?:\s+ones)?|"
    r"what\s+are\s+(?:they\s+called|their\s+names)))"
)
_STATE = re.compile(
    rf"\W*(?:{_LEAD}\W+){{0,4}}(?:{_asked(_NODE, _NODE_IS, _NODE_IS)}"
    rf"|{_asked(_MODEL, _MODEL_IS, '(?:geladen|loaded)')})"
    rf"(?:\W+{_SHAPE})?(?:\W+(?:bitte|please))?\W*",
    re.I,
)
STATE_FOCUS = (
    "The person asks what is up or loaded right now. The hub knows it itself: call topcoat.state "
    'once with "what" set to "nodes" and answer from "all_machines" ("state", "loaded", '
    '"models" for what a machine could load). '
    "Name the machines or models asked for, short; no other tool is needed. Without "
    '"all_machines" in the result you see only the connected servers whose tools the person may '
    "use: name those, and say that an admin sees the other machines and the loaded models. "
    "If the conversation before was about another kind of model (a phone, a car), answer about "
    "that instead."
)


def asks_state(text: str) -> bool:
    """Whether a message asks which nodes are up or which models are loaded now, and only that."""
    return bool(_STATE.fullmatch(text or ""))


# a command at the start of a sentence, or after a comma: "Prüfe die Backups, und wo kann ich die
# Stimme ändern?". "Schau mal, wo ich …" and "und lösche ich …" are the question itself
_LOOK_FOR = (
    r"(?:schau|sieh|guck|such|find|pr[üu]f|look|check)e?"
    r"(?:\s+(?:mal|bitte|nach|raus|heraus|up|out|please)){0,3}\s*,?\s*(?:wo|where|(?:wie|how)\s+(?:ich|man|i|to))\b"
)
_ORDER = re.compile(
    r"(?:^|[.!?;:\n]|,)\s{0,5}(?:(?:und|dann|danach|bitte|and|then|please|hey|hallo|hi|topcoat)\b"
    rf"[ ,]{{0,3}}){{0,3}}(?!{_LOOK_FOR})"
    r"(?:(?:schau|sieh|guck|(?:[üu]ber)?pr[üu]f|kontrollier|untersuch|analysier|such|find|lies|fass|"
    r"vergleich|ermittle|miss|recherchier|weck|start|stopp|lad|installier|aktualisier|r[äa]um|mach|"
    r"schalt|stell|leg|l[öo]sch|entfern|[äa]nder|benenn|verschieb|erstell|schreib|trag|setz|"
    r"f[üu]g|transponier)(?:e|t)?"
    r"|check|look|find|search|read|compare|research|investigate|examine|summari[sz]e|wake|start|"
    r"stop|restart|load|install|update|make|turn|tidy|clean|delete|remove|rename|move|create|"
    r"write|set|add|change)\b(?!\s+(?:ich|man|i)\b)",
    re.I,
)


def only_asks_gui(text: str) -> bool:
    """Whether a message asks about the interface and orders nothing beside it: the look that
    answers the question only reads, so an order in the same message must not end in it."""
    return asks_gui(text) and not _ORDER.search(text or "")


def asks_gui(text: str) -> bool:
    said = text or ""
    if _ELSEWHERE.search(said) and not _TOPCOAT.search(said):
        return False
    return bool(_ASK.search(said))
