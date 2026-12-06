"""H4: the catalogue a model reads in every step holds each capability's first sentence only; the
whole description reaches the model once, with the first result or refusal of that capability. The
Windows read checks are offered to a narrowed question only when it is about Windows."""

import json
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually, pair, tools_inventory
from tests.test_agent import finish, start, tool, use, wait_for
from tests.test_tools import PS_OUTPUT
from topcoat_hub import agent_prompts as p
from topcoat_hub import tool_groups

LONG = (
    "List the containers of this host with their state. Without all=true only running ones are "
    "listed; with it also exited and created ones, with exit code and whether the kernel killed "
    "them for memory. The names are data from this machine."
)


def test_the_catalogue_holds_the_first_sentence() -> None:
    assert (
        p.short_description(LONG, "docker.ps")
        == "List the containers of this host with their state."
    )
    # a first sentence that is too long is cut, visibly
    one = "Search " + "very " * 60 + "long."
    short = p.short_description(one, "files.search")
    assert len(short) == p.SHORT_DESCRIPTION_CHARS and short.endswith("…")
    # an application's answer tools keep their long cut: what they name must reach the model
    project = "Change the project. " + "op: one of add, move, close. " * 20
    assert p.short_description(project, "project.change") == " ".join(project.split())
    # the whole text only where the catalogue showed less
    tools = [{"node": "n", "capability": "docker.ps", "description": LONG}]
    assert p.full_description("docker.ps", tools) == LONG
    tools = [{"node": "n", "capability": "system.info", "description": "Host facts."}]
    assert p.full_description("system.info", tools) == ""


def test_both_tool_protocols_list_the_short_form() -> None:
    tools = [
        {"node": "n", "capability": "docker.ps", "description": LONG, "input_schema": {}},
    ]
    assert "Without all=true" not in p.system_prompt(tools)
    assert "List the containers of this host with their state." in p.system_prompt(tools)
    defs, _ = p.native_tools(tools)
    fn = next(d["function"] for d in defs if d["function"]["name"] == "docker_ps")
    assert fn["description"] == "List the containers of this host with their state."


def test_the_whole_description_comes_once_with_the_first_result(
    client: TestClient, connect
) -> None:
    node_id, key = pair(client, "vm-docker", role="tools")
    node = connect(node_id, key)
    node.inventory = tools_inventory()
    for cap in node.inventory["capabilities"]:
        if cap["name"] == "docker.ps":
            cap["description"] = LONG
    node.capability_answers["docker.ps"] = PS_OUTPUT
    node.handshake()
    node.serve()
    eventually(lambda: _offered(client, node_id))
    model = use(
        client,
        tool("vm-docker", "docker.ps"),
        tool("vm-docker", "docker.ps", all=True),
        finish(),
    )
    wait_for(client, start(client).json()["id"], "done", "failed")
    first = json.dumps(model.calls[0], ensure_ascii=False)
    assert "Without all=true" not in first  # the catalogue: first sentence only
    last = json.dumps(model.calls[-1], ensure_ascii=False)
    assert last.count("what docker.ps does: " + LONG[:60]) == 1


AVAILABLE: list[dict[str, Any]] = [
    {"node": "pc", "capability": "windows.events"},
    {"node": "pc", "capability": "windows.system"},
    {"node": "pc", "capability": "system.info"},
    {"node": "vm", "capability": "docker.ps"},
    {"node": "vm", "capability": "omada.devices"},
    {"node": "topcoat", "capability": "topcoat.state"},
]


def test_the_windows_checks_are_offered_only_to_a_question_about_windows() -> None:
    scope, _ = tool_groups.auto_scope("Welche Docker Container laufen?", None, AVAILABLE)
    caps = {t["capability"] for t in tool_groups.apply_scope(AVAILABLE, scope)}
    assert "docker.ps" in caps and "system.info" in caps
    assert not any(c.startswith("windows.") for c in caps)
    # a question about Windows is a topic of its own: the host group with the Windows checks
    for question in ("Was sagt die Ereignisanzeige auf dem PC?", "Is Defender ok on my laptop?"):
        scope, _ = tool_groups.auto_scope(question, None, AVAILABLE)
        caps = {t["capability"] for t in tool_groups.apply_scope(AVAILABLE, scope)}
        assert "windows.events" in caps and "docker.ps" not in caps, question
    # no topic, or the person's own choice of groups: nothing is hidden
    assert tool_groups.auto_scope("Wie geht es dir?", None, AVAILABLE) == (None, [])
    chosen = {"nodes": None, "groups": ["host", "docker"], "internet": None}
    caps = {t["capability"] for t in tool_groups.apply_scope(AVAILABLE, chosen)}
    assert "windows.events" in caps
    # a stored scope cannot carry the hub's hide list: cleaning drops it
    assert "hide" not in (tool_groups.clean_scope({"groups": ["host"], "hide": ["windows."]}) or {})


def test_a_question_naming_a_windows_machine_keeps_its_windows_checks() -> None:
    available = [
        {"node": "node-amd", "capability": "windows.services"},
        {"node": "node-amd", "capability": "system.info"},
        {"node": "vm", "capability": "docker.ps"},
        {"node": "vm", "capability": "omada.devices"},
    ]

    def caps(question: str) -> set[str]:
        scope, _ = tool_groups.auto_scope(question, None, available)
        return {t["capability"] for t in tool_groups.apply_scope(available, scope)}

    # the machine is named, not the word Windows: its Windows checks stay on offer
    assert "windows.services" in caps("Does Docker Desktop on node-amd start?")
    assert "windows.services" in caps("Welche Container laufen auf dem Rechner?")
    # another machine's name, or a name inside a longer one, is no Windows question
    assert "windows.services" not in caps("Which containers run on vm?")
    assert "windows.services" not in caps("Which containers run on node-amd2?")


def _offered(client: TestClient, node_id: str) -> list[Any]:
    """The node's offered capabilities, once there are some (``eventually`` retries the assert)."""
    offered = client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["offered"]
    assert offered, "the node's inventory is not stored yet"
    return offered
