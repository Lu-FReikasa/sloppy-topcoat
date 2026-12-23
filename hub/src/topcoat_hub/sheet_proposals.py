"""Changes to a chord sheet that the assistant proposes (issue 2.56, D15/D83): a corrected
passage, a transposition, a capo. The assistant reads sheets (``sheet_tools.py``) and never writes
them. A change is a proposal of the kind ``sheet_edit``: the hub makes the changes on the sheet as
it is (``sheets/edits.py``) and shows the result on the card as a diff. Only the person's click
saves it. At the click the sheet must still be the text the proposal was made from (its hash), and
the changes are made again on it: a sheet changed in between is not overwritten. The one thing that
saves a change without its own click is the person's standing scope (D150, ``sheet_scope.py``)."""

import difflib
import hashlib
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import jsonschema
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import screen_reads
from topcoat_hub.models import AgentProposal, AgentTask, Message, SheetRow, SheetVersionRow
from topcoat_hub.sheets import changes
from topcoat_hub.sheets.edits import apply_edit
from topcoat_hub.sheets.store import By, SheetError, SheetStore, stored_text

SHEET_EDIT = "sheet_edit"  # the proposal kind
# how a run hands in its change: the cards are made from the finish, never before it (live
# 2026-12-22: "propose it first, then send the result" could not be followed, two orders ended
# with "removed" and no card)
_HAND_IN = (
    'put the change into its "proposals": {"node": "sheets", "capability": '
    '"sheets.edit", "input": {"id": "<the sheet\'s id>", "edits": [{"kind": "replace", "old": '
    '"<text exactly as in the sheet>", "new": "<the text instead, empty to remove it>"}]}, '
    '"reason": "<why>"}. The summary says what the card would change, not that it is done. If '
    "the change cannot be made, send kind failure; if something is unclear, kind clarification."
)
SHEET_CHANGE = "Call finish now and " + _HAND_IN  # to a run that sent or finished without it
# what the order itself says at the start of the run
SHEET_ORDER = (
    "Read the sheet first. This order is answered with the change itself, not with a message that "
    "says it is made. When the edits are clear, call finish and " + _HAND_IN
)
CAPABILITY = "sheets.edit"  # the name the card and the model use
NODE = "sheets"  # the sheets' place in the list of proposable actions (no real node)
# the main chat's checks name no application (they prepare their writes for a click), as the sheet
# tools allow (sheet_tools.APPLICATIONS); a sheet_edit waits for the person's click, unless their
# scope covers it (D150)
APPLICATIONS = ("chat", "sheets", None)
MAX_EDITS = 20
CONTEXT_LINES = 2
DESCRIPTION = (
    "Propose changes to one chord sheet (read it with sheets.read first). Each edit is one of: "
    '{"kind": "replace", "old": "<text exactly as in the sheet, once>", "new": "<new text>"}, '
    '{"kind": "transpose", "semitones": <int>} (moves the sound), '
    '{"kind": "capo", "capo": <0..12>} (the sound stays, the shapes change). '
    "The hub shows the diff on a card and saves it when the person clicks, or at once when they "
    "allowed the sheet changes they ask for; it tells you which. One proposal per sheet. "
    "Say in the proposal's reason what the person asked for."
)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "edits"],
    "properties": {
        "id": {"type": "string", "format": "uuid"},
        "edits": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_EDITS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind"],
                "properties": {
                    "kind": {"enum": ["replace", "transpose", "capo"]},
                    "old": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "new": {"type": "string", "maxLength": 2000},
                    "semitones": {"type": "integer", "minimum": -11, "maximum": 11},
                    "capo": {"type": "integer", "minimum": 0, "maximum": 12},
                },
            },
        },
    },
}

_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "effect": "The sheet \u201c{title}\u201d is saved with the changes the diff shows. Nothing "
        "else changes.",
        "who_notices": "Only you: the sheet opens with the new text from now on.",
        "way_back": "Open the sheet in Sheets, tab History, and restore the one before.",
    },
    "de": {
        "effect": "Das Sheet \u201e{title}\u201c wird mit den Änderungen gespeichert, die der Diff "
        "zeigt. Sonst ändert sich nichts.",
        "who_notices": "Nur du: das Sheet öffnet ab jetzt mit dem neuen Text.",
        "way_back": "Das Sheet in Sheets öffnen, Reiter Verlauf, und den Stand davor "
        "wiederherstellen.",
    },
}


