"""Error texts that name the fix across nodes (H2): one line from the hub's inventory."""

from typing import Any

from topcoat_hub.tool_hints import hint, looked_for

TOOLS = [
    {"node": "tools-a", "capability": "docker.logs"},
    {"node": "tools-b", "capability": "docker.logs"},
    {"node": "tools-b", "capability": "files.read"},
    {"node": "tools-b", "capability": "journal.logs"},
]


def row(node: str, kind: str = "container", name: str = "plex", **kw: Any) -> dict[str, Any]:
    return {"node": node, "kind": kind, "name": name, "state": "running", "gone": False, **kw}


def test_no_such_container_names_the_node_the_inventory_saw_it_on() -> None:
    line = hint(
        "docker.logs",
        "tools-a",
        {"container": "plex"},
        "invalid_input",
        "no such container",
        [row("tools-b")],
        TOOLS,
    )
    assert line and "tools-b (running)" in line and "node=tools-b" in line
    # seen only here: it may be gone; seen nowhere: inventory.list
    here = hint(
        "docker.logs",
        "tools-a",
        {"container": "plex"},
        "x",
        "No such container",
        [row("tools-a")],
        TOOLS,
    )
    assert here and "docker.ps on tools-a" in here
    nowhere = hint(
        "docker.logs", "tools-a", {"container": "plex"}, "x", "no such container", [], TOOLS
    )
    assert nowhere and "inventory.list" in nowhere


def test_a_hint_never_names_a_node_outside_the_run_or_a_gone_row() -> None:
    line = hint(
        "docker.inspect",
        "tools-a",
        {"container": "plex"},
        "x",
        "no such container",
        [row("tools-hidden"), row("tools-b", gone=True)],
        TOOLS,
    )
    assert line and "tools-hidden" not in line and "tools-b" not in line


def test_a_hint_names_a_node_only_where_the_run_has_the_call() -> None:
    # tools-c offers no docker.inspect in this run: the hint does not send the model there
    tools = [*TOOLS, {"node": "tools-c", "capability": "service.status"}]
    line = hint(
        "docker.inspect",
        "tools-a",
        {"container": "plex"},
        "x",
        "no such container",
        [row("tools-c")],
        tools,
    )
    assert line and "node=tools-c" not in line and "no docker.inspect there" in line
    # a unit seen on a node without service.status: no hint; docker named only where offered
    assert (
        hint(
            "service.status",
            "tools-a",
            {"unit": "smb"},
            "x",
            "unit smb not found",
            [row("tools-b", "service", "smb.service")],
            tools,
        )
        is None
    )
    line = hint(
        "service.status",
        "tools-c",
        {"unit": "plex"},
        "x",
        "unit plex not found",
        [row("tools-b")],
        tools,
    )
    assert line and "use docker.logs with node=tools-b" in line and "inspect" not in line


def test_unit_not_found_for_a_container_says_use_docker() -> None:
    line = hint(
        "service.status",
        "tools-a",
        {"unit": "plex.service"},
        "invalid_input",
        "unit plex.service not found (LoadState=not-found)",
        [row("tools-b")],
        TOOLS,
    )
    assert line and "Docker container" in line and "node=tools-b" in line
    other = hint(
        "journal.logs",
        "tools-a",
        {"unit": "smb"},
        "x",
        "unit smb not found",
        [row("tools-b", "service", "smb.service")],
        TOOLS,
    )
    assert other and "call journal.logs with node=tools-b" in other
    assert (
        hint("journal.logs", "tools-a", {"unit": "smb"}, "x", "unit smb not found", [], TOOLS)
        is None
    )


def test_docker_logs_pattern_points_to_logs_search() -> None:
    line = hint(
        "docker.logs",
        "tools-a",
        {"container": "plex", "pattern": "error"},
        "invalid_input",
        "unknown input: pattern",
        [],
        TOOLS,
    )
    assert line and "logs.search" in line


def test_knowledge_read_on_a_file_path_names_the_file_readers() -> None:
    for path in ("/mnt/user/appdata/plex/Preferences.xml", "hub/src/app.py", "C:\\x\\a.log"):
        line = hint(
            "knowledge.read",
            "topcoat-notes",
            {"path": path},
            "not_found",
            "no document has this path",
            [],
            TOOLS,
        )
        assert line and "files.read" in line
    assert "no tool" in (
        hint("knowledge.read", "n", {"path": "/etc/x.conf"}, "not_found", "", [], []) or ""
    )
    assert (
        hint("knowledge.read", "n", {"path": "Notes/Plex Setup"}, "not_found", "", [], TOOLS)
        is None
    )


def test_looked_for_reads_the_name_key_of_the_capability() -> None:
    assert looked_for("docker.logs", {"container": " plex "}) == "plex"
    assert looked_for("service.status", {"unit": "smb.service"}) == "smb.service"
    assert looked_for("files.read", {"path": "/x"}) is None
    assert looked_for("docker.logs", {"container": 3}) is None


def test_a_call_without_a_node_goes_where_the_inventory_saw_the_container() -> None:
    from topcoat_hub.tool_hints import node_by_inventory

    offering = [("tools-a", "docker.logs"), ("tools-b", "docker.logs")]
    assert node_by_inventory("docker.logs", offering, [row("tools-b")]) == (
        "tools-b",
        "docker.logs",
        "no node named: used tools-b, where the inventory saw the container plex",
    )
    # seen on both, on none of the run, only as gone, or only as a service: no pick
    assert node_by_inventory("docker.logs", offering, [row("tools-a"), row("tools-b")]) is None
    assert node_by_inventory("docker.logs", offering, [row("tools-hidden")]) is None
    assert node_by_inventory("docker.logs", offering, [row("tools-b", gone=True)]) is None
    assert node_by_inventory("docker.logs", offering, [row("tools-b", "service")]) is None
    units = [("tools-a", "journal.logs"), ("tools-b", "journal.logs")]
    picked = node_by_inventory("journal.logs", units, [row("tools-a", "service", "smb.service")])
    assert picked is not None and picked[0] == "tools-a"
