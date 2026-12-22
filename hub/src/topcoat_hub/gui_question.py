"""Does a message ask where something is, or how something is done, in Topcoat's own interface?

The GUI map answers these (``topcoat.guide``, :mod:`topcoat_hub.gui_map`). A small model that only
had the guide in the list of groups it could load never opened it: it looked at the person's sheets
and said there is no such button (live 2026-12-22). So the hub recognises the question itself, loads
the tool from the first step and names it in the task. Pure functions.
"""

import re

_PART = (
    r"(?:kn[oö]pf\w*|button\w*|schaltfl[äa]che\w*|reiter|tabs?|men[üu]\w*|schalter|ansicht|menus?)"
)
_THING = (
    r"(?:sheets?|setlist\w*|akten?|ablagen?|nodes?|freigaben?|karten?|cards?|themes?|chats?|"
    r"ged[äa]chtnis\w*|memory|wiki|bibliothek|library|archiv\w*|archive|[üu]bergaben?|"
    r"handovers?|approvals?|vorschl[äa]g\w*|proposals?)"
)
_DOES = (
    r"(?:benenne|nenne|l[öo]sche|verschiebe|[öo]ffne|best[äa]tige|schlie[ßs]+e|[äa]ndere|"
    r"stelle|schalte|rename|delete|move|open|confirm|approve|close|change|switch)"
)
_ASK = re.compile(
    rf"\bwo\b[^.?!]{{0,60}}\b{_PART}\b"
    rf"|\bwhere\b[^.?!]{{0,60}}\b{_PART}\b"
    rf"|\bwo \w+ (?:ich|man)\b[^.?!]{{0,60}}\b{_THING}\b"
    rf"|\bwhere (?:do|can|could) (?:i|you)\b[^.?!]{{0,60}}\b{_THING}\b"
    rf"|\b(?:wie|how) (?:{_DOES} (?:ich|man)|(?:do|can) i (?:{_DOES}))\b"
    rf"[^.?!]{{0,60}}\b{_THING}\b"
    r"|\bwo\b[^.?!]{0,60}\b(?:oberfl[äa]che|einstellung\w*)\b"
    r"|\bwhere (?:do i|can i|is|are)\b[^.?!]{0,60}\b(?:settings?|interface)\b",
    re.I,
)
FOCUS = (
    "The person asks where something is or how it is done in Topcoat's own interface. Call "
    'topcoat.guide first, with the question as its input "question", and answer from it: the '
    "way through the interface, with the names as they stand on the screen in the person's "
    "language. What the other tools can or cannot do says nothing about the interface. If the "
    "guide does not name it, say that you did not find it, never that it does not exist."
)


def asks_gui(text: str) -> bool:
    return bool(_ASK.search(text or ""))
