"""A pick chooses a model (and a node) from the pool by a rule (PRG-00, the pick evaluator).

Pure: the caller hands in the candidates (what the pool offers, one per model and node), the engine
never reaches for the gateway here. A pick is a small dict:

``fixed``      ``"model"`` or ``"model@node"``: no choice, exactly that
``same_as``    set from a variable: the model that wrote it (``other_than`` is the opposite)
``kind``       what the model must be for (``model_facts.KINDS``), default ``chat``
``rank``       ``best`` (default: largest still fast enough), ``fastest``, ``largest``, ``loaded``,
               ``rated`` (the best score of the bench suite named by ``suite``, default ``answer``;
               with no rating yet it falls back to ``best`` and says so)
``suite``      the bench suite ``rated`` looks at (``bench.suites.SUITES``)
``node``       only candidates on this node
``min_tps``    drop models measured slower than this (unmeasured ones stay)
``exclusive``  unload the other models of the node first (a small card holds one model at a time);
               unless the pick names its node, the model goes first to a node that already holds
               it, then to an empty node, and only then unloads (#571, :func:`place_exclusive`)
``other_than`` names of variables: avoid the models that wrote them (the engine makes ``avoid``)
``worker``     ``true``: a worker node's model when one fits the rest of the pick (#354 step 6: a
               cheap check lane on the small model a worker keeps, D117), else the pick as without
               it; without ``worker`` a worker is a candidate only when nothing else is
"""

from collections.abc import Collection, Mapping, Set
from dataclasses import dataclass, field, replace
from typing import Any

from topcoat_hub.bench.suites import SUITES
from topcoat_hub.model_resolver import ModelFacts, best_model

PICK_KEYS = frozenset(
    {
        "fixed",
        "same_as",
        "kind",
        "rank",
        "node",
        "min_tps",
        "other_than",
        "exclusive",
        "suite",
        "worker",
    }
)
RANKS = ("best", "fastest", "largest", "loaded", "rated")


@dataclass(frozen=True)
class Candidate:
    model: str
    node: str
    kinds: tuple[str, ...] = ("chat",)
    size_mb: float | None = None
    tps: float | None = None
    loaded: bool = False
    # bench suite -> score (0 to 1) of the newest version of the suite on this node
    ratings: Mapping[str, float] = field(default_factory=dict)
    # a node the policy keeps for background work (``NodePolicy.workers`` with house models): its
    # model is a candidate only for a ``worker`` pick, or when the pool has nothing else
    worker: bool = False


@dataclass(frozen=True)
class Picked:
    model: str
    node: str | None
    reason: str
    note: str = ""  # something the person should know (a judge that is not independent)
    exclusive: bool = False
    pinned: bool = False  # the pick named the node (``fixed`` with a node, or ``node``)
    worker: bool = False  # the model of a worker node (a ``worker`` pick found one)

    @property
    def requested(self) -> str:
        return f"{self.model}@{self.node}" if self.node else self.model


class PickError(ValueError):
    """The pick is not valid."""


def check_spec(spec: Any, where: str) -> dict[str, Any]:
    """A pick as written in a program, or an error naming where."""
    if spec is None:
        return {}
    if not isinstance(spec, dict) or set(spec) - PICK_KEYS:
        raise PickError(f"{where}: a pick has {', '.join(sorted(PICK_KEYS))}")
    if "rank" in spec and spec["rank"] not in RANKS:
        raise PickError(f"{where}: rank is one of {', '.join(RANKS)}")
    for key in ("fixed", "same_as", "node"):
        if key in spec and (not isinstance(spec[key], str) or not spec[key].strip()):
            raise PickError(f"{where}: {key} must be a name")
    if "other_than" in spec and (
        not isinstance(spec["other_than"], list)
        or not all(isinstance(x, str) and x for x in spec["other_than"])
    ):
        raise PickError(f"{where}: other_than is a list of variable names")
    for key in ("exclusive", "worker"):
        if key in spec and not isinstance(spec[key], bool):
            raise PickError(f"{where}: {key} is true or false")
    if "suite" in spec and spec["suite"] not in SUITES:
        raise PickError(f"{where}: suite is one of {', '.join(SUITES)}")
    tps = spec.get("min_tps")
    if tps is not None and (isinstance(tps, bool) or not isinstance(tps, int | float) or tps < 0):
        raise PickError(f"{where}: min_tps is a number")
    return dict(spec)


def _node_of(model: str, rows: list[Candidate]) -> str | None:
    on = [c for c in rows if c.model == model]
    if not on:
        return None
    return max(on, key=lambda c: (c.loaded, c.tps or 0.0, c.node)).node


def evaluate(
    spec: Mapping[str, Any],
    candidates: list[Candidate],
    *,
    avoid: Collection[str] = (),
    same_as: str | None = None,
) -> Picked | None:
    """See :func:`_evaluate`; the pick's ``exclusive`` flag is carried to the result. A
    ``worker`` pick looks at the workers' models first (#354 step 6); a worker that wrote an
    input of the step (``avoid``) is no independent check, so the pick then looks further."""
    found = None
    staff = [c for c in candidates if not c.worker]
    if spec.get("worker") and not spec.get("fixed") and not same_as:
        workers = [c for c in candidates if c.worker]
        found = _evaluate(spec, workers, avoid=avoid) if workers else None
        if found is not None and found.note:  # only the author's model there: not independent
            found = None
        if found is not None:
            found = replace(found, reason=f"{found.reason}, on a worker", worker=True)
    if found is None:
        # without ``worker`` (or none fits) a worker's model is a candidate only when the pool
        # has nothing else, as before; a worker pick's ``min_tps`` is the workers' floor and
        # does not follow it there (the lane then runs as without ``worker``)
        rest = {k: v for k, v in spec.items() if k != "min_tps"} if spec.get("worker") else spec
        found = _evaluate(rest, staff or candidates, avoid=avoid, same_as=same_as)
    if found is not None and spec.get("exclusive"):
        found = replace(found, exclusive=True)
    return found


