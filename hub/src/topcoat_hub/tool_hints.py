"""Error texts that name the fix, across nodes (H2 of the Verwaltung tool analysis).

A failed call of the agent often fails on the wrong machine or with the wrong tool: ``no such
container`` on node A for a container that runs on node B, ``unit not found`` for a name that is a
Docker container, a text filter for ``docker.logs`` (which has none), or ``knowledge.read`` on a
file path of a machine. The node cannot know the other nodes; the hub can, from its inventory.
Each rule here is one line added to the error the model reads; nothing is called, nothing changes.

Only nodes the run may use are named (``usable``): a hint never points at a machine outside the
run's scope or the caller's grants."""

import re
from collections.abc import Iterable
from typing import Any

# the input key that names the thing a capability looks for
_CONTAINER_KEY = "container"
_UNIT_KEY = "unit"
_UNIT_CAPABILITIES = ("service.status", "service.restart", "journal.logs")

# a path of a file on a machine, not a note: absolute, a drive or share, a home, or a file name
# with an ending a note path in the knowledge base does not have
_FILE_PATH = re.compile(
    r"^(?:/|~|[A-Za-z]:[\\/]|\\\\)|\.(?:py|go|ts|tsx|js|json|ya?ml|toml|ini|conf|cfg|env|sh|"
    r"log|xml|properties|service|lock)$",
    re.IGNORECASE,
)
FILE_READERS = ("files.read", "repo.read", "github.read")


def looked_for(capability: str, tool_input: dict[str, Any]) -> str | None:
    """The container or unit name a failed call was about, if the inventory may know it."""
    key = (
        _CONTAINER_KEY
        if capability.startswith("docker.")
        else _UNIT_KEY
        if capability in _UNIT_CAPABILITIES
        else None
    )
    value = tool_input.get(key) if key else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def hint(
    capability: str,
    node: str,
    tool_input: dict[str, Any],
    code: str,
    message: str,
    seen: Iterable[dict[str, Any]],
    usable: Iterable[dict[str, Any]],
) -> str | None:
    """One line that names where or how the call works, or None. ``seen`` are the inventory's rows
    for the name (``InventoryService.locate``), ``usable`` the run's tool list."""
    tools = list(usable)
    nodes = {str(t.get("node")) for t in tools}
    rows = [r for r in seen if r["node"] in nodes and not r.get("gone")]
    text = message.lower()
    name = looked_for(capability, tool_input) or ""
    if capability == "docker.logs" and code == "invalid_input" and "pattern" in tool_input:
        return (
            "docker.logs has no text filter: logs.search with pattern= and container= on the "
            "same node finds the matching lines"
        )
    if capability.startswith("docker.") and "no such container" in text and name:
        return _container_hint(capability, node, name, rows, tools)
    if capability in _UNIT_CAPABILITIES and "not found" in text and name:
        return _unit_hint(capability, node, name, rows, tools)
    if capability == "knowledge.read" and code == "not_found":
        path = tool_input.get("path")
        if isinstance(path, str) and _FILE_PATH.search(path.strip()):
            return _file_hint(tools)
    return None


def _where(rows: list[dict[str, Any]]) -> str:
    return ", ".join(f"{r['node']} ({r['state']})" for r in rows)


def _offers(tools: list[dict[str, Any]], node: str, *capabilities: str) -> list[str]:
    """Which of these capabilities the run has on this node, in the order given."""
    have = {str(t.get("capability")) for t in tools if str(t.get("node")) == node}
    return [c for c in capabilities if c in have]


def _container_hint(
    capability: str, node: str, name: str, rows: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> str:
    containers = [r for r in rows if r["kind"] == "container"]
    elsewhere = [r for r in containers if r["node"] != node]
    # a node is named for the call only where the run has that call (review of PR #498)
    callable_ = [r for r in elsewhere if _offers(tools, r["node"], capability)]
    if callable_:
        return (
            f"the inventory saw a container {name} on {_where(callable_)}, not on {node}: call "
            f"{capability} with node={callable_[0]['node']}"
        )
    if any(r["node"] == node for r in containers):
        return (
            f"the inventory saw {name} on {node} at its last look; it may have been removed or "
            f"renamed since: docker.ps on {node} lists what is there now"
        )
    if elsewhere:
        return (
            f"the inventory saw a container {name} on {_where(elsewhere)}, not on {node}; this "
            f"run has no {capability} there"
        )
    services = [
        r
        for r in rows
        if r["kind"] == "service" and _offers(tools, r["node"], "service.status", "journal.logs")
    ]
    if services:
        use = _offers(tools, services[0]["node"], "service.status", "journal.logs")
        return (
            f"{name} is a systemd service on {_where(services)}, not a container: use "
            f"{' or '.join(use)} with node={services[0]['node']}"
        )
    return (
        f"the inventory knows no container named {name} on the machines of this run: "
        f"inventory.list query=<part of the name> finds similar names"
    )


def _unit_hint(
    capability: str, node: str, name: str, rows: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> str | None:
    containers = [
        r
        for r in rows
        if r["kind"] == "container" and _offers(tools, r["node"], "docker.inspect", "docker.logs")
    ]
    if containers:
        use = _offers(tools, containers[0]["node"], "docker.inspect", "docker.logs")
        return (
            f"{name} is a Docker container on {_where(containers)}, not a systemd unit: use "
            f"{' or '.join(use)} with node={containers[0]['node']}"
        )
    elsewhere = [
        r
        for r in rows
        if r["kind"] == "service" and r["node"] != node and _offers(tools, r["node"], capability)
    ]
    if elsewhere:
        return (
            f"the inventory saw the unit {name} on {_where(elsewhere)}, not on {node}: call "
            f"{capability} with node={elsewhere[0]['node']}"
        )
    return None


def _file_hint(tools: list[dict[str, Any]]) -> str:
    readers = sorted({str(t["capability"]) for t in tools if t.get("capability") in FILE_READERS})
    if readers:
        return (
            "knowledge.read reads only the notes, by the path a knowledge.search hit shows; a "
            f"file on a machine or in a repository is read with {' or '.join(readers)}"
        )
    return (
        "knowledge.read reads only the notes, by the path a knowledge.search hit shows; no tool "
        "of this run reads files on machines"
    )


def node_by_inventory(
    capability: str, offering: list[tuple[str, str]], seen: Iterable[dict[str, Any]]
) -> tuple[str, str, str] | None:
    """A call without a node that several nodes of the run could take (live 2026-12-06: docker.logs
    with no node, 2 refusals): the one of them where the inventory saw the container or unit it
    names. Returns (node, capability, note), or None when the inventory names none or several."""
    if not offering:
        return None
    kind = "container" if offering[0][1].startswith("docker.") else "service"
    by_node = dict(offering)
    found = sorted(
        {
            r["node"]
            for r in seen
            if r["node"] in by_node and r["kind"] == kind and not r.get("gone")
        }
    )
    if len(found) != 1:
        return None
    node = found[0]
    name = next(r["name"] for r in seen if r["node"] == node and r["kind"] == kind)
    return (
        node,
        by_node[node],
        f"no node named: used {node}, where the inventory saw the {kind} {name}",
    )
