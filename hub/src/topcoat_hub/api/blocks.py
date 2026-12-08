"""Block programs over HTTP (PRG-00 R3): the catalogue, validation, and runs (admin)."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.api.block_answers import (
    Bindings,
    BlockRun,
    Catalogue,
    ProgramDeleted,
    ProgramEntry,
    ProgramSaved,
    RunStopped,
    Validated,
)
from topcoat_hub.auth import CurrentUser, require_admin
from topcoat_hub.blocks import bindings
from topcoat_hub.blocks import program as prog
from topcoat_hub.blocks.service import BlockError, BlockService, LiveBlockRun
from topcoat_hub.chat_store import get_hub_setting, set_hub_setting
from topcoat_hub.db import get_db
from topcoat_hub.services import services

router = APIRouter(prefix="/api/blocks")

CUSTOM_KEY = bindings.CUSTOM_KEY  # hub_settings: {name: program}
MAX_CUSTOM = 50


async def _custom(db: AsyncSession) -> dict[str, dict[str, Any]]:
    stored = await get_hub_setting(db, CUSTOM_KEY)
    return stored if isinstance(stored, dict) else {}


async def _bindings(db: AsyncSession) -> dict[str, str]:
    stored = await get_hub_setting(db, bindings.BINDINGS_KEY)
    if not isinstance(stored, dict):
        return {}
    return {f: n for f, n in stored.items() if f in bindings.BINDABLE and isinstance(n, str)}


class SaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program: dict[str, Any]


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"detail": {"code": code, "message": message}}, status_code=status)


def _service(request: Request) -> BlockService:
    return services(request).blocks  # type: ignore[no-any-return]


class BindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program: str | None  # a saved program's name; none gives the function its built-in back


class ValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program: dict[str, Any]


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None  # a program that ships
    program: dict[str, Any] | None = None  # or one written out
    inputs: dict[str, Any]


def _title(name: str, program: dict[str, Any]) -> str:
    """The program's title, or its name where it has none (or a stored one that is no text)."""
    title = program.get("title")
    return title if isinstance(title, str) else name


def _view(run: LiveBlockRun, full: bool = False) -> dict[str, Any]:
    result = run.result
    out: dict[str, Any] = {
        "id": str(run.run_id),
        "program": run.program["name"],
        "status": "running" if not run.finished and result.status == "running" else result.status,
        "error": result.error,
        "reason": result.reason,
        "notes": result.notes,
        "filed": result.filed,
        "variables": {
            k: v if isinstance(v, str | dict | list) else str(v) for k, v in result.vars.items()
        },
        "authors": result.authors,
    }
    if full:
        out["steps"] = result.steps
    else:
        out["step_count"] = len(result.steps)
    return out


@router.get("/catalogue", response_model=Catalogue)
async def get_catalogue(_user: CurrentUser = Depends(require_admin)) -> Any:
    return prog.catalogue()


@router.get("/programs", response_model=list[ProgramEntry], response_model_exclude_unset=True)
async def list_programs(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_admin),
) -> Any:
    """The programs that ship (read only: copy one to change it) and the ones saved here; a
    function that ships names the saved copy bound to it, a saved one the functions it serves."""
    bound = await _bindings(db)
    shipped = [
        {
            "name": n,
            "title": _title(n, p),
            "inputs": p["inputs"],
            "program": p,
            "builtin": True,
            "bindable": n in bindings.BINDABLE,
            "bound": bound.get(n),
        }
        for n, p in _service(request).programs().items()
    ]
    saved = [
        {
            "name": n,
            "title": _title(n, p),
            "inputs": p["inputs"],
            "program": p,
            "builtin": False,
            "serves": bindings.bound_to(n, bound),
        }
        for n, p in sorted((await _custom(db)).items())
    ]
    return shipped + saved


