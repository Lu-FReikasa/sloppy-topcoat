"""A call that names no node (#407, live round 5: ``"node": ""`` for docker.logs was refused with
the whole capability list, and the model asked the same four times). One node offering it: that
node is used and the observation says so. Several: the answer names them. None of the run: the
answer says where it exists and why it is not offered."""

from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, vm, wait_for  # noqa: F401
from tests.test_tools import tools_node
from topcoat_hub.agent_loop import pick_node, unnamed_refusal

RUN = [
    {"node": "node-amd", "capability": "docker.logs"},
    {"node": "node-amd", "capability": "system.info"},
    {"node": "node-nvidia", "capability": "docker.logs"},
    {"node": "unraid-host", "capability": "files.list"},
]


def test_one_node_offering_it_is_used_and_named() -> None:
    node, note = pick_node("files.list", RUN)
    assert node == "unraid-host" and "used unraid-host" in note and "files.list" in note
    node, _ = pick_node("files_list", RUN)  # the name as models write it
    assert node == "unraid-host"


def test_several_nodes_offering_it_are_named() -> None:
    node, why = pick_node("docker.logs", RUN)
    assert node is None
    assert "docker.logs exists on: node-amd, node-nvidia" in why and "as node" in why


def test_nothing_in_the_run_says_where_it_is_and_why_not() -> None:
    assert pick_node("journal.logs", RUN) == (None, "")
    usable = [*RUN, {"node": "node-pc", "capability": "journal.logs"}]
    why = unnamed_refusal("journal.logs", RUN, usable)
    assert "journal.logs exists on: node-pc" in why and "does not include" in why
    assert "server choice" in why
    group = [*RUN, {"node": "node-amd", "capability": "journal.logs"}]
    assert "tool group" in unnamed_refusal("journal.logs", RUN, group)
    assert unnamed_refusal("journal.logs", RUN, RUN) == ""


def test_a_run_uses_the_one_node_and_names_both_when_two_offer_it(
    client: TestClient, connect
) -> None:
    _, one = tools_node(client, connect, "vm-one")
    _, two = tools_node(client, connect, "vm-two")
    model = use(client, tool("", "docker.ps"), finish("Two nodes run containers."))
    wait_for(client, start(client).json()["id"], "done")
    said = str(model.calls[1][-1]["content"])
    assert "docker.ps exists on: vm-one, vm-two" in said
    assert "you cannot use that" not in said and "You can use" not in said
    assert not one.capability_calls and not two.capability_calls


def test_a_run_says_which_node_it_used(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    model = use(client, tool("", "docker.logs", container="web", lines=5), finish())
    wait_for(client, start(client).json()["id"], "done")
    assert [c["capability"] for c in node.capability_calls] == ["docker.logs"]
    assert "no node named: used vm-docker" in str(model.calls[1][-1]["content"])


def test_a_bare_name_that_fits_two_capabilities_of_one_node_is_never_picked() -> None:
    # "logs" fits docker.logs and journal.logs on node-amd: that node does not count as "no
    # match", so node-nvidia's journal.logs is not used silently
    run = [
        {"node": "node-amd", "capability": "docker.logs"},
        {"node": "node-amd", "capability": "journal.logs"},
        {"node": "node-nvidia", "capability": "journal.logs"},
    ]
    node, why = pick_node("logs", run)
    assert node is None
    assert "docker.logs on node-amd" in why and "journal.logs on node-nvidia" in why
    assert pick_node("journal_logs", run)[0] is None  # two nodes
    assert pick_node("docker_logs", run)[0] == "node-amd"
