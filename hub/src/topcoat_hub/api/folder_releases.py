"""One-off folder releases (D137): the person's own list, and ending one early.

A release is made only by the click on a ``folder_release`` card (``/api/agent/proposals/{id}/
execute``), never here. Here the person sees their live releases and ends one before it expires;
nothing else changes one. Every statement is scoped to the signed-in person (D20).
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.folder_releases import FolderReleases, ReleaseError
from topcoat_hub.services import services

router = APIRouter(prefix="/api/folder-releases")


class FolderReleaseView(BaseModel):
    id: str
    node_id: str
    node: str
    path: str
    reason: str
    task_id: str | None
    conversation_id: str | None
    max_reads: int
    max_bytes: int
    uses: int
    expires_at: str
    ended_at: str | None
    end_reason: str | None
    created_at: str | None


class FolderReleaseList(BaseModel):
    releases: list[FolderReleaseView]


def _releases(request: Request) -> FolderReleases:
    r = getattr(services(request), "folder_releases", None)
    if r is None:
        raise HTTPException(409, {"error": "releases_off", "message": "no folder releases here"})
    return r


@router.get("", response_model=FolderReleaseList)
async def list_releases(
    request: Request, all: bool = False, user: CurrentUser = Depends(api_user)
) -> FolderReleaseList:
    """The person's folder releases: the live ones, or with ``all`` the last 100."""
    rows = await _releases(request).list(user.uuid, live_only=not all)
    return FolderReleaseList(releases=[FolderReleaseView(**r) for r in rows])


@router.post("/{release_id}/revoke", response_model=FolderReleaseView)
async def revoke_release(
    release_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> FolderReleaseView:
    """End a release now; the node is sent its config without it at once."""
    try:
        return FolderReleaseView(**await _releases(request).revoke(user.uuid, release_id))
    except ReleaseError as exc:
        raise HTTPException(exc.status, {"error": exc.code, "message": exc.message}) from exc
