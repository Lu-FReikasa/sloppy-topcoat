"""The typed answer of a proposal card (``proposals.view``), shared by the routes answering one."""

from typing import Any

from topcoat_hub.api.answers import Answer


class SensitivePage(Answer):
    page: str
    why: str


class Proposal(Answer):
    """A proposed action as its card shows it. ``input``, ``result`` and ``preview`` are what the
    capability takes and gave back; ``guide_sensitive`` is there only on a guide's card (use the
    route's ``response_model_exclude_unset``)."""

    id: str
    task_id: str | None
    origin: str
    kind: str
    node: str
    capability: str
    input: dict[str, Any]
    reason: str
    effect: str
    who_notices: str
    way_back: str
    evidence: list[Any]
    preview: str | None
    hash: str
    status: str
    expires_at: str | None
    decided_at: str | None
    result: dict[str, Any] | None
    created_at: str | None
    guide_sensitive: list[SensitivePage] | None = None
