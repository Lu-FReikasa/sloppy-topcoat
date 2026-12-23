"""The sheets of one person (D20: every query is scoped by ``user_id``; another person's sheet is
"not found", whatever its id).

A sheet is stored normalised: parsed and written again in the stored form (sounding pitch,
``{x_capo}``, a key, estimated if the text names none), so every reader sees the same text and the
list can show key and capo without parsing. A plain "chords over lyrics" text is turned into
ChordPro first.
"""

import difflib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from topcoat_hub.models import SetlistItemRow, SheetRow, SheetVersionRow
from topcoat_hub.sheets import chordpro, compare, plaintext, rules
from topcoat_hub.sheets.chordpro import Sheet
from topcoat_hub.sheets.render import INSTRUMENTS, sounding_key

FORMATS = ("chordpro", "plain")
MAX_TEXT = 100_000
MAX_REASON = 600


class SheetError(ValueError):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def read(text: str, fmt: str = "chordpro", title: str = "", artist: str = "") -> Sheet:
    """A text as a sheet: ChordPro, or a plain chord page (``fmt="plain"``)."""
    if fmt not in FORMATS:
        raise SheetError(422, "invalid", f"format is one of {', '.join(FORMATS)}")
    if not text.strip():
        raise SheetError(422, "invalid", "the sheet is empty")
    if len(text) > MAX_TEXT:
        raise SheetError(422, "invalid", f"a sheet has at most {MAX_TEXT} characters")
    if fmt == "plain":
        text = plaintext.to_chordpro(text)
    sheet = chordpro.parse(text)
    sheet.title = title.strip() or sheet.title
    sheet.artist = artist.strip() or sheet.artist
    rules.apply(
        sheet, chordpro.writes_german(text), chordpro.shape_capo(text)
    )  # chords written as text, no tab, a header (sheets/rules.py)
    if not sheet.chords():
        raise SheetError(422, "invalid", "the sheet has no chords")
    if sheet.key is None:
        sheet.key, _ = sounding_key(sheet)
    if not 0 <= sheet.capo <= 12:
        raise SheetError(422, "invalid", "the capo is between 0 and 12")
    return sheet


def stored_text(text: str, title: str) -> str:
    """The text :meth:`SheetStore.update` writes for ``text`` of a sheet called ``title``. Raises
    SheetError where the update would."""
    sheet = read(text)
    if not (sheet.title or title):
        raise SheetError(422, "invalid", "a sheet needs a title")
    sheet.title = sheet.title or title
    return chordpro.write(sheet)


def _check_instrument(instrument: str) -> None:
    if instrument not in INSTRUMENTS:
        raise SheetError(422, "invalid", f"instrument is one of {', '.join(INSTRUMENTS)}")


def _source_sheet(source: dict[str, Any]) -> Sheet:
    return chordpro.parse(str(source.get("chordpro") or ""))


def song_key(title: str, artist: str) -> str:
    """The song a sheet is a version of: its plain title and artist, as the web groups them
    (``web/src/sheets/group.ts`` ``plain``)."""
    return "|".join(re.sub(r"[\W_]+", " ", t.lower()).strip() for t in (title, artist))


@dataclass(frozen=True)
class By:
    """Who writes a version of a sheet, why, and where it came from (the history's own columns)."""

    author: str = "person"  # person, agent, research, restore, hub (SheetVersionRow)
    reason: str = ""
    conversation_id: uuid.UUID | None = None
    message_id: int | None = None
    proposal_id: uuid.UUID | None = None
    screen_read: bool = False  # the writer's run carries the screen-read mark (D131)


# what a version keeps and a restore brings back; how a sheet is shown (instrument, capo view, the
# key it opens in) is a view choice and has no history
CONTENT = ("title", "artist", "key", "capo", "version_note", "chordpro")


def _content(row: SheetRow | SheetVersionRow) -> dict[str, Any]:
    return {name: getattr(row, name) for name in CONTENT}


