"""Changes to the infrastructure knowledge base that Administration proposes (D145 step 3, B3).

Administration reads the knowledge base (``kb_tools.py``) and never writes it. What it learns that
the pages do not say yet it puts forward as a proposal of the kind ``kb_change`` (D15, D83): the
page's whole new text, checked by the hub as a write would be (header, name, secrets, aliases),
shown on the card as a diff against the version it read. Only the person's click writes it, as a
change of its own in the history with Administration as author "confirmed by" the person.

At the click every check runs again, and the page must still be at the version the proposal was
made from: a page changed in between is not overwritten, the proposal fails and Administration
proposes again from the new text. There is no approval for future changes (CLAUDE.md, D83).
"""

import difflib
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import screen_reads
from topcoat_hub.kb_store import TEXT_MAX, Edit, KbError, KbStore

KB_CHANGE = "kb_change"  # the proposal kind
CAPABILITY = "kb.change"  # the name the card and the model use
NODE = "kb"  # the knowledge base's place in the list of proposable actions (no real node)
APPLICATIONS = ("admin",)
CONTEXT_LINES = 2

DESCRIPTION = (
    "Propose a new or corrected page of the infrastructure knowledge base. Give the page's name "
    "and its WHOLE new Markdown text as kb.lookup returned it (line 1 '# Title', line 2 the "
    "header), changed where your evidence says so; never a fragment. Nothing is written until the "
    "person clicks: the card shows the diff. Say in the proposal's reason what you saw live."
)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "text"],
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 80},
        "text": {"type": "string", "minLength": 1, "maxLength": TEXT_MAX},
    },
}

_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "effect": "The page {name} of the knowledge base {what}, as the diff shows. Nothing else "
        "changes. Administration reads the new text from its next question on.",
        "who_notices": "Nobody outside Topcoat: only the knowledge base changes, not a system.",
        "way_back": "The history of the knowledge base keeps the earlier version; restoring it "
        "there is a change of its own.",
    },
    "de": {
        "effect": "Die Seite {name} der Wissensbasis {what}, wie der Diff zeigt. Sonst ändert sich "
        "nichts. Die Verwaltung liest den neuen Text ab ihrer nächsten Frage.",
        "who_notices": "Niemand außerhalb von Topcoat: nur die Wissensbasis ändert sich, kein "
        "System.",
        "way_back": "Die Historie der Wissensbasis behält die frühere Version; sie dort "
        "wiederherzustellen ist eine eigene Änderung.",
    },
}
_WHAT = {
    "en": ("is written anew from version {version}", "is created"),
    "de": ("wird ab Version {version} neu geschrieben", "wird neu angelegt"),
}


def offered(application: str | None) -> list[dict[str, Any]]:
    """The entry in the list of proposable actions, for Administration only."""
    if application not in APPLICATIONS:
        return []
    return [
        {
            "node_id": "",
            "node": NODE,
            "capability": CAPABILITY,
            "kind": KB_CHANGE,
            "description": DESCRIPTION,
            "input_schema": SCHEMA,
        }
    ]


def texts(name: str, version: int, language: str | None) -> dict[str, str]:
    """The card's fixed sentences in the person's language; only the reason is the model's."""
    lang = "de" if language == "de" else "en"
    what = _WHAT[lang][0 if version else 1].format(version=version)
    return {k: v.format(name=name, what=what) for k, v in _TEXTS[lang].items()}


@dataclass
class Prepared:
    """A proposed change as the hub checked it: the page's canonical name, the version it was
    proposed against (0: a new page), the diff for the card, or why it is refused."""

    name: str = ""
    version: int = 0
    preview: str = ""
    why: str = ""


def diff(old: str, new: str, name: str) -> str:
    """The whole diff: the click writes every line of it, so none is left out."""
    return "\n".join(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            f"{name} (now)",
            f"{name} (proposed)",
            n=CONTEXT_LINES,
            lineterm="",
        )
    )


async def prepare(
    sm: async_sessionmaker[AsyncSession], user_id: uuid.UUID, args: dict[str, Any]
) -> Prepared:
    """Check a proposed page as a write would (nothing is written) and make its diff."""
    edit = Edit(name=str(args.get("name") or ""), text=str(args.get("text") or ""))
    async with sm() as db:
        try:
            planned, _ = await KbStore(db, user_id).check([edit])
        except KbError as exc:
            return Prepared(why=f"{CAPABILITY}: {exc.message}")
    if not planned:
        return Prepared(why=f"{CAPABILITY}: the text is the page as it is, nothing would change")
    current, parsed, name = planned[0]
    live = current is not None and not current.deleted
    version = current.version if live and current is not None else 0
    old = current.content if live and current is not None else ""
    new = parsed.text if parsed is not None else ""
    return Prepared(name=name, version=version, preview=diff(old, new, name))


async def apply(
    sm: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    args: dict[str, Any],
    *,
    reason: str,
    author: str,
    task_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Write a confirmed proposal, after the click. The page must still be at the version the
    proposal was made from, and every check of a write runs again (KbStore.apply). ``task_id``: the
    run that proposed it, whose screen-read mark the page keeps (D131)."""
    name = str(args.get("name") or "")
    base = args.get("base_version")
    async with sm() as db:
        store = KbStore(db, user_id)
        current = await store.page(name, lock=True)  # until this change is written
        now = current.version if current is not None and not current.deleted else 0
        if now != base:
            return _refused(
                "stale",
                f"the page {name} changed since the proposal (version {base} then, {now} now): "
                "not written; ask Administration again",
            )
        # None: the page keeps the mark it has
        marked = (
            task_id is not None and await screen_reads.task_marked(db, user_id, task_id)
        ) or None
        edit = Edit(name=name, text=str(args.get("text") or ""), screen_read=marked)
        try:
            change, warnings = await store.apply([edit], reason=reason, author=author)
        except KbError as exc:
            return _refused(exc.code, exc.message)
        except IntegrityError:  # a new page has no row to lock: somebody created it just now
            return _refused(
                "stale",
                f"the page {name} was created since the proposal: not written; "
                "ask Administration again",
            )
        await db.commit()
    if change is None:
        return _refused("unchanged", "the page already has this text: nothing written")
    return {"ok": True, "output": {"change": change.id, "page": name, "warnings": warnings}}


def _refused(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}
