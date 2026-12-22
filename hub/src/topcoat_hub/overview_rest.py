"""The rest of "Running now" (D153): what the machines do that belongs to no task, program or answer
of the person. The hub's own work (the memory, the search index, second looks), requests over the
API, a model that is loaded for nobody the hub can name, and what a node runs on its own. Nothing a
machine does stays without a line: a kind of work without a name is listed as unknown."""

import uuid
from collections.abc import Collection, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import work_names
from topcoat_hub.models import AgentTask, Conversation, Node
from topcoat_hub.running_item import Running
from topcoat_hub.work_queues import BEFORE_THE_MODEL, Job, work_of

FOREIGN = "foreign"


def _uuids(jobs: Iterable[Job], key: str) -> set[uuid.UUID]:
    out = set()
    for job in jobs:
        try:
            out.add(uuid.UUID(str(job.get(key))))
        except ValueError:
            continue
    return out


async def _owners(db: AsyncSession, jobs: list[Job]) -> dict[str, uuid.UUID]:
    """Whose the tasks and conversations of these requests are."""
    out: dict[str, uuid.UUID] = {}
    for table, key in ((AgentTask, "task_id"), (Conversation, "conversation_id")):
        if wanted := _uuids(jobs, key):
            rows = await db.execute(select(table.id, table.user_id).where(table.id.in_(wanted)))
            out |= {str(row): owner for row, owner in rows.all()}
    return out


def _owner(job: Job, owners: dict[str, uuid.UUID]) -> uuid.UUID | None:
    keys = ("program_id", "task_id", "conversation_id")
    return next((owners[i] for k in keys if (i := job.get(k)) in owners), None)


def _since(jobs: list[Job]) -> datetime:
    longest = max(int(j.get("seconds") or 0) for j in jobs)
    return datetime.now(UTC) - timedelta(seconds=longest)


def _line(label: str, jobs: list[Job], lang: str) -> Running:
    """All requests of one kind are one line."""
    working = [j for j in jobs if j["waits"] is None]
    models = sorted({str(j["model"]) for j in jobs if j.get("model")})
    first = working[0] if working else jobs[0]
    if at_work := [j for j in working if j.get("kind") not in BEFORE_THE_MODEL]:
        first = at_work[0]  # a model that answers counts before one that is still loaded
    code = BEFORE_THE_MODEL.get(str(first.get("kind")), "working") if working else "queued"
    return Running(
        "chore",
        label,
        work_names.of(label, lang),
        "",
        _since(working or jobs),
        nodes=sorted({j["node"] for j in working}),
        reason=None if working else jobs[0]["waits"],
        step={"code": code, "node": first.get("node") or (jobs[0]["waits"] or {}).get("node")},
        origin="hub" if work_names.background(label) else "person",
        # what somebody else's work is stays theirs, the model too
        detail=", ".join(models) or None if label != FOREIGN else None,
    )


async def rest(
    db: AsyncSession,
    user_id: uuid.UUID,
    lang: str,
    jobs: list[Job],
    told: Collection[str],
    everything: bool,
    programs: dict[str, uuid.UUID],
) -> list[Running]:
    """One line per kind of the requests no other line stands for. A request that is over within a
    second gets none, or the list would flicker. ``told``: kinds that have a line already;
    ``programs``: whose the running programs are. Only ``everything``
    (an admin) shows what belongs to nobody or to somebody else."""
    jobs = [j for j in jobs if j["waits"] is not None or int(j.get("seconds") or 0) >= 1]
    owners = programs | (await _owners(db, jobs) if jobs else {})
    kinds: dict[str, list[Job]] = {}
    for job in jobs:
        owner = _owner(job, owners)
        if owner != user_id and not everything:
            continue
        other = owner is not None and owner != user_id
        label = FOREIGN if other else work_of(job)
        if other or label not in told:
            kinds.setdefault(label, []).append(job)
    return [_line(label, some, lang) for label, some in kinds.items()]


async def nodes_own(db: AsyncSession, state: Any, nodes: list[Node], lang: str) -> list[Running]:
    """What the nodes run on their own: a measurement, a download, a model sent to another node
    (one line for both ends)."""
    await state.nodes.seed_work(db, [n.id for n in nodes])
    now = datetime.now(UTC)
    models = state.transfers.active_models()
    out: dict[str, Running] = {}
    for node in nodes:
        for work in state.nodes.work.work(node.id, now, models):
            kind, model = work["kind"], work.get("model")
            ref = work.get("transfer_id") or f"{node.name}:{model or work.get('benchmark_id')}"
            entry = out.setdefault(
                f"{kind}:{ref}",
                Running(
                    "node",
                    f"{kind}:{ref}",
                    work_names.of(kind, lang),
                    "",
                    now - timedelta(seconds=work["seconds"]),
                    step={"code": "working", "node": node.name},
                    percent=work.get("percent"),
                    detail=model,
                ),
            )
            entry.nodes = sorted({*entry.nodes, node.name})
    return list(out.values())
