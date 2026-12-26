"""The typed answers of the tool node routes (``api/tools.py``). What a node offers and what a
capability answers are the node's own data and stay loose."""

from typing import Any

from topcoat_hub.api.answers import Answer


class CapabilityNode(Answer):
    id: str
    name: str
    roles: list[str]


class NodeCapabilities(Answer):
    node: CapabilityNode
    offered: list[dict[str, Any]]  # the capability descriptions of the node's last inventory
    enabled: list[str]
    usable: list[str]
    named_only: list[str]  # offered, but not covered by a grant for "*"
    grants: list[str]


class CapabilityResult(Answer):
    """A capability call that ran: ``output`` when it worked, ``error`` when the node refused; the
    keys that belong to the other case are absent (``response_model_exclude_unset``)."""

    ok: bool
    call_id: int | None
    capability: str
    output: Any = None
    error: dict[str, Any] | None = None
    bytes: int | None = None
    duration_ms: Any = None  # the node's own count when it sends one
    at: Any = None


class UserGrants(Answer):
    user_id: str
    user: str
    capabilities: list[str]


class GrantsSet(Answer):
    user_id: str
    capabilities: list[str]


class ToolCallOut(Answer):
    """An audited tool call (``tools.call_view``)."""

    id: int
    user_id: str
    user: str | None
    node_id: str | None
    node: str
    capability: str
    input: dict[str, Any]
    via: str
    ok: bool
    code: str | None
    error: str | None
    output_bytes: int
    output_excerpt: str | None
    duration_ms: int | None
    created_at: str | None
