"""The program Sheets (``topcoat_hub.sheets``): the person's chord sheets, a sheet as an instrument
shows it, and a sheet compared with one of its sources or with another sheet. Every route is
scoped to the caller (D20): another person's sheet is a 404, whatever its id."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import proposals, sheet_proposals
from topcoat_hub.api.sheet_answers import (
    ProposedSheet,
    ResearchJob,
    ResearchJobs,
    SetlistOut,
    Setlists,
    SheetComparison,
    SheetHistory,
    SheetList,
    SheetOut,
    SheetTrash,
    SheetVersionOut,
)
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.db import get_db
from topcoat_hub.models import SetlistItemRow, SetlistRow, SheetRow, SheetVersionRow
from topcoat_hub.services import services
from topcoat_hub.sheets import changes, checks, chordpro, correct, verses
from topcoat_hub.sheets.render import render
from topcoat_hub.sheets.research import Request as ResearchRequest
from topcoat_hub.sheets.setlists import MAX_ITEMS, Item, SetlistStore
from topcoat_hub.sheets.store import MAX_TEXT, By, SheetError, SheetStore, diff_lines

router = APIRouter(prefix="/api/sheets")

Instrument = Literal["guitar", "piano"]


def _refused(exc: SheetError) -> HTTPException:
    return HTTPException(exc.status, detail={"code": exc.code, "message": exc.message})


def summary(row: SheetRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "title": row.title,
        "artist": row.artist,
        "instrument": row.instrument,
        "key": row.key,
        "capo": row.capo,
        "capo_view": row.capo_view,
        "view_transpose": row.view_transpose,
        "version_note": row.version_note,
        "version": row.version,
        "sources": len(row.sources or []),
        "report_id": str(row.report_id) if row.report_id else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def shown_as(row: SheetRow) -> changes.View:
    return changes.View(row.instrument, row.capo_view, row.view_transpose)


def _source_view(s: dict[str, Any]) -> dict[str, Any]:
    """A source with its full text: the page's own (``complete``), or, for a research from before
    it was kept, the cleaned sheet made of it."""
    return {
        **{k: s.get(k) for k in ("url", "title", "version", "note", "reference")},
        "text": s.get("raw") or s.get("chordpro") or "",
        "complete": bool(s.get("raw")),
    }


def full(
    row: SheetRow,
    instrument: str | None = None,
    capo_view: bool | None = None,
    transpose: int | None = None,
) -> dict[str, Any]:
    """The sheet as its view shows it (the stored choices unless the call names others)."""
    shown = render(
        chordpro.parse(row.chordpro),
        instrument or row.instrument,
        row.capo_view if capo_view is None else capo_view,
        row.view_transpose if transpose is None else transpose,
    )
    sources = [_source_view(s) for s in (row.sources or [])]
    sheet = chordpro.parse(row.chordpro)
    return {
        **summary(row),
        "view": shown,
        "source_list": sources,
        "checks": checks.findings(sheet, row.sources or []),
        "corrections": correct.in_force(
            sheet, next((s["corrections"] for s in row.sources or [] if s.get("corrections")), [])
        ),
        "verse_choice": checks.verse_choice(sheet, row.sources or []),
    }


@router.get("", response_model=SheetList)
async def list_sheets(
    user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return {"sheets": [summary(r) for r in await SheetStore(db, user.uuid).sheets()]}


class ResearchStart(BaseModel):
    """A research of the profile ``sheets``: the song, and for whom the sheet is."""

    model_config = ConfigDict(extra="forbid")

    song: str = Field(min_length=1, max_length=200)
    artist: str = Field("", max_length=200)
    instrument: Instrument = "guitar"
    wish: str = Field("", max_length=300)


@router.post("/research", status_code=202, response_model=ResearchJob)
async def start_research(
    body: ResearchStart, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Search the web for the song's chord sheets; the result is a sheet and a report."""
    service = services(request).sheet_research
    try:
        job = await service.start(
            user,
            ResearchRequest(body.song.strip(), body.artist.strip(), body.instrument, body.wish),
        )
    except SheetError as exc:
        raise _refused(exc) from exc
    return job.view()