def _evaluate(
    spec: Mapping[str, Any],
    candidates: list[Candidate],
    *,
    avoid: Collection[str] = (),
    same_as: str | None = None,
) -> Picked | None:
    """The model and node the pick stands for, or ``None`` when the pool has nothing for it.
    ``avoid`` are model names that wrote the inputs (``other_than``); with no other model the best
    remaining one is returned and the note says so (a judge from the family of an author prefers
    its own text)."""
    fixed = spec.get("fixed")
    if fixed:
        model, _, node = fixed.partition("@")
        return Picked(model, node or None, "fixed", pinned=bool(node))
    if same_as:
        model = same_as.partition("@")[0]
        return Picked(model, _node_of(model, candidates), "the same model as the author")

    kind = spec.get("kind", "chat")
    rows = [c for c in candidates if kind in c.kinds]
    if spec.get("node"):
        rows = [c for c in rows if c.node == spec["node"]]
    floor = spec.get("min_tps")
    if floor:
        rows = [c for c in rows if c.tps is None or c.tps >= floor]
    if not rows:
        return None

    note = ""
    wanted = [c for c in rows if c.model not in avoid]
    if avoid and not wanted:
        wanted = rows
        note = "no other model in the pool: the result is not independent of its author"
    rank = spec.get("rank", "best")
    suite = spec.get("suite", "answer")
    if rank == "rated":
        scored = [c for c in wanted if suite in c.ratings]
        if scored:
            top = max(scored, key=lambda c: (c.ratings[suite], c.tps or 0.0, c.loaded, c.model))
            return Picked(
                top.model,
                top.node,
                f"best rated for {suite} ({top.ratings[suite]:.0%})"
                + (f" on {spec['node']}" if spec.get("node") else ""),
                note,
                pinned=bool(spec.get("node")),
            )
        rank = "best"
        note = note or f"no rating for {suite} yet: the best model of the pool by size and speed"
    if rank == "fastest":
        top = max(wanted, key=lambda c: (c.tps or 0.0, c.loaded, c.model))
    elif rank == "largest":
        top = max(wanted, key=lambda c: (c.size_mb or 0.0, c.loaded, c.model))
    elif rank == "loaded":
        top = max(wanted, key=lambda c: (c.loaded, c.tps or 0.0, c.model))
    else:
        by_model = {c.model: c for c in wanted}
        facts = [ModelFacts(c.model, c.size_mb, c.tps, c.loaded) for c in by_model.values()]
        best = best_model(facts, "answer") if kind == "chat" else None
        top = by_model[best.name] if best else max(wanted, key=lambda c: (c.loaded, c.model))
        top = next(
            c for c in wanted if c.model == top.model and c.node == _node_of(top.model, wanted)
        )
    return Picked(
        top.model,
        top.node,
        f"{rank} of the pool" + (f" on {spec['node']}" if spec.get("node") else ""),
        note,
        pinned=bool(spec.get("node")),
    )


def same_side(picked: Picked, candidates: list[Candidate]) -> list[Candidate]:
    """The candidates a picked step may move to (another node for #571, a retry after a cut
    answer): a worker's pick stays on the workers, any other off them, unless the pool holds
    only workers (every other node is gone): then the workers are what the pick came from."""
    side = [c for c in candidates if c.worker == picked.worker]
    if side or picked.worker:
        return side
    return list(candidates)


def place_exclusive(
    picked: Picked,
    candidates: list[Candidate],
    loaded: Mapping[str, Set[str]],
    free: Mapping[str, int],
) -> Picked:
    """Where an ``exclusive`` pick runs (#571). The model stays what the pick chose (so
    ``other_than`` still holds); only its node may change, so that a check round does not throw
    the author's model out of a small card while another node could take the check as it is:

    1. a node that already holds the model loaded and has a free place;
    2. a node with nothing loaded and a free place (it loads the model and unloads nothing);
    3. else the pick's own node, whose other models are unloaded first, as before.

    In 1 and 2 the result is no longer ``exclusive``: nothing needs to go. ``loaded`` holds the
    loaded models per node, ``free`` the places free now per node that can take work now (a node
    missing there cannot). A pick that named its node, or has none, is left as it is."""
    if not picked.exclusive or picked.pinned or not picked.node:
        return picked
    hosts = sorted(
        (c for c in same_side(picked, candidates) if c.model == picked.model),
        key=lambda c: (c.node != picked.node, -(c.tps or 0.0), c.node),
    )
    nodes = list(dict.fromkeys(c.node for c in hosts))
    open_ = [n for n in nodes if free.get(n, 0) > 0]
    for found, why in (
        ([n for n in open_ if picked.model in loaded.get(n, set())], "already loaded there"),
        ([n for n in open_ if not loaded.get(n)], "a free node, nothing unloaded"),
    ):
        if found:
            return replace(picked, node=found[0], exclusive=False, reason=f"{picked.reason}; {why}")
    return picked