def offered(application: str | None) -> list[dict[str, Any]]:
    """The entry in the list of proposable actions, in the chat and in Sheets."""
    if application not in APPLICATIONS:
        return []
    return [
        {
            "node_id": "",
            "node": NODE,
            "capability": CAPABILITY,
            "kind": SHEET_EDIT,
            "description": DESCRIPTION,
            "input_schema": SCHEMA,
        }
    ]


def texts(title: str, language: str | None) -> dict[str, str]:
    """The card's fixed sentences in the person's language; only the reason is the model's."""
    lang = "de" if language == "de" else "en"
    return {k: v.format(title=title) for k, v in _TEXTS[lang].items()}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Prepared:
    """A proposed change as the hub checked it: the sheet, the hash of the text it was made
    from, the diff for the card, or why it is refused."""

    sheet_id: str = ""
    title: str = ""
    base: str = ""
    preview: str = ""
    why: str = ""


def edited(content: str, edits: list[dict[str, Any]]) -> str:
    """``content`` with every edit made in order. Raises ValueError (apply_edit's reason)."""
    for i, edit in enumerate(edits, 1):
        try:
            content = apply_edit(content, edit)
        except ValueError as exc:
            raise ValueError(f"edit {i}: {exc}") from exc
    return content


def diff(old: str, new: str, title: str) -> str:
    """The whole diff: the click saves every line of it, so none is left out."""
    return "\n".join(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            f"{title} (now)",
            f"{title} (proposed)",
            n=CONTEXT_LINES,
            lineterm="",
        )
    )


async def prepare(
    sm: async_sessionmaker[AsyncSession], user_id: uuid.UUID, args: dict[str, Any]
) -> Prepared:
    """Make the proposed changes on the person's sheet as it is (nothing is saved); the diff.
    ``args`` is what the model wrote: it is checked here, before the caller's own schema check. The
    diff is made against the text as the store will write it (its rules may move or drop lines)."""
    try:
        jsonschema.Draft202012Validator(SCHEMA).validate(args)
    except jsonschema.ValidationError as exc:
        return Prepared(why=f"{CAPABILITY}: the input does not fit ({exc.message[:120]})")
    try:
        sheet_id = uuid.UUID(str(args.get("id") or ""))
    except ValueError:
        return Prepared(why=f"{CAPABILITY}: id is not a sheet's id")
    async with sm() as db:
        try:
            row = await SheetStore(db, user_id).get(sheet_id)
        except SheetError as exc:
            return Prepared(why=f"{CAPABILITY}: {exc.message}")
        old, title = row.chordpro, row.title
    try:
        new = stored_text(edited(old, args["edits"]), title)
    except ValueError as exc:  # a SheetError too: the click would be refused for it
        return Prepared(why=f"{CAPABILITY}: {exc}")
    if new == old:
        return Prepared(why=f"{CAPABILITY}: the sheet would stay as it is, nothing would change")
    return Prepared(str(sheet_id), title, digest(old), diff(old, new, title))


async def look(
    db: AsyncSession, user_id: uuid.UUID, proposal_id: uuid.UUID
) -> tuple[AgentProposal, dict[str, Any]]:
    """The proposal and what its change does to the sheet (``sheets.changes``), made here from
    the text it was built on and its edits, as the click makes it. That text is the sheet as it
    is or, once the sheet moved on, the entry of its history with the proposal's hash."""
    p = await db.scalar(
        select(AgentProposal).where(
            AgentProposal.id == proposal_id,
            AgentProposal.user_id == user_id,
            AgentProposal.kind == SHEET_EDIT,
        )
    )
    if p is None:
        raise SheetError(404, "not_found", "there is no such proposal")
    sheet_id = uuid.UUID(str(p.input["id"]))
    row = await db.scalar(
        select(SheetRow).where(SheetRow.id == sheet_id, SheetRow.user_id == user_id)
    )
    seen: dict[str, Any] = {
        "sheet_id": str(sheet_id),
        "title": row.title if row is not None else "",
        "state": "gone",
        "version": None,
        "change": None,
    }
    if row is None:
        return p, seen
    versions = await db.scalars(
        select(SheetVersionRow)
        .where(SheetVersionRow.sheet_id == sheet_id, SheetVersionRow.user_id == user_id)
        .order_by(SheetVersionRow.number.desc())
    )
    history, base = versions.all(), p.input.get("base")
    saved = next((v for v in history if v.proposal_id == p.id), None)
    now = digest(row.chordpro) == base
    old = row.chordpro if now else next((t for t in _texts(history) if digest(t) == base), None)
    if old is not None:
        new = saved.chordpro if saved else _made(old, p, row.title)
        view = changes.View(row.instrument, row.capo_view, row.view_transpose)
        seen["change"] = changes.compare(old, new, view) if new else None
    seen["version"] = saved.number if saved else None
    if saved is not None or p.status == "executed":
        seen["state"] = "saved"
    elif p.status not in ("pending", "running"):
        seen["state"] = "closed"
    elif row.deleted_at is None:
        seen["state"] = "open" if now else "changed"
    return p, seen


