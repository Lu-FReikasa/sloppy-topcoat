"""The typed answers of the inventory (``api/inventory.py``): per node what runs there and how old
that knowledge is (``inventory.InventoryService.view``). What the node reported about its host and
an item's detail stay loose maps."""

from typing import Any

from topcoat_hub.api.answers import Answer


class InventoryNodeRef(Answer):
    id: str
    name: str


class Section(Answer):
    """One part of the look (containers, services, ...) as the node read it last."""

    state: str
    error: Any  # the node's word, stored as it came
    read_at: str | None
    age_seconds: int | None
    truncated: bool
    current: bool


class Item(Answer):
    kind: str  # container | service
    name: str
    state: str
    since: str
    first_seen: str
    last_seen: str
    gone: bool
    gone_at: str | None
    detail: dict[str, Any]


class ComposeProject(Answer):
    kind: str
    name: str
    state: str
    services: int
    running: int
    containers: list[str]


class Can(Answer):
    """What this caller may do on the node right now: read logs, propose a restart."""

    read: list[str]
    change: list[str]


class NodeInventory(Answer):
    node: InventoryNodeRef
    online: bool
    status: str
    error: str | None
    attempted_at: str | None
    collected_at: str | None
    age_seconds: int | None
    stale: bool
    current: bool
    sections: dict[str, Section]
    host: dict[str, Any] | None
    containers: list[Item]
    services: list[Item]
    compose: list[ComposeProject]
    can: Can


class InventoryOverview(Answer):
    nodes: list[NodeInventory]
    stale_after_seconds: float
