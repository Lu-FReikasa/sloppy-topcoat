"""The standing scope for sheet changes (D150): what is in force, the person's click that gives it
and the one that takes it back. Every route is scoped to the caller (D20)."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from topcoat_hub import card_nonce, sheet_scope
from topcoat_hub.auth import CurrentUser, api_user, person_user
from topcoat_hub.services import services

router = APIRouter(prefix="/api/sheet-scope")


class SheetScopeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    covers: int
    created_at: str
    expires_at: str
    revoked_at: str | None
    uses: int
    last_used_at: str | None


class SheetScopeState(BaseModel):
    """``scope``: the one in force, if any. ``days``: how long a new one runs. ``covers``: the
    cases a new one covers (``sheet_scope.NAMED``, ``WIDER``); a scope with less needs a click."""

    model_config = ConfigDict(extra="forbid")

    scope: SheetScopeOut | None
    days: int
    covers: int


class SheetScopeGive(BaseModel):
    """``covers``: the cases the clicked card named. A page from before the wider ones sends none
    and gets the scope it showed."""

    model_config = ConfigDict(extra="forbid")

    covers: Literal[1, 2] = 1


async def _state(request: Request, user: CurrentUser) -> dict[str, Any]:
    async with services(request).sessionmaker() as db:
        row = await sheet_scope.active(db, user.uuid)
        return {
            "scope": sheet_scope.view(row) if row else None,
            "days": sheet_scope.DAYS,
            "covers": sheet_scope.WIDER,
        }


@router.get("", response_model=SheetScopeState)
async def read_scope(request: Request, user: CurrentUser = Depends(api_user)) -> dict[str, Any]:
    return await _state(request, user)


@router.post("", response_model=SheetScopeState)
async def give_scope(
    request: Request,
    body: SheetScopeGive | None = None,
    user: CurrentUser = Depends(person_user),
) -> dict[str, Any]:
    """The person's click on the card that shows the scope. The request names only which cases
    the card showed; what they are and how long the scope runs is the hub's."""
    covers = body.covers if body is not None else sheet_scope.NAMED
    target = "sheets" if covers == sheet_scope.NAMED else f"sheets:{covers}"
    await card_nonce.require(request, user, "sheet_scope", target)
    await sheet_scope.give(services(request).sessionmaker, user.uuid, covers=covers)
    return await _state(request, user)


@router.post("/revoke", response_model=SheetScopeState)
async def revoke_scope(
    request: Request, user: CurrentUser = Depends(person_user)
) -> dict[str, Any]:
    """Take it back: the next change waits for its click again."""
    await sheet_scope.revoke(services(request).sessionmaker, user.uuid)
    return await _state(request, user)