def _check_base(row: SheetRow, base_version: int | None) -> None:
    if base_version is not None and base_version != row.version:
        raise SheetError(
            409,
            "sheet_changed",
            f"the sheet changed meanwhile (version {row.version}, not {base_version}): not saved",
        )


def diff_lines(old: str, new: str) -> list[str]:
    """A unified diff of two texts, without the two file name lines."""
    lines = difflib.unified_diff(old.splitlines(), new.splitlines(), n=2, lineterm="")
    return list(lines)[2:]


class SheetStore:
    """Every write of a sheet's text goes through here and leaves a version in the same
    transaction (:meth:`_save`); the caller commits."""

    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id

    async def sheets(self) -> Sequence[SheetRow]:
        stmt = (
            select(SheetRow)
            .where(SheetRow.user_id == self.user_id, SheetRow.deleted_at.is_(None))
            .order_by(SheetRow.updated_at.desc(), SheetRow.title)
        )
        return (await self.db.scalars(stmt)).all()

    async def get(
        self, sheet_id: uuid.UUID, *, lock: bool = False, trashed: bool = False
    ) -> SheetRow:
        """The sheet (``trashed``: one in the trash, which is "not found" otherwise). ``lock``
        reads it afresh and holds it until the transaction ends, so of two saves on one base the
        second sees the first; the lock lets a setlist name the sheet meanwhile."""
        gone = SheetRow.deleted_at.is_not(None) if trashed else SheetRow.deleted_at.is_(None)
        stmt = select(SheetRow).where(
            SheetRow.id == sheet_id, SheetRow.user_id == self.user_id, gone
        )
        if lock:
            stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
        row = await self.db.scalar(stmt)
        if row is None:
            raise SheetError(404, "not_found", "there is no such sheet")
        return row

    def _store(self, row: SheetRow, sheet: Sheet) -> None:
        if not sheet.title:
            raise SheetError(422, "invalid", "a sheet needs a title")
        row.title = sheet.title[:200]
        row.artist = sheet.artist[:200]
        row.key = sheet.key.name if sheet.key else None
        row.capo = sheet.capo
        row.chordpro = chordpro.write(sheet)

    async def _marked(self, row: SheetRow) -> bool:
        """Does the sheet's current version carry the screen-read mark (D131)?"""
        return bool(
            await self.db.scalar(
                select(SheetVersionRow.screen_read).where(
                    SheetVersionRow.sheet_id == row.id,
                    SheetVersionRow.user_id == self.user_id,
                    SheetVersionRow.number == row.version,
                )
            )
        )

    async def _save(
        self, row: SheetRow, by: By, restored_from: int | None = None, screen_read: bool = False
    ) -> None:
        """The sheet as it now is becomes its version ``row.version``, in the same transaction.
        ``screen_read``: the text it was made from carries the mark (the writer's is in ``by``)."""
        self.db.add(row)
        await self.db.flush()
        self.db.add(
            SheetVersionRow(
                sheet_id=row.id,
                user_id=self.user_id,
                number=row.version,
                **_content(row),
                author=by.author,
                reason=by.reason.strip()[:MAX_REASON],
                conversation_id=by.conversation_id,
                message_id=by.message_id,
                proposal_id=by.proposal_id,
                restored_from=restored_from,
                screen_read=by.screen_read or screen_read,
            )
        )
        await self.db.flush()

    async def create(
        self,
        text: str,
        instrument: str = "guitar",
        fmt: str = "chordpro",
        title: str = "",
        artist: str = "",
        version_note: str = "",
        sources: list[dict[str, Any]] | None = None,
        report_id: uuid.UUID | None = None,
        by: By = By(),
    ) -> SheetRow:
        """A new sheet, its version 1. A setlist whose sheet of this song is in the trash plays
        the new one."""
        _check_instrument(instrument)
        sheet = read(text, fmt, title, artist)
        row = SheetRow(
            user_id=self.user_id,
            instrument=instrument,
            capo_view=True,
            version_note=version_note[:300],
            sources=list(sources or []),
            report_id=report_id,
            version=1,
        )
        self._store(row, sheet)
        await self._save(row, by)
        await self._take_items(row)
        return row

    async def update(
        self,
        sheet_id: uuid.UUID,
        *,
        text: str | None = None,
        fmt: str = "chordpro",
        instrument: str | None = None,
        capo_view: bool | None = None,
        capo: int | None = None,
        transpose: int = 0,
        view_transpose: int | None = None,
        title: str | None = None,
        artist: str | None = None,
        version_note: str | None = None,
        base_version: int | None = None,
        by: By = By(),
    ) -> SheetRow:
        """Change a sheet. ``capo`` moves the capo and keeps the sound (other shapes);
        ``transpose`` moves the sound itself (the sheet is rewritten in the new key);
        ``view_transpose`` is the transposition the sheet opens with, a view choice. A change of
        what the sheet says is a new version; it is refused (409 ``sheet_changed``) when the sheet
        is no longer at ``base_version``, the version the change was made on."""
        row = await self.get(sheet_id, lock=True)
        self._show(row, instrument, capo_view, view_transpose)
        if any(c is not None for c in (text, capo, title, artist, version_note)) or transpose % 12:
            _check_base(row, base_version)
            before = _content(row)
            sheet = read(text, fmt) if text is not None else chordpro.parse(row.chordpro)
            if text is not None and not sheet.title:
                sheet.title = row.title
            if capo is not None:
                if not 0 <= capo <= 12:
                    raise SheetError(422, "invalid", "the capo is between 0 and 12")
                sheet.capo = capo
            if transpose % 12:
                sheet = sheet.transpose(transpose)
            if title is not None:
                sheet.title = title.strip()
            if artist is not None:
                sheet.artist = artist.strip()
            if version_note is not None:
                row.version_note = version_note[:300]
            self._store(row, sheet)
            if _content(row) != before:
                marked = await self._marked(row)  # what is changed keeps its mark
                row.version += 1
                row.updated_at = datetime.now(UTC)
                await self._save(row, by, screen_read=marked)
        await self.db.flush()
        return row

    @staticmethod
    def _show(
        row: SheetRow, instrument: str | None, capo_view: bool | None, view_transpose: int | None
    ) -> None:
        """How the sheet is shown: no version, the text stays as it is."""
        if view_transpose is not None:
            if not -11 <= view_transpose <= 11:
                raise SheetError(422, "invalid", "the transposition is between -11 and 11")
            row.view_transpose = view_transpose  # does not move the sheet up in the list
        if instrument is not None:
            _check_instrument(instrument)
            row.instrument = instrument
        if capo_view is not None:
            row.capo_view = capo_view
        if instrument is not None or capo_view is not None:
            row.updated_at = datetime.now(UTC)

    # --- the history ----------------------------------------------------------------------------

    async def versions(self, sheet_id: uuid.UUID) -> Sequence[SheetVersionRow]:
        """The versions of a sheet, newest first, without their text (it is not loaded)."""
        await self.get(sheet_id)
        stmt = (
            select(SheetVersionRow)
            .where(SheetVersionRow.sheet_id == sheet_id, SheetVersionRow.user_id == self.user_id)
            .order_by(SheetVersionRow.number.desc())
            .options(defer(SheetVersionRow.chordpro, raiseload=True))
        )
        return (await self.db.scalars(stmt)).all()

    async def version(self, sheet_id: uuid.UUID, number: int) -> SheetVersionRow:
        await self.get(sheet_id)
        row = await self.db.scalar(
            select(SheetVersionRow).where(
                SheetVersionRow.sheet_id == sheet_id,
                SheetVersionRow.user_id == self.user_id,
                SheetVersionRow.number == number,
            )
        )
        if row is None:
            raise SheetError(404, "not_found", "the sheet has no such version")
        return row

    async def restore(self, sheet_id: uuid.UUID, number: int, base_version: int) -> SheetRow:
        """The sheet says again what it said in version ``number``, as a new version. Nothing is
        written when it already does."""
        row = await self.get(sheet_id, lock=True)
        _check_base(row, base_version)
        old = await self.version(sheet_id, number)
        if _content(old) == _content(row):
            return row
        for name, value in _content(old).items():
            setattr(row, name, value)
        row.version += 1
        row.updated_at = datetime.now(UTC)
        await self._save(row, By("restore"), restored_from=number, screen_read=old.screen_read)
        return row

    # --- the trash ------------------------------------------------------------------------------

    async def trash(self) -> Sequence[SheetRow]:
        """The deleted sheets, the one deleted last first."""
        stmt = (
            select(SheetRow)
            .where(SheetRow.user_id == self.user_id, SheetRow.deleted_at.is_not(None))
            .order_by(SheetRow.deleted_at.desc(), SheetRow.title)
        )
        return (await self.db.scalars(stmt)).all()

    async def delete(self, sheet_id: uuid.UUID) -> None:
        """Put a sheet into the trash. A setlist that names it plays the song's version in use
        (#159), so its items move to the newest other version of the same song (audit S1). The
        items of a song's last version stay on it: they play again after :meth:`undelete`."""
        row = await self.get(sheet_id, lock=True)
        await self._hand_on_items(row)
        row.deleted_at = datetime.now(UTC)
        await self.db.flush()

    async def undelete(self, sheet_id: uuid.UUID) -> SheetRow:
        """Take a sheet out of the trash as it was, with its history. Setlist items that still
        name another deleted version of its song play this one."""
        row = await self.get(sheet_id, lock=True, trashed=True)
        row.deleted_at = None
        await self._take_items(row)
        await self.db.flush()
        return row

    async def purge(self, sheet_id: uuid.UUID) -> None:
        """Delete a sheet of the trash for good, with its history. Its places in setlists go to
        another version of the song, if need be one in the trash; else they go with it."""
        row = await self.get(sheet_id, lock=True, trashed=True)
        if not await self._hand_on_items(row):
            await self._hand_on_items(row, await self.trash())
        await self.db.delete(row)
        await self.db.flush()

    async def _hand_on_items(self, row: SheetRow, among: Sequence[SheetRow] | None = None) -> bool:
        """Setlist items of ``row`` go to the newest other version of its song ``among`` these
        sheets (left out: the ones not in the trash); whether there is one."""
        others = self._same_song(row, await self.sheets() if among is None else among)
        if others:
            newest = max(others, key=lambda s: (s.created_at, str(s.id)))
            await self._move_items([row.id], newest.id)
        return bool(others)

    async def _take_items(self, row: SheetRow) -> None:
        """Setlist items that name a version of this song in the trash play ``row``."""
        await self._move_items([s.id for s in self._same_song(row, await self.trash())], row.id)

    @staticmethod
    def _same_song(row: SheetRow, among: Sequence[SheetRow]) -> list[SheetRow]:
        key = song_key(row.title, row.artist)
        return [s for s in among if s.id != row.id and song_key(s.title, s.artist) == key]

    async def _move_items(self, from_ids: Sequence[uuid.UUID], to_id: uuid.UUID) -> None:
        if from_ids:
            await self.db.execute(
                update(SetlistItemRow)
                .where(
                    SetlistItemRow.user_id == self.user_id, SetlistItemRow.sheet_id.in_(from_ids)
                )
                .values(sheet_id=to_id)
            )

    async def compare(
        self, sheet_id: uuid.UUID, source: int | None = None, other: uuid.UUID | None = None
    ) -> dict[str, Any]:
        """The sheet against one of its sources (by index) or another sheet of the person."""
        row = await self.get(sheet_id)
        a = chordpro.parse(row.chordpro)
        if (source is None) == (other is None):
            raise SheetError(422, "invalid", "compare with one source or one other sheet")
        if other is not None:
            b = chordpro.parse((await self.get(other)).chordpro)
            against: dict[str, Any] = {"sheet": str(other)}
        else:
            sources = list(row.sources or [])
            if source is None or not 0 <= source < len(sources):
                raise SheetError(404, "not_found", "there is no such source")
            b = _source_sheet(sources[source])
            against = {"source": source, "url": sources[source].get("url")}
        return {"against": against, **compare.compare(a, b).to_dict()}
