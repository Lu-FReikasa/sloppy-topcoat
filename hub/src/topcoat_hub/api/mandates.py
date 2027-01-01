"""Mandates of the Projekte application (PPH-05, 05d).

A mandate is made only here, by the signed-in person's click on the card of an order: not by an API
key, not by an agent, and only for an admin for now. The scope comes from the order, never from the
request body; the body only says how long it runs, in the person's own words, and whether the hub
may push the branch. Revoking is the person's click too. Nothing else creates or changes one.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from topcoat_hub import card_nonce
from topcoat_hub.api.mandate_answers import MandateGiven, MandateList, OrderReleased
from topcoat_hub.api.project import _refused, _store
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.message_service import MessageService
from topcoat_hub.models import User
from topcoat_hub.project_ident import akte_name
from topcoat_hub.project_mandates import AKTEN_DAYS, DEFAULT_DAYS, MAX_DAYS, mandate_view
from topcoat_hub.project_shapes import node_view
from topcoat_hub.project_store import ProjectError
from topcoat_hub.services import services

router = APIRouter(prefix="/api/project")


class ReleaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(DEFAULT_DAYS, ge=1, le=MAX_DAYS)
    text: str = Field("", max_length=2000)
    push: bool = True


def _person(user: CurrentUser) -> None:
    if not user.is_person or not user.is_admin:
        raise HTTPException(
            403, {"error": "person_only", "message": "only the signed-in admin gives a mandate"}
        )


@router.post(
    "/nodes/{order_id}/mandate", response_model=OrderReleased, response_model_exclude_unset=True
)
async def release_order(
    order_id: uuid.UUID,
    body: ReleaseBody,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """Release an order that waits and give the mandate for its repository and branch."""
    _person(user)
    await card_nonce.require(request, user, "mandate", order_id)
    store = _store(request)
    service = MessageService(store, services(request).agents, services(request).proposals)
    try:
        order, mandate, note = await service.release_order(
            user.uuid, True, order_id, days=body.days, text=body.text, push=body.push
        )
        project = await store.get_project(user.uuid, order.project_id)
    except ProjectError as exc:
        raise _refused(exc) from exc
    return {
        "order": node_view(order, akte_name(project)),
        "mandate": mandate_view(mandate),
        "queue_note": note,
    }


@router.post("/nodes/{issue_id}/probe-mandate", response_model=MandateGiven)
async def allow_probes(
    issue_id: uuid.UUID,
    request: Request,
    language: str | None = None,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """The person's click on the card "Versuche erlauben" of an issue: the probe mandate of its
    investigation (issue_probes.py, D83). The scope is the hub's, fixed by the issue: the request
    names nothing but the issue and the language the card was shown in (``en``/``de``; without it
    the person's stored one, else English), so the stored text is the one the card showed."""
    from topcoat_hub.issue_fixes import LIVE_REPO
    from topcoat_hub.issue_probes import ACTION, DAYS, LANGUAGES, probe_branch, probe_scope

    _person(user)
    await card_nonce.require(request, user, "probe_mandate", issue_id)
    store = _store(request)
    if language not in LANGUAGES:
        async with services(request).sessionmaker() as db:
            row = await db.get(User, user.uuid)
        language = (row.language if row else None) or "en"
    try:
        issue = await store.get_node(user.uuid, issue_id)
        if issue.kind != "task":
            raise HTTPException(409, {"error": "not_issue", "message": "only an issue has tries"})
        mandate = await store.create_mandate(
            user.uuid,
            issue.project_id,
            repo=LIVE_REPO,
            branch=probe_branch(issue.number),
            actions=[ACTION],
            push=False,
            text=probe_scope(issue.number, language),
            days=DAYS,
        )
    except ProjectError as exc:
        raise _refused(exc) from exc
    return {"mandate": mandate_view(mandate)}


@router.post("/nodes/{issue_id}/selftest-mandate", response_model=MandateGiven)
async def allow_self_tests(
    issue_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """The person's click on the card "test drafts by itself" of an issue (fix_selftest.py, D144,
    D83). The scope is the hub's, fixed by the issue: the request names nothing but the issue."""
    from topcoat_hub.fix_selftest import ACTION, DAYS, selftest_branch, selftest_text
    from topcoat_hub.issue_fixes import LIVE_REPO

    _person(user)
    await card_nonce.require(request, user, "selftest_scope", issue_id)
    store = _store(request)
    try:
        issue = await store.get_node(user.uuid, issue_id)
        if issue.kind != "task":
            raise HTTPException(409, {"error": "not_issue", "message": "only an issue has drafts"})
        mandate = await store.create_mandate(
            user.uuid,
            issue.project_id,
            repo=LIVE_REPO,
            branch=selftest_branch(issue.number),
            actions=[ACTION],
            push=False,
            text=selftest_text(issue.number, LIVE_REPO),
            days=DAYS,
        )
    except ProjectError as exc:
        raise _refused(exc) from exc
    services(request).fixes.schedule_self_test(retry_infra=True)  # a draft may be waiting already
    return {"mandate": mandate_view(mandate)}


class AktenScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(AKTEN_DAYS, ge=1, le=MAX_DAYS)
    text: str = Field("", max_length=2000)


@router.post("/projects/{ablage_id}/akten-scope", response_model=MandateGiven)
async def give_akten_scope(
    ablage_id: uuid.UUID,
    body: AktenScopeBody,
    request: Request,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """The person's click on the Akten scope card of an Ablage (D146, D83): agents then edit the
    entries of its open Akten and add reports without a card, each change with a reason. Only the
    signed-in person, never a key or an agent; the kinds are the hub's, the body only says how
    long and why."""
    if not user.is_person:
        raise HTTPException(
            403, {"error": "person_only", "message": "only the signed-in person gives a scope"}
        )
    await card_nonce.require(request, user, "akten_scope", ablage_id)
    try:
        mandate = await _store(request).create_akten_scope(
            user.uuid, ablage_id, text=body.text, days=body.days
        )
    except ProjectError as exc:
        raise _refused(exc) from exc
    return {"mandate": mandate_view(mandate)}


@router.get("/projects/{project_id}/mandates", response_model=MandateList)
async def read_mandates(
    project_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    store = _store(request)
    try:
        rows = await store.mandates_of(user.uuid, project_id)
    except ProjectError as exc:
        raise _refused(exc) from exc
    return {"mandates": [mandate_view(m) for m in rows]}


@router.post("/mandates/{mandate_id}/revoke", response_model=MandateGiven)
async def revoke_mandate(
    mandate_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)
) -> dict[str, Any]:
    """Take a mandate back. Orders that have not left yet wait for a click again. Any signed-in
    person may take back their own (an Akten scope is not an admin's, D146); never a key."""
    if not user.is_person:
        raise HTTPException(
            403, {"error": "person_only", "message": "only the signed-in person takes it back"}
        )
    store = _store(request)
    try:
        mandate = await store.revoke_mandate(user.uuid, mandate_id)
    except ProjectError as exc:
        raise _refused(exc) from exc
    return {"mandate": mandate_view(mandate)}
