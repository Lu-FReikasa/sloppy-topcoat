"""What the gateway knows about a piece of work right now: on which nodes it runs, for what it
waits and which step it is in. Read by the Overview's "running now" (``overview_running.py``) and
the work cards of the chat (``order_steps.py``), so both say the same."""

from collections.abc import Iterable
from typing import Any

from topcoat_hub.models import Node

# the entries of the gateway's activity that are no answer yet, and the step they stand for
BEFORE_THE_MODEL = {"waking": "waking", "load": "loading"}


class Queues:
    """The gateway's live view by task: on which nodes it works, and for what it waits."""

    def __init__(self, gateway: Any, nodes: Iterable[Node]) -> None:
        self._busy = gateway.activity()
        self._pool = gateway.pool_waiting_jobs()
        self._slots = {n.name: gateway.waiting_jobs(n.id) for n in nodes}

    def nodes(self, tasks: set[str]) -> list[str]:
        return sorted({b["node"] for b in self._busy if b.get("task_id") in tasks})

    def reason(self, tasks: set[str]) -> dict[str, Any] | None:
        """Why nothing of these tasks runs on a machine now; None when something does, or when
        they wait for no machine (a tool call, the hub's own work)."""
        if self.nodes(tasks):
            return None
        for node, jobs in self._slots.items():
            for ahead, job in enumerate(jobs):
                if job.get("task_id") in tasks:
                    return {"code": "node", "node": node, "ahead": ahead}
        for job in self._pool:
            if job.get("task_id") in tasks:
                return {"code": "pool", "nodes": list(job["nodes"]), "ahead": job["ahead"]}
        return None

    def step(self, tasks: set[str]) -> dict[str, Any]:
        """The step of these tasks: ``{"code": "working" | "loading" | "waking" | "queued",
        "node": <name or None>}``. A model that answers counts before one that is still loaded or a
        machine that is still woken. ``working`` without a node is a tool call or the hub's own
        work."""
        mine = [b for b in self._busy if b.get("task_id") in tasks]
        early = [b for b in mine if b["kind"] in BEFORE_THE_MODEL]
        at_work = [b for b in mine if b["kind"] not in BEFORE_THE_MODEL]
        if at_work:
            return {"code": "working", "node": at_work[0]["node"]}
        if early:
            # a load comes after the wake: the later step is the one that counts
            last = max(early, key=lambda b: (b["kind"] == "load", -b["seconds"]))
            return {"code": BEFORE_THE_MODEL[last["kind"]], "node": last["node"]}
        if reason := self.reason(tasks):
            return {"code": "queued", "node": reason.get("node")}
        return {"code": "working", "node": None}
