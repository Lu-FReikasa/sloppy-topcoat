"""A question about all the person's machines is answered from all of them (#817).

Live 2026-12-08 (Verwaltung via the secretary): "are all my servers running fine?" was answered
from 2 of 5 tool nodes, and the follow-up again from the same two; the answer said "not checked:"
for the other three. Which nodes a model asks is its choice, so the rule sits where the draft is
checked, for any model: when the question names the whole set ("alle meine Server", "all my
machines", "überall") and the run left out machines that offer the same kind of read it used
(``agent_loop.coverage``), the hub makes those reads on the left-out machines itself, the way it
makes a known shape's calls (grants, scope, audit, evidence), and sends the draft back once with
the new results. A read is repeated only when its input names nothing of one machine (no
container, unit, path or id: ``docker.ps {"all": true}``, ``logs.digest {"since": "24h"}``); a
machine none of those reads fits is named to the model with the reads it offers, so the answer
can say why it was not checked.

Everything here is pure (no I/O): the loop makes the calls and reads the evidence."""

import json
import re
from collections.abc import Iterable
from typing import Any

# "all of them": the question names the whole set of machines, not one
_ALL = re.compile(
    r"\b(?:alle[nrs]?|sämtliche[nr]?|all(?:\s+of)?|every|each|jede[nmrs]?)\s+"
    r"(?:(?:meine[nr]?|unsere[nr]?|die|der|den|my|our|the|of\s+my|of\s+our)\s+)?"
    r"(?:server\w*|maschine\w*|machines?|rechner\w*|hosts?|nodes?|knoten|systeme?|systems?|"
    r"ger(?:ä|ae)te\w*|devices?|boxes|kisten)\b(?!-)"
    r"|\b(?:meine|unsere|meinen|unseren)\s+(?:servern?|maschinen|rechnern?|hosts|nodes|knoten|"
    r"systemen?|kisten|ger(?:ä|ae)ten?)\b(?!-)"
    r"|\b(?:my|our)\s+(?:servers|machines|hosts|nodes|systems|boxes)\b(?!-)"
    r"|\b(?:überall|everywhere|fleet|homelab|home\s+lab)\b",
    re.I,
)
# what a read may take and still mean the same on every machine: a time range, a level, a search
# text, how much to show. A key outside this set names something of one machine (a container, a
# unit, a path, an id), and that read is not repeated elsewhere.
GENERIC_KEYS = frozenset(
    {
        "all",
        "since",
        "until",
        "level",
        "where",
        "mode",
        "lines",
        "limit",
        "max_matches",
        "max_files",
        "max_events",
        "preset",
        "pattern",
        "regex",
        "contains",
    }
)
# the hub's own calls for one send-back, at most (a fleet of ten machines with two reads each)
MAX_CALLS = 20

Call = tuple[str, str, dict[str, Any]]


def asks_all(question: str) -> bool:
    """Whether the question is about all the person's machines, not one."""
    return bool(_ALL.search(question or ""))


def _generic(call_input: Any) -> bool:
    return isinstance(call_input, dict) and set(call_input) <= GENERIC_KEYS


def sweep(
    tools: list[dict[str, Any]], reads: Iterable[tuple[str, str, Any]], missing: list[str]
) -> tuple[list[Call], dict[str, list[str]]]:
    """The calls that give the left-out machines the reads the run made elsewhere, and the
    machines none of those reads fits (machine -> the capabilities of the run's families it
    offers). ``reads`` are (node, capability, input) of the run's live evidence, oldest first."""
    made: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    families: set[str] = set()
    for _node, capability, call_input in reads:
        families.add(capability.split(".", 1)[0])
        if not _generic(call_input):
            continue
        key = json.dumps([capability, call_input], sort_keys=True)
        if key not in seen:
            seen.add(key)
            made.append((capability, dict(call_input)))
    offers: dict[str, set[str]] = {}
    for t in tools:
        # only a read is repeated: a scratch capability of a dev node (D52) is offered without a
        # click as well, but it changes the node, and the hub never makes one on its own
        if t.get("read_only") is True:
            offers.setdefault(str(t.get("node")), set()).add(str(t.get("capability")))
    calls: list[Call] = []
    left: dict[str, list[str]] = {}
    for node in missing:
        have = offers.get(node, set())
        mine = [(c, i) for c, i in made if c in have]
        if not mine:
            left[node] = sorted(c for c in have if c.split(".", 1)[0] in families)
            continue
        calls += [(node, c, i) for c, i in mine]
    return calls[:MAX_CALLS], left


def send_back(
    asked: list[str], read: list[tuple[str, str, str]], left: dict[str, list[str]]
) -> str:
    """What the model is told with the draft: the machines its draft covered, the hub's reads of
    the others (mark, machine, capability) and the machines no read fits."""
    lines = [
        "The question asks about all the machines, but your draft rests on "
        + ", ".join(asked)
        + " only."
    ]
    if read:
        lines.append(
            "The hub made the same reads on the others: "
            + "; ".join(
                f"[{ref}] {cap} on {node}" if ref else f"{cap} on {node} failed (see its error)"
                for ref, node, cap in read
            )
            + ". Read those results and answer for every machine, each with its marks; a "
            "machine whose read failed is named with that error."
        )
    for node, caps in left.items():
        offered = ", ".join(caps) if caps else "none of the reads you used"
        lines.append(
            f"{node} offers {offered}: look there too, or say in the answer that it was not "
            "checked and why."
        )
    return "\n".join(lines)
