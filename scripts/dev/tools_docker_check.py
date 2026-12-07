#!/usr/bin/env python3
"""Which tool nodes still read Docker over tcp:// (#388, #406). Runs ON the hub host, like hubapi.py:

    ssh hub 'TOPCOAT_ENV_FILE=$HOME/topcoat/deploy/hub.env python3 - [--fail-on-tcp]' < scripts/dev/tools_docker_check.py

One line per node that has a docker_host or the tools role: its name, docker_host and what to do.
Prints no address of the hub and no token. With --fail-on-tcp it exits 1 while a node still has a
tcp:// docker_host (scripts/dev/tools-docker-move.sh cleanup refuses then). Before the hub with the
dh01 migration runs, every TCP node shows up here; after it, a moved node shows "moved by dh01".

Environment: TOPCOAT_ENV_FILE (the hub's env file, for TOPCOAT_DEV_ADMIN_TOKEN), TOPCOAT_HUB_URL
(default https://127.0.0.1:8443; loopback only, the hub's own CA is not verified here).
"""

import json
import os
import ssl
import sys
import urllib.request
from pathlib import Path
from typing import Any

PROXY = "unix:///run/topcoat-docker-read.sock"
DAEMON = ("unix:///var/run/docker.sock", "unix:///run/docker.sock")
DEFAULT_ENV = Path.home() / "topcoat" / "deploy" / "hub.env"


def verdict(config: dict[str, Any], events: list[dict[str, Any]]) -> tuple[str, str] | None:
    """(docker_host, what to do) for one node, or None when the node has nothing to do with Docker."""
    tools = config.get("tools") or {}
    host = tools.get("docker_host")
    roles = config.get("roles") or []
    if host is None and "tools" not in roles:
        return None
    moved = any(
        e.get("kind") == "config_changed"
        and (e.get("data") or {}).get("source") == "dh01_docker_host_unix"
        for e in events
    )
    if host is None:
        return (
            "(default daemon socket)",
            "reads docker.sock directly: set up the read proxy (INSTALL-NODE section 4)",
        )
    if not isinstance(host, str):
        return repr(host), "not a string: fix the config"
    if host.startswith("tcp://"):
        return host, "TCP: run 'proxy' on its host before the hub with dh01 is deployed"
    if host in DAEMON:
        return host, "the daemon's own socket: set up the read proxy (INSTALL-NODE section 4)"
    if host == PROXY:
        return host, "moved by dh01: run 'proxy' on its host if docker.ps fails" if moved else "ok"
    return host, "ok (own socket path)"


def _get(path: str, token: str) -> Any:
    url = os.environ.get("TOPCOAT_HUB_URL", "https://127.0.0.1:8443") + path
    req = urllib.request.Request(url)
    req.add_header("Authorization", "Bearer " + token)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
        return json.loads(resp.read())


def _token() -> str:
    env_file = Path(os.environ.get("TOPCOAT_ENV_FILE", DEFAULT_ENV))
    for line in env_file.read_text().splitlines():
        if line.startswith("TOPCOAT_DEV_ADMIN_TOKEN="):
            return line.split("=", 1)[1].strip().strip("'\"")
    sys.exit("TOPCOAT_DEV_ADMIN_TOKEN not found in the env file")


def main(argv: list[str]) -> int:
    token = _token()
    tcp = 0
    for summary in _get("/api/nodes", token):
        node = _get(f"/api/nodes/{summary['id']}", token)
        found = verdict(node.get("config") or {}, node.get("events") or [])
        if found is None:
            continue
        host, todo = found
        tcp += host.startswith("tcp://")
        print(f"{node.get('name', summary['id'])}\t{host}\t{todo}")
    if tcp:
        print(f"{tcp} node(s) still use tcp://", file=sys.stderr)
    return 1 if tcp and "--fail-on-tcp" in argv else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
