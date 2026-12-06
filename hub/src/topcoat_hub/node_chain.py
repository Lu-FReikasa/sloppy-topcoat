"""Pick from an ordered list of ``(node, model)`` the first entry that can answer now.

The lists are the model roles of the node policy (model_resolver.py). An entry can answer when its
node is connected and not busy with a game or yielded; later entries answer with *their own* model,
and the answer then says which node it would normally have come from."""

from dataclasses import dataclass

from topcoat_hub.gateway import Gateway, GatewayError


@dataclass(frozen=True)
class Pick:
    node: str
    model: str
    fallback_from: str | None  # the first entry's node when a later entry answers
    fallback_state: str | None  # why that one was passed over (``busy_gaming``, ``offline`` …)


async def pick(
    gateway: Gateway, chain: list[tuple[str, str]], *, spread: bool = False
) -> Pick | None:
    """The first entry that can take a request now; ``None`` if none can (the caller then
    falls back to its normal route and its normal error).

    An entry whose node has a free place comes before one whose places are all taken (live
    2026-11-18: two items of a checklist waited for the one slot of node-nvidia while node-amd,
    next in the row with its own house model and two free slots, did nothing). When every node is
    full, the first one that can take it at all is the answer, as before: its queue decides.

    ``spread`` (a part of a research team, #354 step 5): of the entries with a free place, the one
    whose node runs the fewest agent runs, the row's order among equals. So the parts take one
    node each before any node gives a part its second slot (the maintainer's rule, 2026-12-04);
    a node's second slot is used only when every free node already runs a part."""
    first_state: str | None = None
    full: Pick | None = None  # the first entry that could take it, but only after a wait
    spread_by = getattr(gateway, "agent_runs", None) if spread else None
    own = getattr(gateway, "run_node", None) if spread_by is not None else None
    stay = own() if own is not None else None  # the node this part was given or works on
    spread_free: list[Pick] = []  # with spread: the entries with a free place
    has_room = getattr(gateway, "_has_room", None)
    # "can take it now": never wake an asleep node here (the caller's own route does that), or an
    # asleep first entry holds up the whole row for the wake timeout
    route_now = getattr(gateway, "route_now", gateway.route)
    for i, (node, model) in enumerate(chain):
        try:
            route = await route_now(f"{model}@{node}")
        except GatewayError as exc:
            if i == 0:
                # a node the admin keeps free of chat (node policy) shows as "paused": the GUI
                # knows that state and it means "kept for other use"
                if exc.code == "node_kept_free":
                    first_state = "paused"
                else:
                    first_state = "busy_gaming" if "busy" in exc.message else "offline"
            continue
        # a node that is only full is no fallback: the first entry's node is still its home
        found = Pick(node, model, None, None) if i == 0 or first_state is None else (
            Pick(node, model, chain[0][0], first_state)
        )  # fmt: skip
        free = has_room is None or any(has_room(c) for c in route.candidates)
        if free:
            if spread_by is None or node == stay:  # a part stays where it was put (cache)
                return found
            spread_free.append(found)
            continue
        full = full or found
    if spread_by is not None and spread_free:
        # counted after the last await: the caller claims the node before any other part runs,
        # so parts that resolve at the same moment see each other's claims (min keeps the
        # row's order among equals)
        return min(spread_free, key=lambda p: int(spread_by(p.node)))
    return full


async def free_places(gateway: Gateway, chain: list[tuple[str, str]]) -> dict[str, int]:
    """Per node of the row that can take work now (connected, not gaming, yielded or kept free),
    how many more requests it could start right now (#354 step 5: the width of a team's fan-out).
    A node that cannot take work now is left out; one that is only full counts 0."""
    count = getattr(gateway, "free_places", None)
    route_now = getattr(gateway, "route_now", gateway.route)
    out: dict[str, int] = {}
    for node, model in chain:
        if node in out:
            continue
        try:
            route = await route_now(f"{model}@{node}")
        except GatewayError:
            continue
        if count is None:  # a gateway that cannot count: one place per node that can take work
            out[node] = 1
            continue
        places = [int(count(c)) for c in route.candidates]
        out[node] = max(places, default=0)
    return out
