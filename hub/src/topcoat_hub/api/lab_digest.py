"""The signed-in person's lab digest (ARCHITECTURE D133 stages 2 and 3): their own switch, their
newest digests and the click on "Look into it". Every route is scoped to the caller (D20); the
grants are checked again on every read."""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select, update

from topcoat_hub.agent_service import AgentError
from topcoat_hub.api.answers import Answer
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.lab_digest import KIND_FINDING, LabDigestStore, look_prompt
from topcoat_hub.models import InboxItem, LabDigest, User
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


class LookStarted(Answer):
    task_id: str
    started: bool  # false: this item had started its task already


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


@router.post("/look/{item_id}", response_model=LookStarted)
async def look_into_it(
    item_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """The person's click on "Look into it" of a lab digest item (D133 §4, D15): one admin agent
    task, seeded with the item's findings, read-only checks and proposals only. One task per item;
    a second click shows the first task. Never started by the hub itself."""
    if not user.is_person:
        raise _error(403, "needs_person", "only the person's own click starts a look into it")
    state = services(request)
    async with state.sessionmaker() as db:
        item = await db.scalar(
            select(InboxItem)
            .where(
                InboxItem.user_id == user.uuid,
                InboxItem.id == item_id,
                InboxItem.kind == KIND_FINDING,
            )
            .with_for_update()
        )
        if item is None:
            raise _error(404, "not_found", "there is no such item")
        ref = dict(item.ref or {})
        if ref.get("task_id"):
            return {"task_id": str(ref["task_id"]), "started": False}
        try:
            task = await state.agents.start(
                user, look_prompt(ref), None, origin="tasks", application="admin"
            )
        except AgentError as exc:
            raise _error(exc.status, exc.code, exc.message) from exc
        item.ref = {**ref, "task_id": str(task.id)}
        item.read_at = item.read_at or datetime.now(UTC)
        await db.commit()
    state.bus.publish("inbox", {"_user": user.id})
    return {"task_id": str(task.id), "started": True}
