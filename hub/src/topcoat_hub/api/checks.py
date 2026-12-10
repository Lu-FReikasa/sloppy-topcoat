"""The check of an answer (D140): "Prüfen" under an assistant answer plans the check and hands
its parts on; the card reads its state here. Every route is scoped to the caller (D20)."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from topcoat_hub import check_run
from topcoat_hub.api.check_answers import CheckOut
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.gateway import spawn
from topcoat_hub.models import User
from topcoat_hub.services import services

router = APIRouter(prefix="/api")

LANGUAGE = Query(None, pattern="^(en|de)$")


def _http(exc: check_run.CheckError) -> HTTPException:
    return HTTPException(exc.status, detail={"code": exc.code, "message": exc.message})


async def _language(db: Any, user: CurrentUser, language: str | None) -> str:
    if language:
        return language
    found = await db.get(User, user.uuid)
    return "de" if found is not None and found.language == "de" else "en"


@router.post("/messages/{message_id}/check", status_code=202, response_model=CheckOut)
async def start_check(
    message_id: int,
    request: Request,
    language: str | None = LANGUAGE,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    """Check this answer: a model plans the check, each part goes to the application that can
    check it (only reading, D140 Q3). Runs in the background; 409 while this answer's check
    still runs."""
    checker = check_run.Checker(services(request))
    try:
        run = await checker.start(user.uuid, user.is_admin, message_id)
    except check_run.CheckError as exc:
        raise _http(exc) from exc
    spawn(checker.run(user.uuid, user.is_admin, run.id))
    async with services(request).sessionmaker() as db:
        return await check_run.view(db, user.uuid, run, await _language(db, user, language))


@router.get("/messages/{message_id}/check", response_model=CheckOut)
async def get_check(
    message_id: int,
    request: Request,
    language: str | None = LANGUAGE,
    user: CurrentUser = Depends(api_user),
) -> dict[str, Any]:
    async with services(request).sessionmaker() as db:
        run = await check_run.of_message(db, user.uuid, message_id)
        if run is None:
            raise HTTPException(404, detail={"code": "not_found", "message": "no check"})
        card = await check_run.view(db, user.uuid, run, await _language(db, user, language))
    _finish_ended(request, user, [card])
    return card


def _finish_ended(request: Request, user: CurrentUser, cards: list[dict[str, Any]]) -> None:
    """A check whose last order ended since the run: its verdict is worded now (D140 point 5),
    in the background; the card says ``wording`` until it is there."""
    checker = check_run.Checker(services(request))
    for card in cards:
        if check_run.needs_verdict(card):
            card["verdict_state"] = "wording"
            spawn(checker.finish(user.uuid, uuid.UUID(card["id"])))


@router.get("/conversations/{conversation_id}/checks", response_model=list[CheckOut])
async def conversation_checks(
    conversation_id: uuid.UUID,
    request: Request,
    language: str | None = LANGUAGE,
    user: CurrentUser = Depends(api_user),
) -> list[dict[str, Any]]:
    """The checks of a conversation's answers, by message id: one card under each."""
    async with services(request).sessionmaker() as db:
        if await ChatStore(db, user.uuid).get_conversation(conversation_id) is None:
            raise HTTPException(
                404, detail={"code": "not_found", "message": "unknown conversation"}
            )
        lang = await _language(db, user, language)
        runs = await check_run.of_conversation(db, user.uuid, conversation_id)
        cards = [await check_run.view(db, user.uuid, r, lang) for r in runs]
    _finish_ended(request, user, cards)
    return cards
