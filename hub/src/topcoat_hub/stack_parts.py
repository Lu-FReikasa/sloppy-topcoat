"""Rules for a node that runs as one service with parts (D132 amendment, #845; #392)."""

from typing import Any

_PATTERN_CHARS = set("*?[]")


def config_refused(config: dict[str, Any]) -> str | None:
    """Why a config for a node with parts is refused, or ``None``. The node checks the same
    (``protocol.CheckStackRestartName``); the hub says it before the config is stored, so an admin
    sees it at once and the node never gets a config it would reject."""
    if config.get("parts") is not True:
        return None
    tools = config.get("tools") or {}
    for name in tools.get("restart_containers") or []:
        if not isinstance(name, str):
            continue
        if _PATTERN_CHARS & set(name):
            return (
                f"tools.restart_containers: {name!r} is a pattern; on a node with parts, name each "
                "container that may be restarted"
            )
        if name.lower().startswith("topcoat-"):
            return (
                f"tools.restart_containers: {name!r} is a container of Topcoat's own stack and is "
                "never restarted by Topcoat"
            )
    return None
