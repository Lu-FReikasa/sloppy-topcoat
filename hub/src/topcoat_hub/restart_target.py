"""What a restart card shows about its target as it is now (D132 section 6): the container's image,
state, start time and compose project with the project's other containers, read from the node when
the card is made. The facts are for the person's decision only: they are not part of the action or
its checks, which run again on the node when the person clicks. The card's hash covers them, like
everything else the card shows, so a stored target changed later does not run."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from topcoat_hub.tools import Caller, ToolError, ToolService

log = logging.getLogger(__name__)

RESTARTS = frozenset({"docker.restart", "compose.restart"})
MAX_PEERS = 20
MAX_WHY = 300  # the node's own error text, shown on the card as data


def _text(v: Any, limit: int = 200) -> str | None:
    return str(v)[:limit] if isinstance(v, str) and v else None


def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


async def _read(
    tools: ToolService, caller: Caller, node_id: uuid.UUID, cap: str, args: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        run = await tools.invoke(caller, node_id, cap, args, quiet=True)
    except ToolError as exc:
        return None, exc.message[:MAX_WHY]
    except Exception:
        log.exception("restart card: reading %s failed", cap)
        return None, "the node could not be read"
    out = run.get("output") if run.get("ok") else None
    if not isinstance(out, dict):
        err = run.get("error")
        why = err.get("message") if isinstance(err, dict) else None
        return None, str(why or "the node could not be read")[:MAX_WHY]
    return out, None


def _peers(listing: dict[str, Any] | None, project: str | None) -> list[dict[str, Any]]:
    if not listing or not project:
        return []
    found = [
        {"name": _text(c.get("name"), 128), "state": _text(c.get("state"), 20)}
        for c in _list(listing.get("containers"))
        if isinstance(c, dict) and c.get("compose_project") == project
    ]
    return sorted((p for p in found if p["name"]), key=lambda p: p["name"] or "")[:MAX_PEERS]


async def collect(
    tools: ToolService,
    caller: Caller,
    node_id: uuid.UUID,
    capability: str,
    tool_input: dict[str, Any],
) -> dict[str, Any] | None:
    """The target's facts for a restart card, or ``None`` for other actions. A read that fails is
    named in ``unavailable``: the card then says what it could not show, the action stays as it
    is."""
    if capability not in RESTARTS:
        return None
    target: dict[str, Any] = {"at": datetime.now(UTC).isoformat()}
    project: str | None
    if capability == "docker.restart":
        name = str(tool_input.get("container", ""))
        ins, why = await _read(tools, caller, node_id, "docker.inspect", {"container": name})
        if ins is None:
            target["unavailable"] = why
            return target
        raw_state = ins.get("state")
        state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
        target.update(
            {
                "container": _text(ins.get("name"), 128),
                "image": _text(ins.get("image")),
                "state": _text(state.get("status"), 20),
                "started_at": _text(state.get("started_at"), 40),
                "restart_count": ins.get("restart_count")
                if isinstance(ins.get("restart_count"), int)
                else None,
                "networks": [n[:128] for n in _list(ins.get("networks")) if isinstance(n, str)][
                    :10
                ],
            }
        )
        project = _text(ins.get("compose_project"), 128)
    else:
        project = _text(tool_input.get("project"), 128)
    target["compose_project"] = project
    if project:
        listing, why = await _read(
            tools, caller, node_id, "docker.ps", {"all": True, "detail": True}
        )
        if listing is None:
            target["unavailable"] = why
        peers = _peers(listing, project)
        if capability == "docker.restart":
            peers = [p for p in peers if p["name"] != target.get("container")]
        target["peers"] = peers
    return target
