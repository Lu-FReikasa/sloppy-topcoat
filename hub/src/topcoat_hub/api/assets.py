"""The images of themes and personas (D114, issue #47): add, list, load, remove.

A theme's images and a household persona's everybody signed in may load and an admin changes; a
personal persona's only its user (D20: not even an admin, who gets the same 404 as for an image
that does not exist). The checks of a file are in ``ui/assets.py``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from topcoat_hub.api.asset_answers import AssetOut
from topcoat_hub.api.core import _is_admin
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.services import services
from topcoat_hub.ui import assets as assets_mod
from topcoat_hub.ui.assets import AssetError, AssetStore

router = APIRouter(prefix="/api/ui/assets")


def _http(exc: AssetError) -> HTTPException:
    return HTTPException(exc.status, detail={"code": exc.code, "message": exc.message})


def _not_found() -> HTTPException:
    return HTTPException(404, detail={"code": "not_found", "message": "there is no such image"})


class AssetOwner(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme: str | None = Field(None, max_length=40)
    persona: str | None = Field(None, max_length=40)


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner: AssetOwner
    name: str = Field("", max_length=assets_mod.NAME_MAX)
    # the file as base64 (or a data:image URL); never a URL to fetch
    data: str = Field(min_length=1, max_length=assets_mod.MAX_UPLOAD_CHARS)


@router.post("", status_code=201, response_model=AssetOut, response_model_exclude_unset=True)
async def add_asset(
    body: AssetCreate, request: Request, user: CurrentUser = Depends(api_user)
) -> Any:
    """Store one image of a theme or a persona, checked and encoded again."""
    async with services(request).sessionmaker() as db:
        store = AssetStore(db)
        try:
            owner = await store.owner(body.owner.theme, body.owner.persona)
            if not assets_mod.may_read(owner.user_id, user.uuid):
                raise _not_found()
            if not assets_mod.may_change(owner.user_id, user.uuid, _is_admin(user)):
                raise HTTPException(
                    403, detail={"code": "forbidden", "message": "only an admin changes these"}
                )
            raw = assets_mod.decode_upload(body.data)
            row = await store.add(owner, raw, body.name, user.uuid)
        except AssetError as exc:
            raise _http(exc) from exc
        await db.commit()
        return assets_mod.view(row)


@router.get("", response_model=list[AssetOut], response_model_exclude_unset=True)
async def list_assets(
    request: Request,
    theme: str | None = Query(None, max_length=40),
    persona: str | None = Query(None, max_length=40),
    user: CurrentUser = Depends(api_user),
) -> list[dict[str, Any]]:
    """The images of one theme or persona."""
    async with services(request).sessionmaker() as db:
        store = AssetStore(db)
        try:
            owner = await store.owner(theme, persona)
        except AssetError as exc:
            raise _http(exc) from exc
        if not assets_mod.may_read(owner.user_id, user.uuid):
            raise _not_found()
        return [assets_mod.view(a) for a in await store.of(owner)]


@router.get(
    "/{asset_id}",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}, "description": "the picture"}},
)
async def load_asset(asset_id: str, request: Request, user: CurrentUser = Depends(api_user)) -> Any:
    """The file of one image, as the hub encoded it."""
    found = assets_mod.parse_id(asset_id)
    if found is None:
        raise _not_found()
    async with services(request).sessionmaker() as db:
        row = await AssetStore(db).get(found)
        if row is None or not assets_mod.may_read(row.user_id, user.uuid):
            raise _not_found()
        return Response(
            row.data,
            media_type=row.content_type,
            headers={
                # an image never changes: a change is a new image with a new id
                "Cache-Control": "private, max-age=31536000, immutable",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "ETag": f'"{row.sha256}"',
            },
        )


@router.delete("/{asset_id}", status_code=204)
async def remove_asset(
    asset_id: str, request: Request, user: CurrentUser = Depends(api_user)
) -> None:
    """Remove one image. A theme's image its style sheet still names stays (409)."""
    found = assets_mod.parse_id(asset_id)
    if found is None:
        raise _not_found()
    async with services(request).sessionmaker() as db:
        store = AssetStore(db)
        row = await store.get(found)
        if row is None or not assets_mod.may_read(row.user_id, user.uuid):
            raise _not_found()
        if not assets_mod.may_change(row.user_id, user.uuid, _is_admin(user)):
            raise HTTPException(
                403, detail={"code": "forbidden", "message": "only an admin changes these"}
            )
        if row.theme_key:
            owner = await store.owner(row.theme_key, None)
            if owner.theme and found.hex in assets_mod.css_refs(owner.theme.css or ""):
                raise HTTPException(
                    409,
                    detail={
                        "code": "asset_in_use",
                        "message": "the theme's style sheet still uses this image",
                    },
                )
        await db.delete(row)
        await db.commit()
