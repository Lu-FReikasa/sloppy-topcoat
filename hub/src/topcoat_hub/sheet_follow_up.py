"""The wider cases of the scope for sheet changes (D150, 2026-12-22): the person goes on with the
sheet they just named ("and now capo 3"), or has the employee Sheets do it ("let Sheets ...").

Both are decided by word rules over the person's own message and by what the hub stored about the
chat, never by what a model says. A follow-up names no sheet, so it counts only when each word of
it is one these rules know (an unknown word may be the title of another song) and the chat leaves
exactly one sheet possible (:func:`only_sheet`). What does not fit keeps its card."""

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import sheet_proposals, sheet_scope
from topcoat_hub.models import (
    AgentEvidence,
    AgentProposal,
    AgentTask,
    Conversation,
    Message,
    Order,
    ProjectNode,
    SheetRow,
)

SHEETS = "sheets"  # the employee
RECENT = 20  # the messages before the follow-up that may name a sheet
MAX_FOLLOW_UP = 200  # "and now capo 3" is short; a long text is a request of its own

# --- "let Sheets ..." -------------------------------------------------------------------------

# Matches "Lass Sheets in X ... setzen", "Sag Sheets, es soll ...", "Ask Sheets to ..."; only at
# the start of the message. The rest must then be a request in its own right.
_TO_SHEETS = re.compile(
    r"^\s*(?:(?:bitte|please|hey|hallo|hi|ok|okay|clipper)\b[\s,:!]*)*"
    r"(?:lass(?:e)?\s+(?:bitte\s+)?(?:mal\s+)?sheets\b"
    r"|sag(?:e)?\s+(?:bitte\s+)?sheets,?\s+(?:es|dass\s+es)\s+soll(?:e)?\b"
    r"|gib\s+(?:bitte\s+)?sheets\s+den\s+auftrag,?"
    r"|sheets\s+soll\b"
    r"|(?P<en>(?:let|have)\s+sheets\b|(?:ask|tell|get)\s+sheets\s+to\b))[\s,:]+",
    re.I,
)


def spoken_to_the_chat(message: str) -> str:
    """The message with "let Sheets ..." read as a request to the chat; any other as it is. So is
    a question about Sheets ("Sheets soll ...?", "Have Sheets set ...?"): "could you ...?" may end
    with that sign, these may not."""
    found = _TO_SHEETS.match(message)
    if found is None or re.match(r"[^.!?\n]*\?", message[found.end() :]):
        return message
    return ("could you " if found["en"] else "kannst du ") + message[found.end() :]


# --- a spoken yes ------------------------------------------------------------------------------

# the live voice's words for "go ahead" (voice_agent._YES and _YES_FILL; a test holds them
# together). They stand here because what they decide is part of the scope (D104)
YES = frozenset(
    [
        "ja",
        "jo",
        "jap",
        "jep",
        "jawohl",
        "gern",
        "gerne",
        "klar",
        "genau",
        "okay",
        "ok",
        "yes",
        "yeah",
        "yep",
        "sure",
        "mach",
        "macht",
        "mache",
        "tu",
        "tut",
        "tue",
        "los",
        "ahead",
    ]
)
YES_FILL = frozenset(
    [
        "bitte",
        "please",
        "das",
        "es",
        "mal",
        "doch",
        "dann",
        "schon",
        "sehr",
        "natürlich",
        "auf",
        "jeden",
        "fall",
        "do",
        "it",
        "that",
        "go",
        "then",
        "of",
        "course",
        "thanks",
        "danke",
        "und",
        "and",
        "sicher",
        "nach",
        "schau",
        "check",
    ]
)
MAX_YES_WORDS = 6


def ends_in_yes(text: str) -> bool:
    """Whether an utterance ends with a yes to go ahead ("... okay", "... mach das bitte"). The
    dialogue joins such a yes to the request it means (``voice_dialogue._read``), and what is only
    agreed to by voice confirms nothing (D15, D83). A "please" at the end is no yes."""
    for word in reversed(re.findall(r"\w+", text.lower())[-MAX_YES_WORDS:]):
        if word in YES:
            return True
        if word not in YES_FILL:
            return False
    return False


# --- "and now capo 3" --------------------------------------------------------------------------

