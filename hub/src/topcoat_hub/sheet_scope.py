"""The standing scope for sheet changes (D150, in the sense of D83): the person's one click lets the
chat save a change to one of their sheets at once, for ``DAYS`` days, until they take it back.

Only a click makes a scope (``api/sheet_scope.py``, or the card of a ``sheet_scope`` proposal); an
agent may propose one and never creates, extends or widens it. A change under it is an ordinary
``sheet_edit`` proposal that the hub saves in one transaction with every check of :func:`save`: the
scope, whether the person asked for exactly this in their own message, the unchanged base, the
text, the version in the sheet's history and the count of the use. What does not pass stays the
card it is without a scope.
"""

import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import clock, screen_reads, sheet_proposals
from topcoat_hub.models import (
    AgentEvidence,
    AgentProposal,
    AgentStep,
    AgentTask,
    ChatImage,
    Conversation,
    Message,
    SheetRow,
    SheetScopeRow,
    User,
)
from topcoat_hub.sheets import chordpro
from topcoat_hub.sheets.store import By, SheetStore

DAYS = 30
SHEET_SCOPE = "sheet_scope"  # the proposal kind
CAPABILITY = "sheets.scope"  # the name the card and the model use
DOCUMENT_WINDOW = "page.document"  # its text stands in the prompt (conversation_context.block)
MAX_ASK = 600  # a longer message carries more than a request (pasted text)

DESCRIPTION = (
    "Propose that the person allows sheet changes without a click per change for 30 days. Only "
    "when they say that they do not want to confirm every sheet change; never on your own "
    "initiative. The input is empty. Nothing is allowed until the person clicks the card."
)
SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": False, "properties": {}}

_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "effect": "For 30 days, a change to one of your existing sheets is saved at once when you "
        "ask for it in your own chat message and name the sheet. Never covered: deleting a sheet, "
        "several sheets at once, a request that comes from a sheet, a web page or a timer. Those "
        "wait for your click as before.",
        "who_notices": "Only you: the chat shows each change with its diff and an undo.",
        "way_back": "Settings, Approvals: take it back at any time. Every change stays in the "
        "sheet's history and can be restored.",
    },
    "de": {
        "effect": "30 Tage lang wird eine Änderung an einem deiner vorhandenen Sheets sofort "
        "gespeichert, wenn du sie in deiner eigenen Chatnachricht verlangst und das Sheet nennst. "
        "Nie erfasst: ein Sheet löschen, mehrere Sheets auf einmal, ein Auftrag aus einem Sheet, "
        "einer Webseite oder von einem Timer. Das wartet wie bisher auf deinen Klick.",
        "who_notices": "Nur du: der Chat zeigt jede Änderung mit Diff und Rückgängig.",
        "way_back": "Einstellungen, Freigaben: jederzeit zurücknehmen. Jede Änderung steht im "
        "Verlauf des Sheets und lässt sich wiederherstellen.",
    },
}


class NotCovered(Exception):
    """The change is outside the scope: nothing is written, its card waits for the click."""


def offered(application: str | None) -> list[dict[str, Any]]:
    """The entry in the list of proposable actions: only in the chat, where the scope applies."""
    if application not in ("chat", None):
        return []
    return [
        {
            "node_id": "",
            "node": sheet_proposals.NODE,
            "capability": CAPABILITY,
            "kind": SHEET_SCOPE,
            "description": DESCRIPTION,
            "input_schema": SCHEMA,
        }
    ]


def texts(language: str | None) -> dict[str, str]:
    """The proposal card's fixed sentences: the whole scope, in the person's language."""
    return dict(_TEXTS["de" if language == "de" else "en"])


# --- the scope itself -----------------------------------------------------------------------------


def view(row: SheetScopeRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "created_at": row.created_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "uses": row.uses,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
    }


