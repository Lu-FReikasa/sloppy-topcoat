"""The typed answers of the project templates (``api/project_export.py``). A template's content is
a stored document and stays a loose map; the export itself is a file (JSON or a zip)."""

from typing import Any

from topcoat_hub.api.answers import Answer


class TemplateOut(Answer):
    """A project template (``project_templates.view``); ``content`` only where the route shows the
    whole template (the routes answer with ``response_model_exclude_unset``)."""

    id: str
    name: str
    description: str
    nodes: int
    has_dates: bool
    created_at: str | None
    content: dict[str, Any] | None = None


class TemplateList(Answer):
    templates: list[TemplateOut]
