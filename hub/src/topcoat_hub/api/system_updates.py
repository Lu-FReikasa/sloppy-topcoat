"""Pending updates per node over REST (D159). Admins only; a research starts on their click."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from topcoat_hub.agent_service import AgentError
from topcoat_hub.api.system_updates_answers import ResearchStarted, SystemUpdates
from topcoat_hub.auth import CurrentUser, require_admin
from topcoat_hub.services import services

router = APIRouter(prefix="/api/system-updates")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


@router.get("", response_model=SystemUpdates)
async def list_updates(
    request: Request, user: CurrentUser = Depends(require_admin)
) -> dict[str, object]:
    return {"nodes": await services(request).system_updates.view(user.uuid)}


@router.post("/nodes/{node_id}/refresh", response_model=SystemUpdates)
async def refresh(
    node_id: uuid.UUID, request: Request, user: CurrentUser = Depends(require_admin)
) -> dict[str, object]:
    if services(request).sessions.get(node_id) is None:
        raise _error(409, "node_offline", "the node is not connected")
    await services(request).system_updates.collect(node_id)
    return {"nodes": await services(request).system_updates.view(user.uuid)}


class Research(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package: str = Field(min_length=1, max_length=101)
    language: Literal["de", "en"] = "en"


@router.post("/nodes/{node_id}/research", status_code=202, response_model=ResearchStarted)
async def research(
    node_id: uuid.UUID,
    body: Research,
    request: Request,
    user: CurrentUser = Depends(require_admin),
) -> dict[str, str]:
    if user.via_key:  # "only when you click": no script and no API key starts one
        raise _error(403, "person_only", "a person starts this research in the app")
    state = services(request)
    try:
        task_id = await state.system_updates.research(
            state.agents, user, node_id, body.package, body.language
        )
    except AgentError as exc:
        raise _error(exc.status, exc.code, exc.message) from exc
    if task_id is None:
        raise _error(404, "not_found", "this node has no such pending update")
    return {"task_id": str(task_id)}
