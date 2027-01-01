"""The Overview (#946): what waits for the signed-in person, what is done, what the machines
reported. Read only: a decision goes to the route of its own card. Every read is scoped to the
caller (D20)."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import inbox, overview, overview_running, turns
from topcoat_hub.api.core import proposal_view as memory_proposal_view
from topcoat_hub.api.memory import question_view
from topcoat_hub.api.overview_answers import (
    OverviewCount,
    OverviewOut,
    OverviewRunning,
    OverviewTurns,
)
from topcoat_hub.api.project import _set_view as change_set_view
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.db import release
from topcoat_hub.inbox import item_view
from topcoat_hub.issue_fixes import fix_view
from topcoat_hub.models import InboxItem, Project, User
from topcoat_hub.overview_titles import lang_of
from topcoat_hub.project_base import owned
from topcoat_hub.project_shapes import node_view
from topcoat_hub.services import services

router = APIRouter(prefix="/api/overview")


async def _look(request: Request, user: CurrentUser) -> None:
    """Bring what the inbox keeps in line with its sources; the other tabs hear about new items."""
    state = services(request)
    if await inbox.sync(state.sessionmaker, user.uuid, getattr(state, "proposals", None)):
        state.bus.publish("inbox", {"_user": user.id})


async def _open_things(
    request: Request,
    db: AsyncSession,
    user: CurrentUser,
    lang: str,
    kept: list[InboxItem],
    akten: dict[str, Project],
) -> dict[str, list[overview.Waiting]]:
    state = services(request)
    return await overview.open_things(
        db,
        user.uuid,
        lang,
        kept,
        akten,
        proposals=getattr(state, "proposals", None),
        # only an admin rolls a fix out (D104)
        fixes=getattr(state, "fixes", None) if user.is_admin else None,
    )


async def _card(request: Request, user: CurrentUser, entry: overview.Waiting) -> dict[str, Any]:
    """The waiting thing in the shape its card reads, under the name of its kind."""
    row = entry.card
    match entry.kind:
        case "proposal":
            return {"proposal": row}
        case "memory_question":
            return {"question": question_view(row)}
        case "memory_proposal":
            return {"memory_proposal": memory_proposal_view(row)}
        case "change_set":
            return {"change_set": await change_set_view(request, user.uuid, row)}
        case "release" | "question":
            return {"node": node_view(row, entry.akte["title"] if entry.akte else "")}
        case "review":
            return {}  # nothing to decide here, only the way to the task
        case "fix":
            issue = {
                "id": str(row.issue.id),
                "project_id": str(row.issue.project_id),
                "number": row.issue.number,
                "title": row.issue.title,
            }
            return {"fix": {**fix_view(row.row), "issue": issue, "current": True}}
        case _:
            return {"item": item_view(row)}


async def _language(db: AsyncSession, user: CurrentUser, browser: str | None) -> str:
    person = await db.get(User, user.uuid)
    return lang_of((person.language if person else None) or browser)


@router.get("", response_model=OverviewOut, response_model_exclude_unset=True)
async def read_overview(
    request: Request,
    language: str | None = Query(None, max_length=8),
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """``language`` is the browser's; the person's own setting wins."""
    await _look(request, user)
    async with services(request).sessionmaker() as db:
        lang = await _language(db, user, language)
        kept = await overview.kept_items(db, user.uuid)
        akten = await overview.item_akten(db, user.uuid, kept)
        groups = await _open_things(request, db, user, lang, kept, akten)
        await release(db)  # a card reads the names it shows in a session of its own
        listed = {
            group: [
                {
                    "kind": e.kind,
                    "ref_id": e.ref_id,
                    "title": e.title,
                    "summary": e.summary,
                    "application": e.application,
                    "created_at": e.created_at.isoformat() if e.created_at else None,
                    "expires_at": e.expires_at,
                    "akte": e.akte,
                    "open": e.open,
                    **await _card(request, user, e),
                }
                for e in entries
            ]
            for group, entries in groups.items()
        }
        return {
            **listed,
            "done": overview.done(kept, akten, lang),
            "reports": overview.reports(kept),
        }


@router.get("/count", response_model=OverviewCount)
async def count(request: Request, user: CurrentUser = Depends(api_user)) -> dict[str, int]:
    """The marks beside "Overview" in the navigation: the number is the length of the group that
    waits, the dot stands while ``notices`` is not 0. The groups' own lengths, never a count of
    their own."""
    await _look(request, user)
    async with services(request).sessionmaker() as db:
        kept = await overview.kept_items(db, user.uuid)
        akten = await overview.item_akten(db, user.uuid, kept)
        groups = await _open_things(request, db, user, "en", kept, akten)
        return {name: len(groups[name]) for name in (overview.WAITING, overview.NOTICE)}


@router.get("/turns/{project_id}", response_model=OverviewTurns)
async def read_turns(
    project_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Whose turn it is on each task of one Akte (``turns``), for its board."""
    async with services(request).sessionmaker() as db:
        found = await db.scalar(
            select(Project.id).where(owned(Project, user.uuid), Project.id == project_id)
        )
        if found is None:
            raise HTTPException(404, {"error": "not_found", "message": "no such Akte"})
        kept = await overview.kept_items(db, user.uuid)
        akten = await overview.item_akten(db, user.uuid, kept)
        groups = await _open_things(request, db, user, "en", kept, akten)
        return await turns.turns(db, user.uuid, project_id, groups[overview.WAITING])


@router.get("/running", response_model=OverviewRunning, response_model_exclude_unset=True)
async def read_running(
    request: Request,
    language: str | None = Query(None, max_length=8),
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """What runs now for the person; for an admin also what the hub and the nodes do by themselves,
    and one line per compute node. An answer of its own: it is asked for every few seconds, the
    list of what waits is not."""
    state = services(request)
    async with state.sessionmaker() as db:
        lang = await _language(db, user, language)
        found = await overview_running.running(db, state, user.uuid, lang, everything=user.is_admin)
        return {
            "running": [r.told() for r in found],
            "machines": await overview_running.machines(db, state) if user.is_admin else [],
        }
