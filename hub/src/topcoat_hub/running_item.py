"""One line of "Running now" (D153): a piece of work as a person sees it, never one request."""

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Running:
    """One piece of work. ``stop`` names the route that ends it ({kind, id}), if it can be ended;
    ``reason`` says for what it waits: ``{"code": "node" | "pool" | "machine", …}``; ``step`` what
    it does now: ``{"code": "working" | "loading" | "waking" | "queued", "node": <name or None>}``.
    ``origin``: ``chat`` | ``person`` | ``hub`` (nobody waits for it). ``covers`` are the ids of the
    tasks and conversations whose requests this line stands for; they are not told."""

    kind: str
    ref_id: str
    title: str
    application: str
    since: datetime | None
    nodes: list[str] = field(default_factory=list)
    reason: dict[str, Any] | None = None
    akte: dict[str, str] | None = None
    open: dict[str, Any] = field(default_factory=dict)
    stop: dict[str, str] | None = None
    step: dict[str, Any] | None = None
    origin: str = "person"
    ended: str | None = None  # done | failed | stopped, for half a minute after its end
    percent: int | None = None
    detail: str | None = None  # the raw names behind the line: a model, a capability
    covers: set[str] = field(default_factory=set)

    def told(self) -> dict[str, Any]:
        out = asdict(self)
        del out["covers"]
        return {**out, "since": self.since.isoformat() if self.since else None}


def ids(*some: uuid.UUID | str | None) -> set[str]:
    return {str(i) for i in some if i is not None}