@router.get("/research", response_model=ResearchJobs)
async def list_research(request: Request, user: CurrentUser = Depends(api_user)) -> dict[str, Any]:
    return {"jobs": [j.view() for j in services(request).sheet_research.jobs_of(user.uuid)]}


@router.get("/research/{job_id}", response_model=ResearchJob)
async def get_research(
    job_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    try:
        return services(request).sheet_research.job(user.uuid, job_id).view()
    except SheetError as exc:
        raise _refused(exc) from exc


# --- setlists: declared before /{sheet_id}, which would take "setlists" for a sheet id ----------


def setlist_view(row: SetlistRow, items: list[SetlistItemRow]) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "items": [{"sheet_id": str(i.sheet_id), "newest": i.newest} for i in items],
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class SetlistItem(BaseModel):
    """A song of a setlist: this sheet, or (``newest``) the newest version of its song."""

    model_config = ConfigDict(extra="forbid")

    sheet_id: uuid.UUID
    newest: bool = False


class SetlistCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    items: list[SetlistItem] = Field(default_factory=list, max_length=MAX_ITEMS)


class SetlistUpdate(BaseModel):
    """Only the fields that are present change; ``items`` is the whole new order."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=200)
    items: list[SetlistItem] | None = Field(None, max_length=MAX_ITEMS)


def _items(items: list[SetlistItem]) -> list[Item]:
    return [Item(i.sheet_id, i.newest) for i in items]


async def _view(store: SetlistStore, row: SetlistRow) -> dict[str, Any]:
    return setlist_view(row, (await store.items([row.id]))[row.id])


@router.get("/setlists", response_model=Setlists)
async def list_setlists(
    user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    store = SetlistStore(db, user.uuid)
    rows = await store.setlists()
    items = await store.items([r.id for r in rows])
    return {"setlists": [setlist_view(r, items[r.id]) for r in rows]}


@router.post("/setlists", status_code=201, response_model=SetlistOut)
async def create_setlist(
    body: SetlistCreate, user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    store = SetlistStore(db, user.uuid)
    try:
        row = await store.create(body.name, _items(body.items))
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()
    await db.refresh(row)
    return await _view(store, row)


@router.get("/setlists/{setlist_id}", response_model=SetlistOut)
async def get_setlist(
    setlist_id: uuid.UUID,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = SetlistStore(db, user.uuid)
    try:
        row = await store.get(setlist_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    return await _view(store, row)


@router.patch("/setlists/{setlist_id}", response_model=SetlistOut)
async def update_setlist(
    setlist_id: uuid.UUID,
    body: SetlistUpdate,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = SetlistStore(db, user.uuid)
    try:
        row = await store.update(
            setlist_id,
            name=body.name,
            items=None if body.items is None else _items(body.items),
        )
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()
    await db.refresh(row)
    return await _view(store, row)


@router.delete("/setlists/{setlist_id}", status_code=204)
async def delete_setlist(
    setlist_id: uuid.UUID, user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> None:
    try:
        await SetlistStore(db, user.uuid).delete(setlist_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()


# --- the trash: declared before /{sheet_id} for the same reason ---------------------------------


@router.get("/trash", response_model=SheetTrash)
async def list_trash(
    user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """The deleted sheets, the one deleted last first."""
    rows = await SheetStore(db, user.uuid).trash()
    return {
        "sheets": [
            {**summary(r), "deleted_at": r.deleted_at.isoformat()} for r in rows if r.deleted_at
        ]
    }


@router.post("/trash/{sheet_id}/restore", response_model=SheetOut)
async def undelete_sheet(
    sheet_id: uuid.UUID, user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Undo a deletion: the sheet is back as it was, with its history."""
    try:
        row = await SheetStore(db, user.uuid).undelete(sheet_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()
    await db.refresh(row)
    return full(row)


@router.delete("/trash/{sheet_id}", status_code=204)
async def purge_sheet(
    sheet_id: uuid.UUID, user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> None:
    """Delete a sheet of the trash for good, with its history."""
    try:
        await SheetStore(db, user.uuid).purge(sheet_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()


class SheetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_TEXT)
    format: Literal["chordpro", "plain"] = "chordpro"
    instrument: Instrument = "guitar"
    title: str = Field("", max_length=200)
    artist: str = Field("", max_length=200)
    version_note: str = Field("", max_length=300)


@router.post("", status_code=201, response_model=SheetOut)
async def create_sheet(
    body: SheetCreate, user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """A sheet from ChordPro or from a plain "chords over lyrics" text."""
    try:
        row = await SheetStore(db, user.uuid).create(
            body.text, body.instrument, body.format, body.title, body.artist, body.version_note
        )
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()
    await db.refresh(row)
    return full(row)


@router.get("/{sheet_id}", response_model=SheetOut)
async def get_sheet(
    sheet_id: uuid.UUID,
    instrument: Instrument | None = None,
    capo_view: bool | None = None,
    transpose: int | None = Query(default=None, ge=-11, le=11),
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """A sheet as a view shows it; ``instrument``, ``capo_view`` and ``transpose`` only change
    this view, not the stored sheet. Left out, they are the stored choices (``transpose``: the
    sheet's ``view_transpose``, the key it opens in)."""
    try:
        row = await SheetStore(db, user.uuid).get(sheet_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    return full(row, instrument, capo_view, transpose)


class SheetUpdate(BaseModel):
    """Only the fields that are present change. ``capo`` keeps the sound (other shapes);
    ``transpose`` rewrites the sheet in another key; ``view_transpose`` only remembers the
    transposition the sheet opens with (the chords stay as stored, 0 is the original key).

    ``base_version`` is the sheet's ``version`` the change was made on: when the sheet has moved on
    the change is refused (409 ``sheet_changed``). A new ``text`` replaces the whole sheet, so it
    must name one. ``reason`` goes into the history."""

    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(None, min_length=1, max_length=MAX_TEXT)
    format: Literal["chordpro", "plain"] = "chordpro"
    instrument: Instrument | None = None
    capo_view: bool | None = None
    capo: int | None = Field(None, ge=0, le=12)
    transpose: int = Field(0, ge=-11, le=11)
    view_transpose: int | None = Field(None, ge=-11, le=11)
    title: str | None = Field(None, min_length=1, max_length=200)
    artist: str | None = Field(None, max_length=200)
    version_note: str | None = Field(None, max_length=300)
    base_version: int | None = Field(None, ge=1)
    reason: str = Field("", max_length=500)


@router.patch("/{sheet_id}", response_model=SheetOut)
async def update_sheet(
    sheet_id: uuid.UUID,
    body: SheetUpdate,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if body.text is not None and body.base_version is None:
        raise _refused(
            SheetError(422, "base_required", "a new text names the version it was made on")
        )
    try:
        row = await SheetStore(db, user.uuid).update(
            sheet_id,
            text=body.text,
            fmt=body.format,
            instrument=body.instrument,
            capo_view=body.capo_view,
            capo=body.capo,
            transpose=body.transpose,
            view_transpose=body.view_transpose,
            title=body.title,
            artist=body.artist,
            version_note=body.version_note,
            base_version=body.base_version,
            by=By(reason=body.reason),
        )
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()
    await db.refresh(row)
    return full(row)


class VerseChoice(BaseModel):
    """Which of the sheet's verses stay (section indices, ``verse_choice``)."""

    model_config = ConfigDict(extra="forbid")

    keep: list[int] = Field(min_length=1, max_length=100)
    base_version: int = Field(ge=1)


@router.post("/{sheet_id}/verses", response_model=SheetOut)
async def keep_verses(
    sheet_id: uuid.UUID,
    body: VerseChoice,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = SheetStore(db, user.uuid)
    try:
        current = await store.get(sheet_id)
        sheet = chordpro.parse(current.chordpro)
        parts = verses.verse_parts(sheet)
        # on an older version the indices name other parts: the update below refuses it
        if current.version == body.base_version and not set(body.keep) <= set(parts):
            raise SheetError(422, "invalid", "there is no such verse")
        note = "all" if len(set(body.keep)) == len(parts) else f"{len(set(body.keep))}/{len(parts)}"
        row = await store.update(
            sheet_id,
            text=chordpro.write(verses.keep(sheet, body.keep, note)),
            base_version=body.base_version,
            by=By(),
        )
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()
    return full(row)


@router.delete("/{sheet_id}", status_code=204)
async def delete_sheet(
    sheet_id: uuid.UUID, user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> None:
    """Put a sheet into the trash (``/trash``), where it can be taken back."""
    try:
        await SheetStore(db, user.uuid).delete(sheet_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()


MAX_VERSION = 2**31 - 1  # the column's: a larger number would be the database's error, a 500
VersionNumber = Annotated[int, Path(ge=1, le=MAX_VERSION)]


def version_view(row: SheetVersionRow) -> dict[str, Any]:
    return {
        "number": row.number,
        "title": row.title,
        "artist": row.artist,
        "key": row.key,
        "capo": row.capo,
        "version_note": row.version_note,
        "author": row.author,
        "reason": row.reason,
        "restored_from": row.restored_from,
        "conversation_id": str(row.conversation_id) if row.conversation_id else None,
        "message_id": row.message_id,
        "proposal_id": str(row.proposal_id) if row.proposal_id else None,
        "at": row.at.isoformat(),
    }


@router.get(
    "/proposed/{proposal_id}", response_model=ProposedSheet, response_model_exclude_unset=True
)
async def proposed_sheet(
    proposal_id: uuid.UUID,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """What a proposed change of a sheet does, part by part, read from the change itself: the
    text a click would save, compared with the one it was made from."""
    try:
        row, seen = await sheet_proposals.look(db, user.uuid, proposal_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    return {**seen, "proposal": proposals.view(row)}


@router.get("/{sheet_id}/history", response_model=SheetHistory)
async def sheet_history(
    sheet_id: uuid.UUID, user: CurrentUser = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Every version of the sheet, newest first: who wrote it, when and why."""
    try:
        rows = await SheetStore(db, user.uuid).versions(sheet_id)
    except SheetError as exc:
        raise _refused(exc) from exc
    return {"versions": [version_view(r) for r in rows]}


@router.get(
    "/{sheet_id}/history/{number}",
    response_model=SheetVersionOut,
    response_model_exclude_unset=True,
)
async def sheet_version(
    sheet_id: uuid.UUID,
    number: VersionNumber,
    against: int | None = Query(default=None, ge=1, le=MAX_VERSION),
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """One version with its text, and what changed to it from the version ``against`` (left out:
    the version before it)."""
    store = SheetStore(db, user.uuid)
    try:
        sheet = await store.get(sheet_id)
        row = await store.version(sheet_id, number)
        base = against or (number - 1 or None)
        old = await store.version(sheet_id, base) if base else None
    except SheetError as exc:
        raise _refused(exc) from exc
    return {
        **version_view(row),
        "chordpro": row.chordpro,
        "against": base,
        "diff": diff_lines(old.chordpro, row.chordpro) if old else [],
        "change": changes.compare(old.chordpro, row.chordpro, shown_as(sheet)) if old else None,
    }


class SheetRestore(BaseModel):
    """``base_version``: the sheet's version the person was looking at when they chose."""

    model_config = ConfigDict(extra="forbid")

    base_version: int = Field(ge=1)


@router.post("/{sheet_id}/history/{number}/restore", response_model=SheetOut)
async def restore_version(
    sheet_id: uuid.UUID,
    number: VersionNumber,
    body: SheetRestore,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The sheet says again what it said in that version; the restore is a new version."""
    try:
        row = await SheetStore(db, user.uuid).restore(sheet_id, number, body.base_version)
    except SheetError as exc:
        raise _refused(exc) from exc
    await db.commit()
    await db.refresh(row)
    return full(row)


@router.get("/{sheet_id}/compare", response_model=SheetComparison)
async def compare_sheet(
    sheet_id: uuid.UUID,
    source: int | None = Query(default=None, ge=0),
    other: uuid.UUID | None = None,
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Exactly where the sheet and one of its sources (or another sheet) differ, after the
    transposition and the capo are taken out."""
    try:
        return await SheetStore(db, user.uuid).compare(sheet_id, source=source, other=other)
    except SheetError as exc:
        raise _refused(exc) from exc
