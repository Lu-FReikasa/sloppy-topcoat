"""Cases > New research (the maintainer, 2026-11-13): start a research from the Research
application itself. It runs the shipped block program ``research_report`` (a thorough agent run,
a check, a revision) as a job of its own; the report lands in the application's shelf
(Ablage > Recherchen). Before, a research only started from a chat in Research with the quality
"thorough" — a balanced chat ran a plain check instead and filled the model's context.

Only that one program, only for the person, only with a question: this is not the admin's
blocks API (``api/blocks.py``), which starts any program."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from topcoat_hub import research_chat, research_notice, research_profile
from topcoat_hub.api.research_answers import (
    ResearchRemoved,
    ResearchRun,
    ResearchRuns,
    ResearchStopped,
)
from topcoat_hub.auth import CurrentUser, api_user
from topcoat_hub.blocks.service import BlockError, LiveBlockRun
from topcoat_hub.chat import hub_language
from topcoat_hub.models import User
from topcoat_hub.services import services
from topcoat_hub.ui.access import resolve_access
from topcoat_hub.ui.store import TemplateStore

router = APIRouter(prefix="/api/research")


class StartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=2000)


async def may_research(request: Request, user: CurrentUser) -> None:
    """The person has the Research application (its template is visible to them)."""
    async with services(request).sessionmaker() as db:
        access = await resolve_access(db, user.uuid, user.role)
        for template in await TemplateStore(db).all():
            if template.key == research_profile.APPLICATION and access.workspace_visible(template):
                return
    raise HTTPException(403, {"code": "forbidden", "message": "Research is not yours to use"})


def _service(request: Request) -> Any:
    service = getattr(services(request), "blocks", None)
    if service is None:
        raise HTTPException(503, {"code": "unavailable", "message": "runs are not available"})
    return service


async def _language(request: Request, user: CurrentUser) -> str:
    """The person's GUI language as stored on the hub ("" without one)."""
    async with services(request).sessionmaker() as db:
        account = await db.get(User, user.uuid)
    return (account.language if account else None) or ""


def _view(run: LiveBlockRun, language: str = "") -> dict[str, Any]:
    """A run for the Research page; ``language`` is the person's (stored on the hub), else the
    question's."""
    result = run.result
    question = str(run.inputs.get("question") or "")
    language = language if language in ("de", "en") else hub_language("", question)
    error = result.error or (result.reason if result.status == "failed" else None)
    coded = research_chat.failure_code(error)
    running = not run.finished and result.status == "running"
    return {
        "id": str(run.run_id),
        "question": question,
        "status": "running" if running else result.status,
        "progress": research_chat.progress_line(run, language) if running else None,
        "error": error,
        # the GUI words a known failure in the person's language (G02)
        "error_code": coded[0] if coded else None,
        "error_args": coded[1] if coded else None,
        # the report it filed in the shelf (the last one is the revised report); a run that failed
        # after the research filed its report still leads to it
        "report_id": result.filed[-1]
        if result.filed
        else (str(rid) if (rid := getattr(run.engine.ports, "report_id", None)) else None),
    }


@router.post("/runs", status_code=202, response_model=ResearchRun)
async def start(body: StartBody, request: Request, user: CurrentUser = Depends(api_user)) -> Any:
    await may_research(request, user)
    question = body.question.strip()
    try:
        run = await _service(request).start_function(
            user,
            research_chat.PROGRAM,
            {"question": question},
            # the person wrote it here: a page they name may be fetched, as from a chat (#257)
            person_text=question,
            asked=True,
        )
    except BlockError as exc:
        raise HTTPException(exc.status, {"code": exc.code, "message": exc.message}) from exc
    state = services(request)
    research_notice.watch(state.sessionmaker, state.bus, user.uuid, run)
    return _view(run, await _language(request, user))


@router.get("/runs", response_model=ResearchRuns)
async def listing(request: Request, user: CurrentUser = Depends(api_user)) -> dict[str, Any]:
    """The person's researches the hub still holds: running ones and those that ended a little
    while ago (their reports stay in the shelf for good)."""
    runs = _service(request).runs_of(user.uuid, research_chat.PROGRAM)
    language = await _language(request, user)
    return {"runs": [_view(r, language) for r in runs]}


@router.post("/runs/{run_id}/stop", response_model=ResearchStopped)
async def stop(run_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)) -> Any:
    stopped = await _service(request).stop(user.uuid, run_id)
    if not stopped:
        raise HTTPException(404, {"code": "no_run", "message": "there is no such research"})
    return {"stopped": True}


@router.delete("/runs/{run_id}", response_model=ResearchRemoved)
async def remove(run_id: uuid.UUID, request: Request, user: CurrentUser = Depends(api_user)) -> Any:
    """Take an ended research off the page's list (#622: a failed run is removed by hand instead of
    waiting until the hub drops it). Its report, if it filed one, stays in the shelf."""
    removed = _service(request).forget(user.uuid, run_id, research_chat.PROGRAM)
    if removed is None:
        raise HTTPException(404, {"code": "no_run", "message": "there is no such research"})
    if not removed:
        raise HTTPException(409, {"code": "still_running", "message": "stop the research first"})
    return {"removed": True}
