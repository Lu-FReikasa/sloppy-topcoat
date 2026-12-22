"""What the gateway knows about a piece of work right now: on which nodes it runs, for what it
waits and which step it is in. Read by the Overview's "running now" (``overview_running.py``) and
the work cards of the chat (``order_steps.py``), so both say the same."""

from collections.abc import Iterable
from typing import Any

from topcoat_hub.models import Node

# the entries of the gateway's activity that are no answer yet, and the step they stand for
BEFORE_THE_MODEL = {"waking": "waking", "load": "loading"}


# what the digester asks for: it has a line of its own
DIGEST_WORK = frozenset({"digest_summary", "digest_check"})


Job = dict[str, Any]


def work_of(job: Job) -> str:
    """The label of the work a request is for; for a load or a wake the work that needs it."""
    return str(job.get("work") or job.get("kind") or "background")


def is_of(job: Job, ids: set[str]) -> bool:
    """Does this request belong to one of these programs, tasks or conversations? A step of a
    program is the program's and one that carries a task is the task's: what it was started from
    does not count. The notes from a chat are no part of its answer."""
    program = job.get("program_id")
    if program and (program in ids or work_of(job) == "block"):
        return program in ids
    if task := job.get("task_id"):
        return task in ids
    return not program and work_of(job) not in DIGEST_WORK and job.get("conversation_id") in ids


class Queues:
    """The gateway's live view by piece of work (its tasks, or its conversation): on which nodes it
    works, and for what it waits."""

    def __init__(self, gateway: Any, nodes: Iterable[Node]) -> None:
        self._busy = gateway.activity()
        self._pool = gateway.pool_waiting_jobs()
        self._slots = {n.name: gateway.waiting_jobs(n.id) for n in nodes}

    def busy(self) -> list[Job]:
        return self._busy

    def nodes(self, tasks: set[str]) -> list[str]:
        return sorted({b["node"] for b in self._busy if is_of(b, tasks)})

    def reason(self, tasks: set[str]) -> dict[str, Any] | None:
        """Why nothing of these tasks runs on a machine now; None when something does, or when
        they wait for no machine (a tool call, the hub's own work)."""
        if self.nodes(tasks):
            return None
        for node, jobs in self._slots.items():
            for ahead, job in enumerate(jobs):
                if is_of(job, tasks):
                    return {"code": "node", "node": node, "ahead": ahead}
        for job in self._pool:
            if is_of(job, tasks):
                return {"code": "pool", "nodes": list(job["nodes"]), "ahead": job["ahead"]}
        return None

    def step(self, tasks: set[str]) -> dict[str, Any]:
        """The step of these tasks: ``{"code": "working" | "loading" | "waking" | "queued",
        "node": <name or None>}``. A model that answers counts before one that is still loaded or a
        machine that is still woken. ``working`` without a node is a tool call or the hub's own
        work."""
        mine = [b for b in self._busy if is_of(b, tasks)]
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

    def rest(self, ids: set[str]) -> list[Job]:
        """The requests that belong to none of these: each with ``seconds`` and ``waits``
        (None: it works), so that no work of a machine stays without a line."""
        out: list[Job] = [{**b, "waits": None} for b in self._busy if not is_of(b, ids)]
        for node, jobs in self._slots.items():
            for ahead, job in enumerate(jobs):
                if not is_of(job, ids):
                    waits = {"code": "node", "node": node, "ahead": ahead}
                    out.append({**job, "waits": waits})
        for job in self._pool:
            if not is_of(job, ids):
                waits = {"code": "pool", "nodes": list(job["nodes"]), "ahead": job["ahead"]}
                out.append({**job, "waits": waits})
        return out