def _texts(history: Sequence[SheetVersionRow]) -> Iterator[str]:
    return (v.chordpro for v in history)


def _made(old: str, p: AgentProposal, title: str) -> str | None:
    """The text the click would save; none when the edits no longer fit (the rules changed)."""
    try:
        return stored_text(edited(old, list(p.input.get("edits") or [])), title)
    except ValueError:
        return None


async def _origin(
    db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID | None
) -> tuple[uuid.UUID | None, int | None]:
    """The chat and the message a run's proposal belongs to (a part of a split check: its
    parent's), for the sheet's history."""
    task = await db.get(AgentTask, task_id) if task_id else None
    if task is None or task.user_id != user_id:
        return None, None
    message = await db.scalar(
        select(Message)
        .where(
            Message.user_id == user_id,
            Message.agent_task_id.in_([i for i in (task.id, task.parent_id) if i]),
        )
        .order_by(Message.id.desc())
        .limit(1)
    )
    if message is not None:
        return message.conversation_id, message.id
    return task.conversation_id, None


async def carded(db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID | None) -> bool:
    """Whether this run put a sheet change on a card (also one that a newer card replaced: a card
    of a sheet has no deadline of its own)."""
    found = await db.scalar(
        select(AgentProposal.id)
        .where(
            AgentProposal.user_id == user_id,
            AgentProposal.task_id == task_id,
            AgentProposal.kind == SHEET_EDIT,
        )
        .limit(1)
    )
    return found is not None


async def saved_at_once(db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID) -> bool:
    """Whether the sheet change of this run is saved already (under the person's scope, D150)."""
    results = list(
        await db.scalars(
            select(AgentProposal.result).where(
                AgentProposal.user_id == user_id,
                AgentProposal.task_id == task_id,
                AgentProposal.kind == SHEET_EDIT,
            )
        )
    )
    return bool(results) and all((r or {}).get("scope") for r in results)


async def apply(
    sm: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    args: dict[str, Any],
    *,
    reason: str,
    proposal_id: uuid.UUID,
    task_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Save a confirmed proposal, after the click. The sheet must still be the text the proposal
    was made from, and the changes are made again on it. The new version names the proposal, its
    reason and the chat."""
    async with sm() as db:
        store = SheetStore(db, user_id)
        try:
            # locked: a save by hand cannot slip in between the check of the text and the write
            row = await store.get(uuid.UUID(str(args.get("id") or "")), lock=True)
        except (SheetError, ValueError):
            return _refused("not_found", "the sheet is gone: nothing saved")
        try:
            chat, message = await _origin(db, user_id, task_id)
            marked = task_id is not None and await screen_reads.task_marked(db, user_id, task_id)
            by = By("agent", reason, chat, message, proposal_id, screen_read=marked)
            output = await write(store, row, args, by)
        except SheetError as exc:  # a ValueError too: first
            return _refused(exc.code, exc.message)
        except ValueError as exc:
            return _refused("invalid", str(exc))
        await db.commit()
        return {"ok": True, "output": output}


async def write(store: SheetStore, row: SheetRow, args: dict[str, Any], by: By) -> dict[str, Any]:
    """Make a proposal's changes on the locked sheet ``row`` and write them as a version, when the
    sheet is still the text the proposal was made from; the caller commits. Returns what the card
    shows and its undo needs: the number of the new version and of the one before."""
    if digest(row.chordpro) != args.get("base"):
        raise SheetError(409, "stale", "the sheet changed since the proposal: not saved; ask again")
    new = edited(row.chordpro, list(args.get("edits") or []))
    before, title = row.version, row.title
    await store.update(row.id, text=new, base_version=before, by=by)
    return {
        "sheet": str(row.id),
        "title": row.title,
        "title_before": title,
        "version": row.version,
        "before": before,
    }


def _refused(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}
