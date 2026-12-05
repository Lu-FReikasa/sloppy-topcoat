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
        return _container_hint(capability, node, name, rows)
    if capability in _UNIT_CAPABILITIES and "not found" in text and name:
        return _unit_hint(capability, node, name, rows)
    if capability == "knowledge.read" and code == "not_found":
        path = tool_input.get("path")
        if isinstance(path, str) and _FILE_PATH.search(path.strip()):
            return _file_hint(tools)
    return None


def _where(rows: list[dict[str, Any]]) -> str:
    return ", ".join(f"{r['node']} ({r['state']})" for r in rows)


def _container_hint(capability: str, node: str, name: str, rows: list[dict[str, Any]]) -> str:
    containers = [r for r in rows if r["kind"] == "container"]
    elsewhere = [r for r in containers if r["node"] != node]
    if elsewhere:
        return (
            f"the inventory saw a container {name} on {_where(elsewhere)}, not on {node}: call "
            f"{capability} with node={elsewhere[0]['node']}"
        )
    if containers:
        return (
            f"the inventory saw {name} on {node} at its last look; it may have been removed or "
            f"renamed since: docker.ps on {node} lists what is there now"
        )
    services = [r for r in rows if r["kind"] == "service"]
    if services:
        return (
            f"{name} is a systemd service on {_where(services)}, not a container: use "
            f"service.status or journal.logs with node={services[0]['node']}"
        )
    return (
        f"the inventory knows no container named {name} on the machines of this run: "
        f"inventory.list query=<part of the name> finds similar names"
    )


def _unit_hint(capability: str, node: str, name: str, rows: list[dict[str, Any]]) -> str | None:
    containers = [r for r in rows if r["kind"] == "container"]
    if containers:
        return (
            f"{name} is a Docker container on {_where(containers)}, not a systemd unit: use "
            f"docker.inspect or docker.logs with node={containers[0]['node']}"
        )
    elsewhere = [r for r in rows if r["kind"] == "service" and r["node"] != node]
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
