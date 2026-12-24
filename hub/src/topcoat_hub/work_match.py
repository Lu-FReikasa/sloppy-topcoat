"""Which waiting work starts where: the one choosing rule of the hub's work list (D143, step S1).

:func:`match` is a pure function. It gets every job that waits and every place there is, on all
nodes, and says which job starts on which place now. It reads no database, no node and no clock,
so each rule below can be tested by itself. Nothing calls it yet: the steps after this one put
the gateway, the block steps and the agent turns on it, behind a switch.

* A :class:`Job` says what it needs, never where it runs.
* A :class:`Place` is one free or taken slot of a loaded model, a model a node can load, or one run
  of a workshop runner. The caller lists only places of nodes that take work now: a node that
  sleeps or runs a game has none, and a model a lease keeps loaded is no model a load may push out.

The rules, in this order:

1. **Allowed and able.** The kind, the model (a family, or the exact file of a pin), the node, the
   context and the weight fit, and nothing the job waits for is unfinished.
2. **Most important first**: realtime > high > normal > low. Waiting raises a job one level every
   ``aging_seconds``, up to high: work that waited never comes before a voice that talks now. Among
   equals the person who holds the fewest places of that kind goes first, then arrival. So one
   person takes every place only while nobody else waits.
3. **The best place for it**: the first family of its list that has a place, then the loaded place
   on the node it would like to stay on, then a light node for light work (which does not load a
   model there for longer than a free place on a strong node would take), then the earliest
   expected finish, then the order of its nodes. A free place beats a better one that is taken,
   unless the job says ``wait_for_best``.
4. **Low work keeps out of the way.** It pushes no loaded model out, and it does not start on a node
   where more important work runs or waits. Waiting long lifts the second rule, never the first.
   A check pushes no model out either, whatever its priority (D86): ``free_memory_only``.

A job that cannot start does not hold back the ones behind it, except for rule 4. Running work is
never cancelled: a taken place is only read, to know who holds it and when it is free.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Weight = Literal["heavy", "light"]
Priority = Literal["realtime", "high", "normal", "low"]

LEVELS: dict[Priority, int] = {"realtime": 0, "high": 1, "normal": 2, "low": 3}


@dataclass(frozen=True)
class Job:
    """One piece of work that waits."""

    id: str
    kind: str  # chat, embed, stt, tts, dialogue, workshop_test ...
    since: float  # when it began to wait, on the caller's clock
    owner: str = ""  # the person it is for ("" is the hub itself, which counts like a person)
    priority: Priority = "normal"
    weight: Weight = "light"
    # the model families that may do it, best first; empty: any model of the kind
    families: tuple[str, ...] = ()
    pin: str = ""  # exactly this model file; ``families`` then says nothing
    nodes: tuple[str, ...] = ()  # the nodes it may use; empty: all of them
    min_context: int = 0
    stay_on: str = ""  # the node that holds its prompt cache or its lease: a wish, no condition
    after: frozenset[str] = frozenset()  # the jobs it waits for that are not finished yet
    size: float = 1.0  # how much work it is, in the unit of ``Place.rate`` (tokens for a chat)
    wait_for_best: bool = False  # wait for its best place while it cannot start there
    free_memory_only: bool = False  # a load for it pushes no model out (low work never does)


@dataclass(frozen=True)
class Held:
    """The work that runs on a taken place."""

    owner: str = ""
    priority: Priority = "normal"
    until: float | None = None  # when it is expected to end (None: nobody knows)


@dataclass(frozen=True)
class Place:
    """One slot, one possible load or one run of a runner."""

    id: str
    node: str
    kind: str
    model: str = ""  # the model file ("" for a place that runs no model)
    family: str = ""
    tier: Weight | None = None  # how strong the node is; None (nobody set it) takes any work
    context: int | None = None  # None: not known, which rules nothing out
    loaded: bool = True  # False: the node has to load the model first
    load_seconds: float = 0.0  # an estimate where nobody measured it: 0 counts as no load at all
    evicts: frozenset[str] = frozenset()  # the loaded models of the node this load pushes out
    rate: float | None = None  # units of work a second; None: not measured yet
    held: Held | None = None  # None: the place is free; held and not loaded: it loads right now


@dataclass(frozen=True)
class Start:
    """``job`` starts on ``place`` now."""

    job: Job
    place: Place


def level(job: Job, now: float, aging_seconds: float) -> int:
    """How important the job counts after its wait (0 is the most important)."""
    base = LEVELS[job.priority]
    if aging_seconds <= 0 or base <= LEVELS["high"]:
        return base
    return max(LEVELS["high"], base - int(max(0.0, now - job.since) // aging_seconds))


def fits(job: Job, place: Place) -> bool:
    """Whether the job may and can run there at all, now or once the place is free."""
    if place.kind != job.kind or (job.nodes and place.node not in job.nodes):
        return False
    if job.pin:
        if place.model != job.pin:
            return False
    elif job.families and place.family not in job.families:
        return False
    if job.weight == "heavy" and place.tier == "light":
        return False
    if place.evicts and (job.priority == "low" or job.free_memory_only):
        return False
    return place.context is None or place.context >= job.min_context


def finish(job: Job, place: Place, now: float, usual_rate: float | None = None) -> float:
    """Seconds until the job would be done there; infinite when the end of the work that runs there
    is not known. A place that was never measured counts with ``usual_rate``, and without one only
    the time until the job can begin counts."""
    if place.held is None:
        begin = 0.0
    elif place.held.until is None:
        return float("inf")
    else:
        begin = max(0.0, place.held.until - now)
    if not place.loaded and place.held is None:
        begin += place.load_seconds
    rate = place.rate or usual_rate
    return begin + (job.size / rate if rate else 0.0)


class _Round:
    """What one call of :func:`match` has given away so far."""

    def __init__(self, places: Sequence[Place]) -> None:
        self.free = {p.id: p for p in places if p.held is None}
        self.holds: Counter[tuple[str, str]] = Counter()  # (person, kind) -> places
        self.top: dict[str, int] = {}  # node -> its most important work that runs or waits
        self.used: set[tuple[str, str]] = set()  # (node, model) that has work
        self.gone: set[tuple[str, str]] = set()  # (node, model) a load pushes out
        self.loading: set[str] = set()  # nodes that load a model, from before or from this round
        for p in places:
            if p.held is not None:
                self.holds[p.held.owner, p.kind] += 1
                self.used.add((p.node, p.model))
                self.claim(p.node, LEVELS[p.held.priority])
                if not p.loaded:
                    self.loads(p)

    def claim(self, node: str, importance: int) -> None:
        self.top[node] = min(importance, self.top.get(node, importance))

    def loads(self, place: Place) -> None:
        self.loading.add(place.node)
        self.gone |= {(place.node, model) for model in place.evicts}

    def open(self, place: Place) -> bool:
        """Whether the place is still there. A node loads one model at a time (its memory is
        counted again before the next), and a load and the models it pushes out exclude each
        other."""
        if place.id not in self.free or (place.node, place.model) in self.gone:
            return False
        if place.loaded:
            return True
        return place.node not in self.loading and not any(
            (place.node, model) in self.used for model in place.evicts
        )

    def take(self, job: Job, place: Place) -> None:
        del self.free[place.id]
        self.holds[job.owner, job.kind] += 1
        self.used.add((place.node, place.model))
        if not place.loaded:
            self.loads(place)


def match(
    jobs: Sequence[Job], places: Sequence[Place], now: float, *, aging_seconds: float = 0.0
) -> list[Start]:
    """The jobs that start now and their places, the most important first."""
    state = _Round(places)
    levels = {job.id: level(job, now, aging_seconds) for job in jobs}
    waiting = [job for job in jobs if not job.after]
    out: list[Start] = []
    while waiting:
        # chosen again after every start: who holds how many places has changed
        job = min(
            waiting,
            key=lambda j: (levels[j.id], state.holds[j.owner, j.kind], j.since, j.id),
        )
        waiting.remove(job)
        mine = levels[job.id]
        ranked = _ranked(job, [p for p in places if fits(job, p)], state, now)
        if job.wait_for_best:
            ranked = ranked[:1]
        if mine == LEVELS["low"]:
            ranked = [p for p in ranked if state.top.get(p.node, mine) >= mine]
        place = next((p for p in ranked if state.open(p)), None)
        if place is not None:
            state.take(job, place)
            state.claim(place.node, mine)
            out.append(Start(job, place))
        else:
            for p in ranked:  # low work stays off the nodes this job waits for
                state.claim(p.node, mine)
    return out


def _ranked(job: Job, places: Sequence[Place], state: _Round, now: float) -> list[Place]:
    """The places for one job, best first (rule 3)."""
    # a node nobody measured yet is taken to be as slow as the slowest measured one: it is used
    # before a long load elsewhere, not before a place known to be fast
    usual = min((p.rate for p in places if p.rate), default=None)
    strong_free = any(p.loaded and p.tier == "heavy" and state.open(p) for p in places)

    def worth(place: Place) -> tuple[int, bool, bool, float, bool, bool, int, str, str]:
        ready = state.open(place)
        # a place given away in this round: nobody knows yet when that work ends
        known = ready or place.held is not None
        return (
            job.families.index(place.family) if job.families and not job.pin else 0,
            not (place.loaded and place.node == job.stay_on),
            # light work leaves the strong nodes free, but a load instead has to be worth it
            job.weight == "light" and (place.tier == "heavy" or (strong_free and not place.loaded)),
            finish(job, place, now, usual) if known else float("inf"),
            not ready,
            not place.loaded,
            job.nodes.index(place.node) if job.nodes else 0,
            place.node,
            place.id,
        )

    return sorted(places, key=worth)
