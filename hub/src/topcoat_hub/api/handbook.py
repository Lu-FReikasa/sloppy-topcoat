"""The handbook of the GUI (``handbook.py``): the windows that have a page, one page, and its
pictures (``handbook_pictures.py``). The same for everybody and read only, except that an admin
stores the pictures; a window the person cannot open is a 404 and not in the list."""

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import gui_map, handbook, handbook_pictures
from topcoat_hub.api.handbook_answers import HandbookList, HandbookPage
from topcoat_hub.auth import CurrentUser, api_user, require_admin
from topcoat_hub.db import get_db
from topcoat_hub.gui_map import GuiMap, Place
from topcoat_hub.handbook_pictures import PictureError, PictureStore
from topcoat_hub.services import services
from topcoat_hub.ui.access import resolve_access
from topcoat_hub.ui.prefs import assistant_name
from topcoat_hub.ui.store import PrefsStore, TemplateStore

router = APIRouter(prefix="/api/handbook")

Language = Literal["en", "de"]


async def _open_to(request: Request, user: CurrentUser, db: AsyncSession, gui: GuiMap) -> set[str]:
    """The views this person can open: those of their programs, and what is opened from them."""
    modules = services(request).ui.manifest.modules
    access = await resolve_access(db, user.uuid, user.role)
    offered = {
        m for t in await TemplateStore(db).all() if access.workspace_visible(t) for m in t.modules
    }

    def opens(view: str | None) -> bool:
        raw = gui.views.get(view or "")
        if raw is None:
            return False
        if gui_map.is_shell(raw["id"]):
            return True
        info = modules.get(raw["id"])
        if info is None or not access.module_allowed(info):
            return False
        return raw["id"] in offered or opens(raw.get("from"))

    return {v for v in gui.views if opens(v)}


def _window(place: Place, language: Language) -> dict[str, Any]:
    way = place.path_de if language == "de" else place.path_en
    return {
        "view": place.view,
        "title": place.de if language == "de" else place.en,
        "area": way.split(" > ")[0],
    }


@router.get("", response_model=HandbookList)
async def list_windows(
    request: Request,
    language: Language = Query("en"),
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    root = services(request).settings.proto_root
    gui = gui_map.load(root)
    mine = await _open_to(request, user, db, gui)
    return {
        "pages": [_window(gui.place(v), language) for v in handbook.load(root) if v in mine],
    }


def _not_found(what: str) -> HTTPException:
    return HTTPException(404, detail={"code": "not_found", "message": what})


NO_PAGE = "the handbook has no page of this window"
NO_PICTURE = "the page has no such picture"


@router.get("/{view}", response_model=HandbookPage)
async def read_window(
    view: str,
    request: Request,
    language: Language = Query("en"),
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    root = services(request).settings.proto_root
    gui = gui_map.load(root)
    source = handbook.load(root).get(view)
    if source is None or view not in await _open_to(request, user, db, gui):
        raise _not_found(NO_PAGE)
    name = assistant_name(await PrefsStore(db, user.uuid).get(), language)
    place = gui.place(view)
    seen = gui.views[view] if user.role == "admin" else handbook.for_everybody(gui.views[view])
    now = handbook_pictures.fingerprint(gui.views[view], language)
    kept = await PictureStore(db).of(view, language, now)
    groups, undescribed = handbook.compose(source, seen, language, name, kept)
    return {
        **_window(place, language),
        "link": gui.views[view]["link"],
        "admin": place.admin,
        **handbook.about(source, language, name, kept),
        "groups": groups,
        "undescribed": undescribed,
    }


@router.get(
    "/{view}/pictures/{name}",
    response_class=Response,
    responses={200: {"content": {"image/webp": {}}, "description": "the picture"}},
)
async def load_picture(
    view: str,
    name: str,
    request: Request,
    language: Language = Query("en"),
    user: CurrentUser = Depends(api_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """The file of a picture. The page's address of it carries ``version``, which only makes a new
    file a new address."""
    root = services(request).settings.proto_root
    source = handbook.load(root).get(view)
    if source is None or view not in await _open_to(request, user, db, gui_map.load(root)):
        raise _not_found(NO_PAGE)
    row = await PictureStore(db).get(view, name, language) if name in source.pictures() else None
    if row is None:
        raise _not_found(NO_PICTURE)
    return Response(
        row.data,
        media_type=handbook_pictures.CONTENT_TYPE,
        headers={
            "Cache-Control": "private, max-age=86400",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "ETag": f'"{row.sha256}"',
        },
    )


class PictureUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # which state of the window it shows (handbook_pictures.fingerprint)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    # a PNG as base64
    data: str = Field(min_length=1, max_length=handbook_pictures.MAX_UPLOAD_CHARS)


@router.put("/{view}/pictures/{name}", status_code=204)
async def store_picture(
    view: str,
    name: str,
    body: PictureUpload,
    request: Request,
    language: Language = Query(),
    _admin: CurrentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Store a picture that the text file of the window names, in the place of the one before."""
    source = handbook.load(services(request).settings.proto_root).get(view)
    if source is None or name not in source.pictures():
        raise _not_found(NO_PICTURE)
    try:
        # decoding and encoding take a moment: not on the event loop
        encoded = await asyncio.to_thread(handbook_pictures.encode, body.data)
    except PictureError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code, "message": exc.message}) from exc
    await PictureStore(db).put((view, name, language), encoded, body.fingerprint)
    await db.commit()
