"""The infrastructure map over REST (D154). Admin only: it shows every device of the network."""

from typing import Any

from fastapi import APIRouter, Depends, Request

from topcoat_hub.api.infra_map_answers import InfraMap
from topcoat_hub.auth import CurrentUser, require_admin
from topcoat_hub.services import services

router = APIRouter(prefix="/api/infra-map")


@router.get("", response_model=InfraMap)
async def get_map(request: Request, _admin: CurrentUser = Depends(require_admin)) -> dict[str, Any]:
    """The map from the last good reads; asks no node."""
    return await services(request).infra_map.view()


@router.post("/refresh", response_model=InfraMap)
async def refresh_map(
    request: Request, _admin: CurrentUser = Depends(require_admin)
) -> dict[str, Any]:
    """Read the sources now (read-only, at most once per few seconds), then the map."""
    svc = services(request).infra_map
    await svc.refresh()
    return await svc.view()