_LEAD = re.compile(
    r"^(?:(?:und|and|jetzt|nun|now|dann|then|noch|also|auch|bitte|please|ok|okay)\b[\s,:!]*)+", re.I
)
# the sheet the talk is about; it then stands where its title would
_IT = re.compile(
    r"\bim\s+(?:sheet|song|lied)\b"
    r"|\b(?:(?:das|dem|den|dieses|diesem|the|this|that)\s+)?(?:sheet|song|lied)\b"
    r"|\b(?:es|it)\b",
    re.I,
)
_NUMBER = (
    r"(?:\d{1,2}|null|eins?|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|zero|one|"
    r"two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
)
_SHORT = re.compile(
    # "capo 3", "den Kapo auf 3", "capo off"
    rf"^(?:(?:den|the)\s+)?[ck]apo\s+(?:(?:auf|to|at|on)\s+)?(?:{_NUMBER}|weg|raus|off)$"
    # "zwei Halbtöne höher", "one semitone down"
    rf"|^(?:um\s+)?(?:{_NUMBER}|einen?|a)\s+(?:halbt[oö]ne?|ganzt[oö]ne?|semitones?|"
    r"(?:half|whole)\s+(?:steps?|tones?))\s+"
    r"(?:höher|tiefer|hoch|runter|nach\s+(?:oben|unten)|up|down|higher|lower)$",
    re.I,
)
_CHORD = re.compile(
    r"(?<![\w#])[A-H](?:#|b|is|es)?(?:m|maj|min|dim|sus|aug|add)?\d{0,2}(?:/[A-H][#b]?)?(?![\w#])"
)
# the words a follow-up may hold besides the ones that name what changes (sheet_scope._NAMES_KIND)
_KNOWN = re.compile(
    rf"{_NUMBER}|§|¤|"
    r"und|and|jetzt|nun|now|dann|then|noch|also|auch|bitte|please|ok|okay|danke|thanks|thank|"
    r"super|gut|good|great|perfekt|perfect|mal|"
    r"d(?:er|ie|as|en|em|es)|the|an?|eine?[nmrs]?|diese[rnms]?|this|that|"
    r"auf|to|at|on|in|im|um|by|von|vom|from|aus|am|of|for|durch|mit|with|into|vor|nach|before|"
    r"after|hinter|zum?|"
    r"(?:kannst|könntest|würdest|magst)|du|can|could|would|will|you|"
    r"(?:erst|zweit|dritt|viert|fünft|letzt|vorletzt|nächst)e[nrms]?|first|second|third|fourth|"
    r"fifth|last|next|"
    r"oben|unten|up|down|hoch|runter|weg|raus|heraus|out|off|away|ein|kürzer|shorter|"
    r"(?:änder|setz|mach|stell|transponier|entfern|lösch|streich|ersetz|korrigier|verschieb|füg|"
    r"schreib|tausch|kürz|ergänz|heb)(?:e|en|st|t)?|nimm|nehmen|setzt|"
    r"change|set|make|put|move|transpose|remove|delete|cut|drop|replace|fix|correct|add|write|"
    r"swap|shorten|insert|raise|lower|take",
    re.I,
)
# "in „Rosanna“": a quoted passage that stands where a title does
_QUOTED_PLACE = re.compile(
    r"\b(?:bei|in|im|of|from|von|aus|for|für|on|auf|sheet|song|lied|§)\s+"
    r"(?:(?:the|dem|der|das)\s+)?¤",
    re.I,
)

# "the second one", "im nächsten Song", "der letzte": which of several, so maybe another sheet
_WHICH = re.compile(
    r"(?:erst|zweit|dritt|viert|fünft|letzt|vorletzt|nächst)e[nrms]?|first|second|third|fourth|"
    r"fifth|last|next",
    re.I,
)
# "not Hold the Line", "Hold the Line and the other one": naming the sheet settles nothing then
_NOT_ONLY = re.compile(
    r"\b(?:nicht|kein\w*|statt|anstatt|außer|ander(?:e|en|er|es|em)|not|instead|except|other|"
    r"another)\b",
    re.I,
)


def _counts_sheets(words: list[str]) -> bool:
    """Whether an ordinal among ``words`` counts something else than a part of the text ("the first
    three lines"): what it counts may be the sheets of a setlist."""
    for i, word in enumerate(words):
        if not _WHICH.fullmatch(word):
            continue
        rest = (w for w in words[i + 1 :] if not re.fullmatch(_NUMBER, w, re.I))
        what = next((w for w in rest if not _WHICH.fullmatch(w)), "")
        if what == "¤" or not sheet_scope.NAMES_KIND["replace"].fullmatch(what):
            return True
    return False


def _main_title(title: str) -> str:
    """The title as people say it: "Africa" for "Africa (Live)" and "Africa - Toto"."""
    return re.split(r"\s*[(\[/:]|\s+[-\u2013\u2014]\s+", title.strip(), maxsplit=1)[0]


def follow_up_kinds(message: str) -> frozenset[str]:
    """The kinds of edits a message that names no sheet plainly asks for; none when it is no such
    request. A bare "yes" or "do it" names no kind, so it never counts."""
    text = message.strip().replace("\u2019", "'")
    if not text or len(text) > MAX_FOLLOW_UP or "§" in text or "¤" in text:
        return frozenset()
    text = sheet_scope.without_quotes(text)
    if _QUOTED_PLACE.search(text) or sheet_scope.deletes_a_sheet(text):
        return frozenset()
    text = _IT.sub(lambda m: "im §" if m[0].lower().startswith("im ") else "§", text)
    words = re.findall(r"[^\W_]+|§|¤", _CHORD.sub(" ", text))
    if any(not _known(w) for w in words) or _counts_sheets(words):
        return frozenset()
    return sheet_scope.kinds_of(text, _asks)


