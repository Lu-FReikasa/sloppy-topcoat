"""``/api/kb``: the infrastructure knowledge base (D145). Admins only; every page and change
belongs to the caller (D20). Writes are changes with a reason, like commits; see
:mod:`topcoat_hub.kb_store`."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.api.kb_answers import (
    KbChangeResult,
    KbCore,
    KbExport,
    KbHistory,
    KbPageList,
    KbPageView,
)
from topcoat_hub.auth import CurrentUser, require_admin
from topcoat_hub.db import get_db
from topcoat_hub.kb_store import KINDS, Edit, KbError, KbStore, stale
from topcoat_hub.models import KbPage

router = APIRouter(prefix="/api/kb")


class PageEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, max_length=80, description="checked against the header")
    text: str | None = Field(None, max_length=20_000, description="the whole page, header first")
    delete: bool = False


class ChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=1, max_length=500)
    kind: str = Field("edit", pattern="^(edit|import)$")
    pages: list[PageEdit] = Field(..., min_length=1, max_length=200)


def _error(status: int, exc: KbError) -> JSONResponse:
    detail: dict[str, Any] = {"code": exc.code, "message": exc.message}
    if exc.page:
        detail["page"] = exc.page
    return JSONResponse({"detail": detail}, status_code=status)


def _store(db: AsyncSession, user: CurrentUser) -> KbStore:
    return KbStore(db, uuid.UUID(user.id))


def _author(user: CurrentUser) -> str:
    return f"{user.name} (api key)" if user.via_key else user.name


def _summary(page: KbPage) -> dict[str, Any]:
    return {
        "name": page.name,
        "kind": page.kind,
        "title": page.title,
        "aliases": list(page.aliases or []),
        "depends_on": list(page.depends_on or []),
        "verified_on": page.verified_on,
        "verified_how": page.verified_how,
        "scope": page.scope,
        "version": page.version,
        "stale": stale(page),
        "updated_at": page.updated_at.isoformat() if page.updated_at else None,
    }


def _entry(raw: dict[str, Any]) -> dict[str, Any]:
    return {**raw, "at": raw["at"].isoformat() if raw.get("at") else None}


async def _result(store: KbStore, change: Any, warnings: list[str]) -> dict[str, Any]:
    if change is None:
        return {"change": None, "warnings": warnings}
    entries = [e for e in await store.history(limit=1) if e["id"] == change.id]
    return {"change": _entry(entries[0]) if entries else None, "warnings": warnings}


@router.get("/pages", response_model=KbPageList)
async def list_pages(
    kind: str | None = Query(None, pattern="^(" + "|".join(KINDS) + ")$"),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_admin),
) -> Any:
    """The live pages, by kind and name, without their text."""
    return {"pages": [_summary(p) for p in await _store(db, user).pages(kind)]}


@router.get("/pages/{name}", response_model=KbPageView)
async def get_page(
    name: str, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(require_admin)
) -> Any:
    """One page by its name or one of its aliases, with the pages that depend on it."""
    store = _store(db, user)
    page = await store.lookup(name)
    if page is None:
        return _error(404, KbError("not_found", f"no page '{name}'"))
    return {**_summary(page), "text": page.content, "dependents": await store.dependents(page.name)}


@router.get("/history", response_model=KbHistory)
async def history(
    page: str | None = Query(None, max_length=80),
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_admin),
) -> Any:
    """The changes, newest first, with a diff per page (only those of ``page`` when given)."""
    rows = await _store(db, user).history(page.lower() if page else None, limit)
    return {"changes": [_entry(r) for r in rows]}


@router.post("/changes", response_model=KbChangeResult)
async def write_change(
    body: ChangeIn, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(require_admin)
) -> Any:
    """Write pages as one change with a reason. All pages are checked first (header, size, secrets,
    aliases); a refusal writes nothing and names the page and what is wrong."""
    store = _store(db, user)
    edits = [Edit(name=p.name or "", text=p.text, delete=p.delete) for p in body.pages]
    try:
        change, warnings = await store.apply(
            edits, reason=body.reason, author=_author(user), kind=body.kind
        )
    except KbError as exc:
        await db.rollback()
        return _error(404 if exc.code == "not_found" else 422, exc)
    await db.commit()
    return await _result(store, change, warnings)


@router.post("/changes/{change_id}/restore", response_model=KbChangeResult)
async def restore_change(
    change_id: int, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(require_admin)
) -> Any:
    """Write the pages of that change back as it left them; the restore is a change of its own."""
    store = _store(db, user)
    try:
        change, warnings = await store.restore(change_id, author=_author(user))
    except KbError as exc:
        await db.rollback()
        return _error(404 if exc.code == "not_found" else 422, exc)
    await db.commit()
    return await _result(store, change, warnings)


@router.get("/export", response_model=KbExport)
async def export(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(require_admin)
) -> Any:
    """Every live page as a Markdown file (the read path when the hub is down: D145)."""
    return {"files": await _store(db, user).export()}


@router.get("/core", response_model=KbCore)
async def core(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(require_admin)
) -> Any:
    """The standing context Administration's agent gets: one line per host and service, the
    dependencies, the system-wide rules."""
    store = _store(db, user)
    return {"text": await store.core(), "pages": await store.count()}
