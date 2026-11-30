"""The hub gives the word for a resident's reload (D129, R2 step 2).

A node in hub mode (``config.pressure.reload_by: "hub"``) measures whether a resident could be
loaded again, but does not load it: it sends ``reload_ready {model, free_mb, since}`` and asks
again every ``reload_after_seconds`` while it stays ready. The keeper answers with
``models.load`` only when

* no live lease on that node holds another model (a running agent run keeps its room, A2-06),
* no pinned run waits for room on that node (#263), and
* the model is still a resident there with ``auto_reload`` (a manual unload clears it).

Otherwise it does nothing; the node asks again later. When a lease ends, the keeper loads the
model the node last said was ready, if that was recent, the node is still ``available`` and the
node's flap guard has not paused the model since (``auto_reload_paused``): a pause means the
model was loaded since the ask, so the node no longer holds that ask, takes the hub's load as a
manual one and would lift the pause. A load that answers an open ask is an automatic reload.

Only a node that announced ``features: ["hub_reload"]`` in its hello is switched to hub mode, and
only in the config the hub sends to that session (:func:`session_config`): the stored config
keeps no ``reload_by``, so an older node agent never sees the field.
"""

from __future__ import annotations

import copy
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from topcoat_hub.models import Node
from topcoat_hub.protocol import config_hash

log = logging.getLogger(__name__)

FEATURE_HUB_RELOAD = "hub_reload"
EVENT_RELOAD_READY = "reload_ready"
EVENT_RELOAD_PAUSED = "auto_reload_paused"
# a reload_ready older than this no longer says that the model fits: the node asks every
# reload_after_seconds (60 by default) while it does, so two missed questions mean it stopped
READY_FRESH_SECONDS = 150.0


def session_config(
    config: dict[str, Any], features: frozenset[str] | set[str]
) -> tuple[dict[str, Any], str | None]:
    """The config to send to a session: hub mode for a node that offers it. Returns the config
    and its hash when it differs from the stored one, else ``(config, None)``. A ``reload_by``
    set by hand in the stored config is kept."""
    if FEATURE_HUB_RELOAD not in features:
        return config, None
    pressure = config.get("pressure")
    if isinstance(pressure, dict) and "reload_by" in pressure:
        return config, None
    out = copy.deepcopy(config)
    out.setdefault("pressure", {})["reload_by"] = "hub"
    return out, config_hash(out)


def _resident(config: dict[str, Any] | None, model: str) -> dict[str, Any] | None:
    for r in (config or {}).get("residents") or []:
        if isinstance(r, dict) and r.get("model") == model:
            return r
    return None


class ResidentKeeper:
    def __init__(self, gateway: Any) -> None:
        self.gateway = gateway
        # node -> (model, monotonic time of its last reload_ready)
        self._ready: dict[uuid.UUID, tuple[str, float]] = {}
        # (node, model) -> end of the node's flap-guard pause (auto_reload_paused.until)
        self._paused: dict[tuple[uuid.UUID, str], datetime] = {}

    def forget(self, node_id: uuid.UUID) -> None:
        """The node went away: what it said no longer holds."""
        self._ready.pop(node_id, None)

    def on_paused(self, node_id: uuid.UUID, data: dict[str, Any]) -> None:
        """The node's flap guard paused a model's automatic reloads: an earlier reload_ready for
        it no longer holds, and the hub does not load it on its own until the pause ends."""
        model = str(data.get("model") or "")
        if not model:
            return
        ready = self._ready.get(node_id)
        if ready is not None and ready[0] == model:
            self._ready.pop(node_id, None)
        try:
            until = datetime.fromisoformat(str(data.get("until") or "").replace("Z", "+00:00"))
        except ValueError:
            return
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        self._paused[(node_id, model)] = until

    def paused(self, node_id: uuid.UUID, model: str) -> bool:
        until = self._paused.get((node_id, model))
        if until is None:
            return False
        if until <= datetime.now(UTC):
            self._paused.pop((node_id, model), None)
            return False
        return True

    async def on_ready(self, node_id: uuid.UUID, data: dict[str, Any]) -> bool:
        """A node says a resident could be loaded now. Returns True when it was loaded."""
        model = str(data.get("model") or "")
        if not model:
            return False
        self._ready[node_id] = (model, time.monotonic())
        return await self._consider(node_id, model)

    async def on_lease_end(self, node_name: str) -> bool:
        """A lease on ``node_name`` ended: load what the node last said was ready, if recent."""
        for node_id, (model, at) in list(self._ready.items()):
            if time.monotonic() - at > READY_FRESH_SECONDS:
                continue
            node = await self._node(node_id)
            if node is None or node.name != node_name:
                continue
            if node.state != "available":
                # yielded, paused for local use, asleep or gaming since it asked: its word is old
                log.info(
                    "node %s is %s: %s not loaded after the lease", node.name, node.state, model
                )
                return False
            return await self._consider(node_id, model)
        return False

    async def _node(self, node_id: uuid.UUID) -> Node | None:
        async with self.gateway.sessionmaker() as db:
            return await db.get(Node, node_id)

    async def _consider(self, node_id: uuid.UUID, model: str) -> bool:
        node = await self._node(node_id)
        if node is None:
            return False
        if self.paused(node_id, model):
            log.info("node %s: automatic reloads of %s are paused", node.name, model)
            return False
        resident = _resident(node.config, model)
        if resident is None or resident.get("auto_reload", True) is not True:
            log.info("node %s: %s is ready but no auto-reloading resident", node.name, model)
            return False
        why = self.gateway.resident_blocked(node.name, model)
        if why:
            log.info("node %s: %s not reloaded (%s); the node asks again", node.name, model, why)
            return False
        if await self.gateway.load_resident(node_id, node.name, model):
            self._ready.pop(node_id, None)
            return True
        return False
