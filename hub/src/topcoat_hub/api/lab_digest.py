"""The signed-in person's lab digest (ARCHITECTURE D133 stage 2): their own switch and their newest
digests. Every route is scoped to the caller (D20); the grants are checked again on every read."""

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import update

from topcoat_hub.api.answers import Answer
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.lab_digest import LabDigestStore
from topcoat_hub.models import LabDigest, User
from topcoat_hub.services import services

router = APIRouter(prefix="/api/lab-digest")


class DigestSettings(Answer):
    on: bool  # this person's digest
    hub_on: bool  # the hub-wide switch (an admin's setting)


class DigestSwitch(BaseModel):
    on: bool


class DigestRow(Answer):
    id: str
    node: str
    run_at: str
    window_start: str
    window_end: str
    sections: dict[str, Any]
    findings: list[Any]
    tool_call_ids: list[int]


class DigestList(Answer):
    digests: list[DigestRow]


def row_view(row: LabDigest) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "node": row.node,
        "run_at": row.run_at.isoformat(),
        "window_start": row.window_start.isoformat(),
        "window_end": row.window_end.isoformat(),
        "sections": row.sections or {},
        "findings": row.findings or [],
        "tool_call_ids": [int(i) for i in row.tool_call_ids or []],
    }


async def _settings(request: Request, user: CurrentUser) -> dict[str, Any]:
    state = services(request)
    async with state.sessionmaker() as db:
        row = await db.get(User, user.uuid)
        off = bool(row.lab_digest_off) if row is not None else False
    return {"on": not off, "hub_on": bool(state.settings.lab_digest_enabled)}


@router.get("/settings", response_model=DigestSettings)
async def get_settings(request: Request, user: CurrentUser = Depends(api_user)) -> dict[str, Any]:
    return await _settings(request, user)


@router.put("/settings", response_model=DigestSettings)
async def put_settings(
    request: Request, body: DigestSwitch, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Switch this person's own digest on or off; the next run follows it."""
    async with services(request).sessionmaker() as db:
        await db.execute(
            update(User).where(User.id == user.uuid).values(lab_digest_off=not body.on)
        )
        await db.commit()
    return await _settings(request, user)


@router.get("", response_model=DigestList)
async def listing(
    request: Request,
    node: str | None = Query(None, max_length=63),
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """The newest digest per machine (or the runs of one machine), with the sections this person
    may still read."""
    async with services(request).sessionmaker() as db:
        store = LabDigestStore(db, user.uuid, admin=user.is_admin and not user.via_key)
        rows = await store.newest(node=node or None)
    return {"digests": [row_view(r) for r in rows]}
