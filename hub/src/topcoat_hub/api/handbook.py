"""The handbook of the GUI (``handbook.py``): the windows that have a page, and one page. Read
only, the same for everybody; a window the person cannot open is a 404 and not in the list."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import gui_map, handbook
from topcoat_hub.api.handbook_answers import HandbookList, HandbookPage
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.db import get_db
from topcoat_hub.gui_map import GuiMap, Place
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
        raise HTTPException(
            404, detail={"code": "not_found", "message": "the handbook has no page of this window"}
        )
    name = assistant_name(await PrefsStore(db, user.uuid).get(), language)
    place = gui.place(view)
    seen = gui.views[view] if user.role == "admin" else handbook.for_everybody(gui.views[view])
    groups, undescribed = handbook.compose(source, seen, language, name)
    return {
        **_window(place, language),
        "link": gui.views[view]["link"],
        "admin": place.admin,
        "about": handbook.plain(getattr(source.about, language), name),
        "groups": groups,
        "undescribed": undescribed,
    }
