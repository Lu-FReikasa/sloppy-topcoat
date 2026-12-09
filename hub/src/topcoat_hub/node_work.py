"""What each node is busy with on its own, beside the hub's requests (#831).

The gateway knows the requests and loads it sent itself (``Gateway.activity``). A node also works
on things that hold no served model: a benchmark runs its own measuring process, a download or a
direct transfer moves a file. Those are known only from the node's events, so this tracker follows
them as they arrive (``NodeService.record_event``) and keeps only what runs now.

After a hub restart the tracker is empty: the overview seeds each node once from its newest stored
events (:meth:`NodeWorkTracker.seed`). Events may come in out of order (a seed after a live event),
so each entry keeps the time of its event and an older event never overwrites a newer one.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

# the event kinds this tracker reads (the seed asks the database for these only)
KINDS = (
    "benchmark_started",
    "benchmark_progress",
    "benchmark_result",
    "benchmark_error",
    "benchmark_finished",
    "download_progress",
    "transfer_progress",
)

# The node ends a benchmark after 2 h (background.go); a "running" mark older than this was lost
# (a node restarted during a benchmark never sends benchmark_finished). The web uses the same.
BENCHMARK_STALE = timedelta(hours=2.5)
# a running download or transfer reports about every 2 s; silence this long means it is gone
PROGRESS_STALE = timedelta(minutes=5)
# finished benchmark ids remembered per node, so a late seed cannot bring one back
_ENDED_KEEP = 8


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


@dataclass
class _Benchmark:
    id: str
    since: datetime
    models: list[str]
    quick: bool
    at: datetime  # the newest event of this benchmark
    model: str | None = None
    backend: str | None = None
    threads: int | None = None
    run: int | None = None
    runs: int | None = None
    results: int = 0
    failures: int = 0


@dataclass
class _Progress:
    """A download or transfer: its newest progress event. One that ended stays as a mark for a
    while, so an older "running" (a seed after a live end) does not bring it back."""

    at: datetime
    since: datetime
    done: int | None
    total: int | None
    rate: int | None = None
    role: str | None = None
    running: bool = True


def _prune(entries: dict[Any, _Progress], at: datetime) -> None:
    """Drop the marks of what ended long before ``at`` (one entry per transfer id would grow)."""
    for key in [k for k, p in entries.items() if not p.running and at - p.at > PROGRESS_STALE]:
        del entries[key]


@dataclass
class _NodeWork:
    bench: _Benchmark | None = None
    ended: list[str] = field(default_factory=list)
    # downloads by (kind, model), transfers by transfer id
    downloads: dict[tuple[str, str], _Progress] = field(default_factory=dict)
    transfers: dict[str, _Progress] = field(default_factory=dict)


def _percent(done: int | None, total: int | None) -> int | None:
    if done is None or not total or total <= 0:
        return None
    return max(0, min(100, int(done * 100 / total)))


class NodeWorkTracker:
    """The benchmark, downloads and transfers running on each node, from its events."""

    def __init__(self) -> None:
        self._nodes: dict[uuid.UUID, _NodeWork] = {}
        self._seeded: set[uuid.UUID] = set()

    def _of(self, node_id: uuid.UUID) -> _NodeWork:
        return self._nodes.setdefault(node_id, _NodeWork())

    # --- events ------------------------------------------------------------------------------

    def observe(self, node_id: uuid.UUID, kind: str, data: dict[str, Any], at: datetime) -> None:
        """Take one node event (live or from the seed) into account."""
        if kind.startswith("benchmark_"):
            self._benchmark(self._of(node_id), kind, data, at)
        elif kind == "download_progress":
            self._download(self._of(node_id), data, at)
        elif kind == "transfer_progress":
            self._transfer(self._of(node_id), data, at)

    def _benchmark(self, w: _NodeWork, kind: str, data: dict[str, Any], at: datetime) -> None:
        bid = _str(data.get("benchmark_id"))
        if bid is None or bid in w.ended:
            return
        if kind == "benchmark_finished":
            w.ended = [*w.ended, bid][-_ENDED_KEEP:]
            if w.bench is not None and w.bench.id == bid:
                w.bench = None
            return
        if kind == "benchmark_started":
            if w.bench is not None and w.bench.since > at:
                return  # an older benchmark than the one known
            if w.bench is None or w.bench.id != bid:
                models = data.get("models")
                w.bench = _Benchmark(
                    id=bid,
                    since=at,
                    models=[m for m in models if isinstance(m, str)]
                    if isinstance(models, list)
                    else [],
                    quick=data.get("quick") is True,
                    at=at,
                )
            else:
                w.bench.since = at
            return
        b = w.bench
        if b is None or b.id != bid:
            return  # a run of a benchmark whose start is not known (or an older one)
        if kind == "benchmark_progress":
            if at < b.at and b.run is not None:
                return
            b.model = _str(data.get("model"))
            b.backend = _str(data.get("backend"))
            b.threads = _int(data.get("threads"))
            b.run = _int(data.get("run"))
            b.runs = _int(data.get("runs"))
        elif kind == "benchmark_result":
            b.results += 1
        elif kind == "benchmark_error":
            b.failures += 1
        b.at = max(b.at, at)

    def _download(self, w: _NodeWork, data: dict[str, Any], at: datetime) -> None:
        model = _str(data.get("model"))
        if model is None:
            return
        key = (_str(data.get("kind")) or "model", model)
        known = w.downloads.get(key)
        if known is not None and known.at > at:
            return
        _prune(w.downloads, at)
        if data.get("status") != "running":
            w.downloads[key] = _Progress(at=at, since=at, done=None, total=None, running=False)
            return
        w.downloads[key] = _Progress(
            at=at,
            since=known.since if known is not None and known.running else at,
            done=_int(data.get("downloaded_bytes")),
            total=_int(data.get("total_bytes")),
            rate=_int(data.get("bytes_per_second")),
        )

    def _transfer(self, w: _NodeWork, data: dict[str, Any], at: datetime) -> None:
        tid = _str(data.get("transfer_id"))
        if tid is None:
            return
        known = w.transfers.get(tid)
        if known is not None and known.at > at:
            return
        _prune(w.transfers, at)
        if data.get("status") != "running":
            w.transfers[tid] = _Progress(at=at, since=at, done=None, total=None, running=False)
            return
        w.transfers[tid] = _Progress(
            at=at,
            since=known.since if known is not None and known.running else at,
            done=_int(data.get("transferred_bytes")),
            total=_int(data.get("total_bytes")),
            role=_str(data.get("role")),
        )

    # --- seed after a restart ----------------------------------------------------------------

    def seeded(self, node_id: uuid.UUID) -> bool:
        return node_id in self._seeded

    def claim_seed(self, node_id: uuid.UUID) -> bool:
        """True once per node: the caller reads its stored events and calls :meth:`seed` (or
        :meth:`release_seed` when the read failed, so a later overview tries again)."""
        if node_id in self._seeded:
            return False
        self._seeded.add(node_id)
        return True

    def release_seed(self, node_id: uuid.UUID) -> None:
        self._seeded.discard(node_id)

    def seed(self, node_id: uuid.UUID, events: list[tuple[str, dict[str, Any], datetime]]) -> None:
        """The node's newest stored events (any order): taken in oldest first, once per node."""
        self._seeded.add(node_id)
        for kind, data, at in sorted(events, key=lambda e: e[2]):
            self.observe(node_id, kind, data, at)

    # --- the view ----------------------------------------------------------------------------

    def work(
        self,
        node_id: uuid.UUID,
        now: datetime,
        transfer_models: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """What runs on the node now, benchmark first: one dict per piece, with ``kind``
        (``benchmark``, ``download``, ``transfer``) and ``seconds`` since it started.
        ``transfer_models`` names the model of a transfer id (the hub's transfer rows)."""
        w = self._nodes.get(node_id)
        if w is None:
            return []
        out: list[dict[str, Any]] = []
        b = w.bench
        if b is not None and now - b.since <= BENCHMARK_STALE:
            item: dict[str, Any] = {
                "kind": "benchmark",
                "benchmark_id": b.id,
                "models": b.models,
                "quick": b.quick,
                "seconds": max(0, int((now - b.since).total_seconds())),
                "results": b.results,
                "failures": b.failures,
            }
            for key in ("model", "backend", "threads", "run", "runs"):
                value = getattr(b, key)
                if value is not None:
                    item[key] = value
            out.append(item)
        for (dkind, model), p in sorted(w.downloads.items()):
            if not p.running or now - p.at > PROGRESS_STALE:
                continue
            d: dict[str, Any] = {
                "kind": "download",
                "model": model,
                "download_kind": dkind,
                "seconds": max(0, int((now - p.since).total_seconds())),
                "done_bytes": p.done,
                "total_bytes": p.total,
                "percent": _percent(p.done, p.total),
            }
            if p.rate is not None:
                d["bytes_per_second"] = p.rate
            out.append(d)
        for tid, p in sorted(w.transfers.items()):
            if not p.running or now - p.at > PROGRESS_STALE:
                continue
            t: dict[str, Any] = {
                "kind": "transfer",
                "transfer_id": tid,
                "role": p.role or "receive",
                "seconds": max(0, int((now - p.since).total_seconds())),
                "done_bytes": p.done,
                "total_bytes": p.total,
                "percent": _percent(p.done, p.total),
            }
            if (named := (transfer_models or {}).get(tid)) is not None:
                t["model"] = named
            out.append(t)
        return out
