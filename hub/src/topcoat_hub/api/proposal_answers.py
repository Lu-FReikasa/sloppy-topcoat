"""The typed answer of a proposal card (``proposals.view``), shared by the routes answering one."""

from typing import Any

from topcoat_hub.api.answers import Answer


class SensitivePage(Answer):
    page: str
    why: str


class RestartPeer(Answer):
    name: str | None
    state: str | None


class RestartTarget(Answer):
    """A restart's target as the node showed it when the card was made (D132 section 6)."""

    at: str
    container: str | None = None
    image: str | None = None
    state: str | None = None
    started_at: str | None = None
    restart_count: int | None = None
    networks: list[str] | None = None
    compose_project: str | None = None
    peers: list[RestartPeer] | None = None
    unavailable: str | None = None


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
    target: RestartTarget | None = None
    hash: str
    status: str
    expires_at: str | None
    decided_at: str | None
    result: dict[str, Any] | None
    created_at: str | None
    guide_sensitive: list[SensitivePage] | None = None
