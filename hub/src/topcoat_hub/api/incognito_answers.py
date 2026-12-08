"""The typed answers of the incognito folder (``api/incognito.py``). The turns of a tab live in
memory as the model saw them (text, image references, a vision note) and stay loose maps."""

from typing import Any

from topcoat_hub.api.answers import Answer


class TabOut(Answer):
    """A tab (``incognito.Tab.view``); ``messages`` only where the route shows the turns (the
    routes answer with ``response_model_exclude_unset``). Times are epoch seconds."""

    id: str
    title: str
    internet: bool
    count: int
    created_at: float
    updated_at: float
    messages: list[dict[str, Any]] | None = None


class TabList(Answer):
    tabs: list[TabOut]


class TabAnswered(Answer):
    message: dict[str, Any]
    asked: dict[str, Any]
    tab: TabOut
