"""The typed answers of the inbox (``api/inbox.py``). An item's ``ref`` (where it points in its
application) is stored JSON and stays a loose map."""

from typing import Any

from topcoat_hub.api.answers import Answer


class InboxItemOut(Answer):
    """An inbox item (``inbox.item_view``)."""

    id: str
    application: str
    kind: str
    title: str
    summary: str
    ref: dict[str, Any]
    urgent: bool
    unresolved: bool
    read: bool
    group: str
    created_at: str | None
    read_at: str | None
    resolved_at: str | None


class InboxCounts(Answer):
    unread: int
    urgent: int
    applications: dict[str, int]


class InboxListing(Answer):
    items: list[InboxItemOut]
    counts: InboxCounts


class ReadAll(Answer):
    read: int