def _known(word: str) -> bool:
    return bool(_KNOWN.fullmatch(word)) or any(
        named.fullmatch(word) for named in sheet_scope.NAMES_KIND.values()
    )


def _asks(part: str) -> bool:
    """One sentence of a follow-up: a request, or the short form of one ("and now capo 3")."""
    bare = _LEAD.sub("", part.strip())
    short = bare.rstrip(".! ").removesuffix("bitte").removesuffix("please").rstrip(" ,")
    return bool(_SHORT.match(short)) or sheet_scope.is_request(bare)


# --- which sheet ---------------------------------------------------------------------------------


async def order_runs(
    db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID, since: Any
) -> list[uuid.UUID]:
    """The runs of the orders to Sheets this chat handed on since then, the ones a retry replaced
    included: they carry no conversation of their own."""
    rows = await db.execute(
        select(ProjectNode.task_id, ProjectNode.stats)
        .join(Order, Order.message_id == ProjectNode.id)
        .where(
            Order.user_id == user_id,
            Order.conversation_id == conversation_id,
            Order.target == SHEETS,
            Order.created_at >= since,
        )
    )
    found: list[uuid.UUID] = []
    for task_id, stats in rows.all():
        tried = (stats or {}).get("retried") or {}
        for one in [task_id, tried.get("auto"), *(tried.get("manual") or [])]:
            if one:
                found.append(uuid.UUID(str(one)))
    return found


async def only_sheet(
    db: AsyncSession, user_id: uuid.UUID, chat: Conversation, message: Message, sheet: SheetRow
) -> None:
    """Whether the chat before ``message`` leaves ``sheet`` as the only one it can mean. The person
    named it themselves; no other of their sheets was named by anybody, read or changed there; and
    their message right before was about it. Raises :class:`sheet_scope.NotCovered`."""
    recent = list(
        await db.scalars(
            select(Message)
            .where(
                Message.user_id == user_id,
                Message.conversation_id == chat.id,
                Message.id < message.id,
            )
            .order_by(Message.id.desc())
            .limit(RECENT)
        )
    )
    said = [m for m in recent if m.role == "user" and m.kind == "say"]
    if not any(sheet_scope.names(m.content, sheet.title) for m in said):
        raise sheet_scope.NotCovered("the person's message names no sheet, nor did one before it")
    others = (
        await db.execute(
            select(SheetRow.id, SheetRow.title).where(
                SheetRow.user_id == user_id,
                SheetRow.deleted_at.is_(None),
                SheetRow.id != sheet.id,
            )
        )
    ).all()
    talk = "\n".join(m.content for m in recent)
    place = {str(v).lower() for v in ((chat.context or {}).get("props") or {}).values()}
    if any(
        str(i) in place
        or sheet_scope.names(talk, title)
        or sheet_scope.names(talk, _main_title(title))
        for i, title in others
    ):
        raise sheet_scope.NotCovered("the chat is about more than one sheet")
    runs = await db.scalars(
        select(AgentTask.id).where(
            AgentTask.user_id == user_id,
            AgentTask.conversation_id == chat.id,
            AgentTask.created_at >= recent[-1].created_at,
        )
    )
    tasks = [*runs, *await order_runs(db, user_id, chat.id, recent[-1].created_at)]
    touched = await _touched(db, user_id, tasks)
    if any(which != str(sheet.id) for which, _ in touched):
        raise sheet_scope.NotCovered("the chat is about more than one sheet")
    before = said[0]
    if _NOT_ONLY.search(before.content):
        raise sheet_scope.NotCovered("the person's message before does not settle on one sheet")
    if not sheet_scope.names(before.content, sheet.title) and not any(
        before.created_at <= at <= message.created_at for _, at in touched
    ):
        raise sheet_scope.NotCovered("the person's message before was about something else")


async def _touched(
    db: AsyncSession, user_id: uuid.UUID, tasks: list[uuid.UUID]
) -> list[tuple[str, Any]]:
    """The sheets these runs read or proposed to change: (the sheet's id, when)."""
    from topcoat_hub.sheet_tools import READ_CAPABILITY  # imports tools.py

    read = await db.execute(
        select(AgentEvidence.source, AgentEvidence.created_at).where(
            AgentEvidence.user_id == user_id, AgentEvidence.task_id.in_(tasks)
        )
    )
    changed = await db.execute(
        select(AgentProposal.input, AgentProposal.created_at).where(
            AgentProposal.user_id == user_id,
            AgentProposal.task_id.in_(tasks),
            AgentProposal.kind == sheet_proposals.SHEET_EDIT,
        )
    )
    found = [
        ((source.get("input") or {}).get("id"), at)
        for source, at in read.all()
        if source.get("capability") == READ_CAPABILITY
    ]
    found += [(given.get("id"), at) for given, at in changed.all()]
    return [(str(which or "").lower(), at) for which, at in found]
