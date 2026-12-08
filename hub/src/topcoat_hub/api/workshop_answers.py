"""The typed answers of the theme workshop (``api/theme_workshop.py``). A draft theme is a free
document and stays a loose map; a stored theme is ``ui_answers.Theme``."""

from typing import Any

from pydantic import Field

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.ui_answers import Theme


class WorkshopTurn(Answer):
    theme: dict[str, Any]
    applied: bool
    reply: str
    changed: list[str]
    notes: list[str]
    problems: list[str]
    lint: list[str]
    model: str
    calls: int
    ms: int


class ContrastFixed(Answer):
    theme: dict[str, Any]
    changed: list[str]
    lint: list[str]


class WorkshopSaved(Answer):
    """What a save did: stored for everybody (``theme``), filed below a task (``result``,
    ``number``, ``iteration``); keys of a step that did not run are absent or null as before."""

    key: str
    stored: bool
    result: str | None
    iteration: int | None
    theme: Theme | None = None
    number: str | None = None


class WorkshopStart(Answer):
    theme: dict[str, Any]
    lint: list[str]
    from_: str | None = Field(alias="from")  # the result's number or the stored theme's key