@router.put("/programs/{name}", response_model=ProgramSaved)
async def save_program(
    name: str,
    body: SaveRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_admin),
) -> Any:
    if name in _service(request).programs():
        return _error(
            409, "builtin", "a program that ships is not changed: save a copy under another name"
        )
    try:
        checked = prog.validate(body.program)
    except prog.ProgramError as exc:
        return _error(422, "invalid_program", str(exc))
    if checked["name"] != name:
        return _error(
            422, "invalid_program", "the name in the program must be the name in the path"
        )
    for function in bindings.bound_to(name, await _bindings(db)):
        try:
            bindings.check_fits(function, checked)
        except prog.ProgramError as exc:
            return _error(409, "bound", f"{name} is bound to {function}: {exc}")
    custom = await _custom(db)
    if name not in custom and len(custom) >= MAX_CUSTOM:
        return _error(409, "too_many", f"at most {MAX_CUSTOM} saved programs")
    await set_hub_setting(db, CUSTOM_KEY, {**custom, name: checked})
    await db.commit()
    return {"saved": name, "program": checked}


@router.delete("/programs/{name}", response_model=ProgramDeleted)
async def delete_program(
    name: str,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_admin),
) -> Any:
    custom = await _custom(db)
    if name not in custom:
        return _error(404, "no_program", f"there is no saved program {name!r}")
    serves = bindings.bound_to(name, await _bindings(db))
    if serves:
        return _error(
            409, "bound", f"{name} is bound to {', '.join(serves)}: give it the built-in back first"
        )
    del custom[name]
    await set_hub_setting(db, CUSTOM_KEY, custom or None)
    await db.commit()
    return {"deleted": name}


@router.get("/bindings", response_model=Bindings)
async def get_bindings(
    db: AsyncSession = Depends(get_db), _user: CurrentUser = Depends(require_admin)
) -> Any:
    """Which saved program each function runs (D115, X3); a function not named runs its
    built-in."""
    return {"bindable": list(bindings.BINDABLE), "bindings": await _bindings(db)}


@router.put("/bindings/{function}", response_model=Bindings)
async def bind(
    function: str,
    body: BindRequest,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_admin),
) -> Any:
    """Bind a function to a saved program that fits it, or (``program: null``) give it back its
    built-in."""
    if function not in bindings.BINDABLE:
        return _error(
            404, "not_bindable", f"{function!r} cannot be bound: {', '.join(bindings.BINDABLE)}"
        )
    current = await _bindings(db)
    if body.program is None:
        current.pop(function, None)
    else:
        program = (await _custom(db)).get(body.program)
        if program is None:
            return _error(404, "no_program", f"there is no saved program {body.program!r}")
        try:
            bindings.check_fits(function, program)
        except prog.ProgramError as exc:
            return _error(422, "does_not_fit", str(exc))
        current[function] = body.program
    await set_hub_setting(db, bindings.BINDINGS_KEY, current or None)
    await db.commit()
    return {"bindable": list(bindings.BINDABLE), "bindings": current}


@router.post("/validate", response_model=Validated, response_model_exclude_unset=True)
async def validate_program(
    body: ValidateRequest, _user: CurrentUser = Depends(require_admin)
) -> Any:
    try:
        return {"ok": True, "program": prog.validate(body.program)}
    except prog.ProgramError as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/runs", status_code=202, response_model=BlockRun, response_model_exclude_unset=True)
async def start_run(
    body: RunRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_admin),
) -> Any:
    service = _service(request)
    program = body.program
    if body.name is not None:
        program = service.programs().get(body.name) or (await _custom(db)).get(body.name)
        if program is None:
            return _error(404, "no_program", f"there is no program {body.name!r}")
    if program is None:
        return _error(422, "invalid_input", "name or program is required")
    try:
        run = service.start(user, program, body.inputs)
    except BlockError as exc:
        return _error(exc.status, exc.code, exc.message)
    return _view(run)


@router.get("/runs/{run_id}", response_model=BlockRun, response_model_exclude_unset=True)
async def get_run(
    run_id: uuid.UUID, request: Request, user: CurrentUser = Depends(require_admin)
) -> Any:
    run = _service(request).get(user.uuid, run_id)
    if run is None:
        return _error(
            404, "no_run", "there is no such run (it may be gone: runs are kept for a while)"
        )
    return _view(run, full=True)


@router.post("/runs/{run_id}/stop", response_model=RunStopped)
async def stop_run(
    run_id: uuid.UUID, request: Request, user: CurrentUser = Depends(require_admin)
) -> Any:
    if not await _service(request).stop(user.uuid, run_id):
        return _error(409, "not_running", "this run is not going on")
    return {"stopped": True}