async def active(
    db: AsyncSession, user_id: uuid.UUID, *, lock: bool = False
) -> SheetScopeRow | None:
    """The person's scope in force. ``lock`` reads it afresh and holds it, so taking it back waits
    for a write under it, and a write after that finds none."""
    stmt = select(SheetScopeRow).where(
        SheetScopeRow.user_id == user_id,
        SheetScopeRow.revoked_at.is_(None),
        SheetScopeRow.expires_at > clock.hub_now(),
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row: SheetScopeRow | None = await db.scalar(stmt)
    return row


async def give(
    sm: async_sessionmaker[AsyncSession], user_id: uuid.UUID, proposal_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """The person's click: a new scope of ``DAYS`` days. It replaces the one before, so taking the
    shown one back leaves none in force. The caller has checked that it is the person."""
    async with sm() as db:
        # one click at a time: two would each end the scopes they see and leave two in force
        await db.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))
        now = clock.hub_now()
        await _end(db, user_id, now)
        row = SheetScopeRow(
            user_id=user_id,
            proposal_id=proposal_id,
            created_at=now,
            expires_at=now + timedelta(days=DAYS),
        )
        db.add(row)
        await db.flush()
        out = view(row)
        await db.commit()
        return out


async def revoke(sm: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> None:
    """Take the scope back; afterwards none is in force, also when there was none."""
    async with sm() as db:
        await _end(db, user_id, clock.hub_now())
        await db.commit()


async def _end(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> None:
    await db.execute(
        update(SheetScopeRow)
        .where(SheetScopeRow.user_id == user_id, SheetScopeRow.revoked_at.is_(None))
        .values(revoked_at=now)
    )


# --- what the person asked for ----------------------------------------------------------------

_THE_SHEET = " § "  # stands for the sheet's title in the message
_QUOTED = " ¤ "  # stands for a passage the person put in quotes: data, never the request
_QUOTES = re.compile(r"[„“”\"][^„“”\"\n]*[“”\"]|»[^»«\n]*«|«[^»«\n]*»")
_POLITE = re.compile(r"^(?:(?:bitte|please|hey|hallo|hi|ok|okay|und|and|mal)\b[\s,:!]*)+", re.I)
_COURTESY = re.compile(
    r"^(?:(?:bitte|please|danke|dankeschön|vielen|dank|thanks|thank|you|hey|hallo|hi|ok|okay|"
    r"super|perfekt|perfect|great|toll|gut|good|schön|nice|sehr|very|much)\b[\s,:]*)*$",
    re.I,
)
_NAMED_FIRST = re.compile(r"^(?:(?:bei|in|im|on|for|from|von|aus)\b[^§]{0,20})?§[\s,:]*", re.I)
_IMPERATIVE = re.compile(
    r"^(?:(?:änder|setz|mach|stell|transponier|entfern|lösch|streich|ersetz|korrigier|verschieb|"
    r"füg|schreib|tausch|kürz|ergänz|verbesser|räum|trag|benenn|reparier|heb)e?"
    r"|nimm(?=.*\b(?:he)?(?:raus|weg)\b)|take(?=.*\b(?:out|off|away)\b)|change|set|make|put|move|transpose|remove|delete|cut|drop|replace|fix|correct|"
    r"add|write|swap|rename|shorten|insert|raise|lower|clean|tidy|edit|update)\b"
    r"(?!\s+(?:ich|wir|man|i|we)\b)",  # "setze ich ...": a question or a story
    re.I,
)
_REQUEST = re.compile(
    r"^(?:kannst|könntest|würdest|magst)\s+du\b|^(?:can|could|would|will)\s+you\b"
    r"|^ich\s+(?:möchte|will),?\s+dass\s+du\b|^(?:i\s+(?:want|need|would\s+like)|i'd\s+like)\s+you\b",
    re.I,
)
_INFINITIVE = re.compile(
    r"\b(?:\w*(?:ändern|änderst|setzen|setzt|machen|machst|stellen|stellst|transponieren|"
    r"transponierst|entfernen|entfernst|löschen|löschst|streichen|streichst|ersetzen|"
    r"korrigieren|korrigierst|verschieben|verschiebst|fügen|fügst|"
    r"schreiben|schreibst|tauschen|tauschst|kürzen|ergänzen|ergänzt|verbessern|räumen|tragen|"
    r"benennen|reparieren|(?:raus|weg)nehmen)|change|set|make|put|move|transpose|remove|delete|cut|drop|"
    r"replace|fix|correct|add|"
    r"write|swap|rename|shorten|insert|raise|lower|take(?=.*\b(?:out|off|away)\b)|clean|tidy|"
    r"edit|update)\b",
    re.I,
)
# What the request must name, by the kind of edit it then covers. "Take a look at ...", "write a
# summary of ..." and "put ... on the setlist" are plain requests too, but for no change of the
# text: without this, a line in the sheet itself could say what is saved.
_NAMES_KIND = {
    "transpose": re.compile(
        r"\b(?:transpon\w*|transpos\w*|halbt[oö]n\w*|ganzt[oö]n\w*|semitones?|(?:half|whole)[\s-]+"
        r"(?:steps?|tones?)|ton|töne|tonart|key|höher|tiefer|higher|lower)\b",
        re.I,
    ),
    "capo": re.compile(r"\b(?:kapo\w*|capo)\b", re.I),
    "replace": re.compile(
        r"¤|\b(?:zeilen?|lines?|strophen?|verses?|refrains?|chorus(?:es)?|bridge|intro|outro|solo|"
        r"zwischenspiel|interlude|akkorde?n?|chords?|wort|wortes|wörtern?|words?|text|texte?s|"
        r"lyrics?|tippfehler\w*|schreibfehler\w*|typos?|spelling|title|titel|artist|interpret|"
        r"notiz|kommentar|comment|note|anfang|beginning|start|ende|end|ending|schluss|section|"
        r"teil|abschnitt|part|passage|stelle|tab|tempo|tuning|stimmung|rename|benenn\w*|"
        r"umbenennen)\b",
        re.I,
    ),
}
# a question about a change, a condition, a refusal, a second thought, something for another place
# than the sheet's text, or the wish to see it first is no request to save one; a word too many
# here only costs the click of today
_HELD_BACK = re.compile(
    r"\b(?:nicht|kein\w*|ohne|nie|niemals|nichts|not|never|without|don't|dont|doesn't|"
    r"was|welche\w*|wie|warum|wieso|wenn|ob|falls|sobald|außer|bevor|what|which|how|why|if|whether|"
    r"when|unless|once|until|bis|"
    r"zeig\w*|frag\w*|schlag\w*|vorschl\w*|entwurf|erklär\w*|show|ask|propose|suggest\w*|"
    r"proposal|draft|explain|tell|sag\w*|look|"
    r"aber|doch|lieber|vielleicht|eventuell|erst|später|morgen|but|maybe|perhaps|later|tomorrow|"
    r"warte|stopp?|lass\w*|wait|leave|keep|behalt\w*|vergiss|forget|undo|rückgängig|"
    r"bestätig\w*|confirm\w*|approv\w*|speicher\w*|sav(?:e|es|ed|ing)|"
    r"mir|uns|me|us|"
    r"\w*list\w*|\w*übersicht|chart|summar\w*|zusammenfass\w*|cop(?:y|ies)|kopie\w*|"
    r"druck\w*|print\w*|pdf|export\w*|player|papierkorb|trash|sammlung|bibliothek|library|"
    r"collection|"
    r"alle|allen|alles|ganze\w*|gesamt\w*|komplett\w*|jede\w*|beide\w*|all|every|everything|each|"
    r"both|entire|sheets|songs|lieder\w*)\b",
    re.I,
)
# "delete Hold the Line": the sheet itself, which no scope covers
_DELETE_SHEET = re.compile(
    r"\b(?:lösch\w*|entfern\w*|streich\w*|delete|remove|drop|cut)\s+(?:bitte\s+)?"
    r"(?:(?:das|den|die|the|my|mein\w*)\s+)?(?:(?:sheet|song|lied)\s+)?§(?!\s*'s\b)"
    r"|§\s*(?:bitte\s+)?(?:löschen|entfernen|streichen)\b"
    r"|\b(?:lösch\w*|entfern\w*|delete|remove|drop)\b.*\b(?:sheet|song|lied)\b(?!\s*§)",
    re.I,
)
# "add Hold the Line to the end of the set": the sheet as a whole goes somewhere. Only the pitch
# and the capo are said of a sheet that way ("raise Hold the Line by 2 semitones")
_WHOLE_SHEET = re.compile(
    r"\b(?:setz|mach|stell|verschieb|füg|tausch|trag|heb|schreib)e?\s+"
    r"(?:(?:das|den|die)\s+)?(?:(?:sheet|song|lied)\s+)?§"
    r"|\b(?:nimm|set|make|put|move|add|write|swap|insert|raise|lower|take)\s+"
    r"(?:(?:the|my)\s+)?(?:(?:sheet|song)\s+)?§(?!\s*'s\b)",
    re.I,
)
# "write down the chords": only a quoted passage says what is written into the sheet
_WRITE = re.compile(r"\b(?:schreib\w*|\w*schreiben|write)\b", re.I)


def _words(text: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())


def names(message: str, title: str) -> bool:
    """Whether the message holds the whole title, word by word, whatever its case and signs."""
    wanted = _words(title)
    return bool(wanted) and f" {wanted} " in f" {_words(message)} "


def _is_request(part: str) -> bool:
    """Whether one sentence of the message, with its closing sign, asks for a change."""
    asked = part.endswith("?")
    part = _POLITE.sub("", part.rstrip(".!? ").strip())
    part = _POLITE.sub("", _NAMED_FIRST.sub("", part))
    if _IMPERATIVE.search(part):
        return not asked
    return bool(_REQUEST.search(part) and _INFINITIVE.search(part))


def asked_kinds(message: str, title: str) -> frozenset[str]:
    """The kinds of edits (``sheets/edits.py``) the person's message plainly asks for on the sheet
    ``title``; none when it is no such request. The message is the request and nothing else: a
    sentence beside it may take it back or say whose words it is. Strict on purpose: what it
    misses waits for the click, what it takes too many is saved unseen."""
    text = message.strip().replace("\u2019", "'")
    if not text or len(text) > MAX_ASK or not names(text, title):
        return frozenset()
    signs = r"[\W_]+".join(re.escape(w) for w in _words(title).split())
    text = re.sub(rf"(?<!\w){signs}(?!\w)", _THE_SHEET, text, flags=re.I)
    text = re.sub(r"[\"'„“”»«]\s*§\s*[\"'„“”»«]", _THE_SHEET, text)
    text = _QUOTES.sub(_QUOTED, text)
    if "§" not in text or _HELD_BACK.search(text) or _DELETE_SHEET.search(text):
        return frozenset()
    parts = [p.strip() for p in re.findall(r"[^.!?\n]+[.!?]*", text) if p.strip()]
    requests = [p for p in parts if not _COURTESY.match(p.rstrip(".!? "))]
    if not requests or not all(_is_request(p) for p in requests):
        return frozenset()
    if _WRITE.search(text) and "¤" not in text:
        return frozenset()
    kinds = {kind for kind, named in _NAMES_KIND.items() if named.search(text)}
    if _WHOLE_SHEET.search(text):
        kinds.discard("replace")
    return frozenset(kinds)


def asks_for_change(message: str, title: str) -> bool:
    """Whether the person's message is itself a plain request to change the sheet ``title``."""
    return bool(asked_kinds(message, title))


async def _asked(
    db: AsyncSession, task: AgentTask, sheet: SheetRow, edits: list[dict[str, Any]]
) -> Message:
    """The person's own message this run answers, when it asks for such a change of exactly this
    sheet. Raises :class:`NotCovered`."""
    if task.via != "gui" or task.origin != "chat" or task.conversation_id is None:
        raise NotCovered("the run was not started by the person's message in a chat")
    if task.parent_id is not None or (task.scope or {}).get(screen_reads.SCOPE_KEY):
        raise NotCovered("the run read more than the person's message")
    message = await db.scalar(
        select(Message)
        .where(
            Message.user_id == task.user_id,
            Message.conversation_id == task.conversation_id,
            Message.role == "user",
        )
        .order_by(Message.id.desc())
        .limit(1)
    )
    # a dossier is a model's text, a spoken line may be anybody's (D127)
    if message is None or message.kind != "say" or message.origin is not None:
        raise NotCovered("the request is not a message the person typed")
    if message.created_at > task.created_at:
        raise NotCovered("the person wrote again while the run worked")
    if await db.scalar(select(ChatImage.id).where(ChatImage.message_id == message.id).limit(1)):
        raise NotCovered("the message came with a picture, whose text is not the person's")
    titles = await db.scalars(
        select(SheetRow.title).where(
            SheetRow.user_id == task.user_id, SheetRow.deleted_at.is_(None), SheetRow.id != sheet.id
        )
    )
    if any(names(message.content, t) for t in titles):
        raise NotCovered("the person's message fits more than one sheet")
    kinds = asked_kinds(message.content, sheet.title)
    if not kinds:
        raise NotCovered("the person's message does not plainly ask to change this sheet")
    if any(e.get("kind") not in kinds for e in edits):
        raise NotCovered("the change does more than the person's message asks for")
    return message


async def _read_only_this(db: AsyncSession, task: AgentTask, sheet_id: uuid.UUID) -> None:
    """What the run read can carry somebody else's request: only the list of the sheets and this
    sheet's own text may be among it. The check before it in the chat counts too, because its
    sources stand in the run's prompt (chat_tools.earlier_for_task); it may have read any sheet."""
    from topcoat_hub.sheet_tools import LIST_CAPABILITY, READ_CAPABILITY  # imports tools.py

    async def sources(task_id: uuid.UUID) -> list[dict[str, Any]]:
        rows = await db.scalars(
            select(AgentEvidence.source).where(
                AgentEvidence.task_id == task_id, AgentEvidence.user_id == task.user_id
            )
        )
        return [row or {} for row in rows]

    for source in await sources(task.id):
        capability, given = source.get("capability"), source.get("input")
        if capability == LIST_CAPABILITY:
            continue
        read = str(given.get("id") or "").lower() if isinstance(given, dict) else ""
        if capability != READ_CAPABILITY or read != str(sheet_id):
            raise NotCovered("the run read something else than this sheet")
    noted = await db.scalar(
        select(AgentStep.id)
        .where(
            AgentStep.task_id == task.id,
            AgentStep.user_id == task.user_id,
            AgentStep.data["kind"].as_string() == "user_note",
        )
        .limit(1)
    )
    if noted is not None:  # it may take the request back, and an API key can send one
        raise NotCovered("the run got a note while it worked")
    chat = await db.get(Conversation, task.conversation_id)
    if chat is None or (chat.context or {}).get("module") == DOCUMENT_WINDOW:
        raise NotCovered("the chat belongs to an open document, whose text the run saw")
    earlier = await db.scalar(
        select(AgentTask.id)
        .where(
            AgentTask.user_id == task.user_id,
            AgentTask.conversation_id == task.conversation_id,
            AgentTask.id != task.id,
            AgentTask.created_at <= task.created_at,
            select(AgentEvidence.id).where(AgentEvidence.task_id == AgentTask.id).exists(),
        )
        .order_by(AgentTask.created_at.desc())
        .limit(1)
    )
    if earlier is not None:
        for source in await sources(earlier):
            if source.get("capability") not in (LIST_CAPABILITY, READ_CAPABILITY):
                raise NotCovered("the check before it in this chat read something else than sheets")


async def _used_for(db: AsyncSession, task: AgentTask, message: Message) -> bool:
    """Whether a change was already saved for this message, under the scope or by a click (an answer
    made again would, for example, transpose twice)."""
    found = await db.scalar(
        select(AgentProposal.id)
        .join(AgentTask, AgentTask.id == AgentProposal.task_id)
        .where(
            AgentProposal.user_id == task.user_id,
            AgentProposal.kind == sheet_proposals.SHEET_EDIT,
            AgentProposal.status.in_(("running", "executed")),
            AgentTask.conversation_id == task.conversation_id,
            AgentTask.created_at >= message.created_at,
        )
        .limit(1)
    )
    return found is not None


# --- the write ------------------------------------------------------------------------------------


def _unread(text: str) -> int:
    """How much of a stored sheet is not readable ChordPro: brackets that are no chord, and
    brackets or braces left in the lyrics."""
    segments = [g for s in chordpro.parse(text).sections for ln in s.lines for g in ln.segments]
    return sum((g.raw is not None) + len(re.findall(r"[\[\]{}]", g.text)) for g in segments)


async def save(db: AsyncSession, p: AgentProposal) -> dict[str, Any]:
    """Save the pending ``sheet_edit`` ``p`` under the person's scope, in the caller's transaction:
    the scope, the request, the base, the text and its version, and the count of the use. Returns
    the proposal's ``result``. Raises :class:`NotCovered`, or the refusal the click would get
    (ValueError, SheetError); the caller then rolls back and the card stays."""
    scope = await active(db, p.user_id, lock=True)
    if scope is None:
        raise NotCovered("")
    if not p.reason.strip():
        raise NotCovered("the change has no reason")
    task = await db.get(AgentTask, p.task_id) if p.task_id else None
    if task is None or task.user_id != p.user_id:
        raise NotCovered("the change belongs to no run")
    store = SheetStore(db, p.user_id)
    sheet = await store.get(uuid.UUID(str(p.input.get("id") or "")), lock=True)
    edits = list(p.input.get("edits") or [])
    message = await _asked(db, task, sheet, edits)
    await _read_only_this(db, task, sheet.id)
    if await _used_for(db, task, message):
        raise NotCovered("a change was already saved for this message")
    old = sheet.chordpro
    by = By("agent", p.reason, task.conversation_id, message.id, p.id)
    output = await sheet_proposals.write(store, sheet, p.input, by)
    if output["version"] == output["before"]:
        raise NotCovered("the sheet would stay as it is")
    # the diff is cut after PREVIEW_LINES, so the texts are compared as well
    asked_for = sheet_proposals.edited(old, edits)
    shown = sheet_proposals.diff(old, sheet.chordpro, output["title_before"])
    if shown != p.preview or asked_for.splitlines() != sheet.chordpro.splitlines():
        raise NotCovered("the saved text would differ from the diff the card shows")
    if len(shown.splitlines()) > sheet_proposals.PREVIEW_LINES and any(
        e.get("kind") == "replace" for e in edits
    ):
        raise NotCovered("the change is longer than the diff the card shows")
    if _unread(sheet.chordpro) > _unread(old):
        raise NotCovered("the new text is not valid ChordPro")
    scope.uses += 1
    scope.last_used_at = clock.hub_now()
    return {
        "ok": True,
        "output": output,
        "scope": {"id": str(scope.id), "message": message.id},
        "at": scope.last_used_at.isoformat(),
    }


def saved_line(offered_cards: list[dict[str, Any]]) -> str:
    """The line the closing answer gets when the check's change was saved under the scope."""
    saved = [
        p
        for p in offered_cards
        if p.get("status") == "executed"
        and p.get("kind") == sheet_proposals.SHEET_EDIT
        and (p.get("result") or {}).get("scope")
    ]
    if not saved:
        return ""
    return (
        "\n\nSaved (the hub's record): the change to the sheet this check proposed is already "
        "saved, because the person allowed sheet changes they ask for. The card under this answer "
        "shows the diff and an undo button. Say in one line what was changed and that it can be "
        "undone on the card; never say that it waits for a click or that nothing was changed."
    )
