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
    r"ged[äa]chtnis\w*|memory|wiki|bibliothek|library|archiv\w*|archive|[üu]bergaben?|"
    r"handovers?|approvals?|vorschl[äa]g\w*|proposals?)"
)
_DOES = (
    r"(?:benenne|nenne|l[öo]sche|verschiebe|[öo]ffne|best[äa]tige|schlie[ßs]+e|[äa]ndere|"
    r"stelle|schalte|lege|rename|delete|move|open|confirm|approve|close|change|switch|create)"
)
_FIND = r"(?:finde|sehe|find|see)"
_END = r"\s*(?:[?!.]|$)"  # "wo finde ich das Sheet Wonderwall?" asks for a sheet, not for a page
_SETTING = r"(?:einstellung\w*|settings?)(?! (?:files?|von|vom|of|from)\b)"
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
    r"schlie[ßs]+en|[äa]ndern|stellen|schalten|legen)\b"
    rf"|\bwo\b[^.?!]{{0,60}}\b(?:oberfl[äa]che|{_SETTING})\b"
    rf"|\bwhere (?:do i|can i|is|are)\b[^.?!]{{0,60}}\b(?:{_SETTING}|interface)\b",
    re.I,
)
# the same words about something else: other programs and systems, code, data structures, a shop, a
# room. The question then goes its normal way; a missed one costs less than a wrong "I did not
# find it" about the person's own things
_SYSTEM = (
    r"(?:plex|jellyfin|windows|linux|ubuntu|debian|android|iphone|ios|macos|unraid|docker|"
    r"kubernetes|k8s|vs ?code|excel|word|outlook|browser|firefox|chrome|spotify|whatsapp|grafana|"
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
    r"gespeichert|stored)\b",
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
# Administration it took more than two minutes (live 2026-12-23, in a spoken talk too)
_WHAT = r"(?:nodes?|knoten|modelle?n?|models?)"
_IS = (
    r"(?:online|offline|verbunden|erreichbar|verf[üu]gbar|geladen|aktiv|laufen|l[äa]uft|"
    r"connected|reachable|available|loaded|active|running|up|down)"
)
_STATE = re.compile(
    rf"\b(?:welche[rs]?|wie ?viele|which|what|how many)\s+(?:\w+\s+)?"
    rf"{_WHAT}\b[^.?!]{{0,40}}\b{_IS}\b"
    rf"|\b(?:sind|ist|are|is)\s+(?:gerade\s+|jetzt\s+)?(?:(?:alle|all|meine|my|the|die|ein|a)\s+)*"
    rf"{_WHAT}\b[^.?!]{{0,30}}\b{_IS}\b",
    re.I,
)
# a reason, a past or a wish needs more than a look at the present state
_MORE = re.compile(
    r"\b(?:warum|wieso|weshalb|why|gestern|yesterday|letzte\w*|last|seit|since|war|waren|was|were|"
    r"soll\w*|should|empf\w+|recommend\w*|besser|better|best\w*|passen|fit)\b",
    re.I,
)
STATE_FOCUS = (
    "The person asks what is up or loaded right now. The hub knows it itself: call topcoat.state "
    'once with "what" set to "nodes" and answer from "all_machines" ("state", "loaded models"). '
    "Name the machines or models asked for, short; no other tool is needed."
)


def asks_state(text: str) -> bool:
    """Whether a message asks which nodes are up or which models are loaded now."""
    said = text or ""
    if _MORE.search(said) or (_ELSEWHERE.search(said) and not _TOPCOAT.search(said)):
        return False
    return bool(_STATE.search(said))


def asks_gui(text: str) -> bool:
    said = text or ""
    if _ELSEWHERE.search(said) and not _TOPCOAT.search(said):
        return False
    return bool(_ASK.search(said))
