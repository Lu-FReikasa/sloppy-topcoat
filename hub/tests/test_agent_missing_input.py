"""A call without a text input its schema requires (live U1 u-d08d: three files.search calls
without ``path``, each refused by the node as invalid_input, then no_progress): the hub fills it
from the run's own earlier calls when they used one value, or refuses before the call goes out and
names the input, the places the run used and files.list."""

from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, wait_for
from tests.test_screen_reads import _start
from tests.test_tools import set_config, tools_node
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.tool_inputs import missing_required

TEXT = {"type": "string"}
SEARCH = {
    "type": "object",
    "required": ["path"],
    "properties": {
        "path": {**TEXT, "description": "absolute path of a folder inside a released folder"},
        "pattern": TEXT,
        "level": {"type": "string", "enum": ["error", "warning"]},
    },
}
OFFERED = ["files.list", "files.read", "files.search"]
FOUND = {"files": [], "files_searched": 1}


def test_a_complete_call_is_left_alone() -> None:
    call = {"path": "/logs/plex", "pattern": "error"}
    assert missing_required("files.search", call, SEARCH, [], OFFERED) == (call, [], None)


def test_the_one_place_the_run_read_is_filled_in() -> None:
    earlier = [
        ("files.list", {}),
        ("files.search", {"path": "/logs/plex", "pattern": "a"}),
        ("files.read", {"path": "/logs/plex"}),
        ("docker.logs", {"path": "/elsewhere"}),  # another tool group: not a place of files.*
    ]
    out, notes, refusal = missing_required(
        "files.search", {"pattern": "transcode", "path": " "}, SEARCH, earlier, OFFERED
    )
    assert out == {"pattern": "transcode", "path": "/logs/plex"}
    assert notes == ["added path='/logs/plex': files.search needs a path and this run read there"]
    assert refusal is None


def test_several_or_no_places_are_named_in_the_refusal() -> None:
    earlier = [("files.search", {"path": "/logs/a"}), ("files.read", {"path": "/logs/b/x.log"})]
    out, notes, refusal = missing_required(
        "files.search", {"level": "error"}, SEARCH, earlier, OFFERED
    )
    assert out == {"level": "error"} and notes == []
    assert refusal == (
        "The call was not sent: files.search needs the input 'path' (absolute path of a folder "
        "inside a released folder); this run used '/logs/a', '/logs/b/x.log' on this node. "
        "files.list without a path names the released folders."
    )
    _, _, refusal = missing_required("files.search", {"path": None}, SEARCH, [], ["files.search"])
    assert refusal is not None and "files.list" not in refusal  # not offered: not named
    assert "this run used" not in refusal


def test_a_required_input_that_is_no_text_is_left_to_the_tool() -> None:
    schema = {"type": "object", "required": ["ids"], "properties": {"ids": {"type": "array"}}}
    assert missing_required("windows.events", {}, schema, [], []) == ({}, [], None)


def test_the_run_fills_the_folder_it_searched_before(client: TestClient, connect) -> None:
    node_id, node = tools_node(client, connect, "tools-a", files=True)
    set_config(client, node_id, lambda c: c["capabilities"].extend(["files.list", "files.search"]))
    node.capability_answers["files.search"] = FOUND
    use(
        client,
        tool("tools-a", "files.search", path="/logs/plex", pattern="error"),
        tool("tools-a", "files.search", pattern="transcode"),
        finish(),
        max_same_results=0,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    calls = [c["input"] for c in node.capability_calls if c["capability"] == "files.search"]
    assert calls == [
        {"path": "/logs/plex", "pattern": "error"},
        {"path": "/logs/plex", "pattern": "transcode"},
    ]
    obs = [s["data"] for s in t["steps"] if s["kind"] == "observation"]
    assert "added path='/logs/plex'" in obs[1]["text"]


def test_a_call_without_a_place_is_refused_by_the_hub_with_where_to_look(
    client: TestClient, connect
) -> None:
    node_id, node = tools_node(client, connect, "tools-a", files=True)
    set_config(client, node_id, lambda c: c["capabilities"].extend(["files.list", "files.search"]))
    node.capability_answers["files.search"] = FOUND
    node.capability_answers["files.list"] = {"roots": ["/logs"]}
    missing = tool("tools-a", "files.search", pattern="transcode")
    use(
        client,
        missing,
        missing,
        tool("tools-a", "files.list"),
        tool("tools-a", "files.search", pattern="transcode", path="/logs"),
        finish(),
        max_same_results=0,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    calls = [c["input"] for c in node.capability_calls if c["capability"] == "files.search"]
    assert calls == [{"pattern": "transcode", "path": "/logs"}]  # the node saw no call without one
    obs = [s["data"] for s in t["steps"] if s["kind"] == "observation"]
    first, again = obs[0], obs[1]
    assert first["kind"] == "error" and first["tool"]["code"] == "invalid_input"
    assert (
        "invalid_input: The call was not sent: files.search needs the input 'path'" in first["text"]
    )
    assert "files.list without a path names the released folders" in first["text"]
    assert again["tool"]["code"] == "invalid_input" and "failed a moment ago" not in again["text"]
    assert obs[-1]["kind"] != "error"


def test_a_search_for_the_word_null_is_no_missing_input() -> None:
    # review of #810: "null" or "none" in a text that is searched for is a real value (as in
    # blank_text), and a word the schema itself offers is one too
    schema = {
        "type": "object",
        "required": ["query", "mode"],
        "properties": {"query": TEXT, "mode": {**TEXT, "enum": ["none", "all"]}},
    }
    call = {"query": "null", "mode": "none"}
    earlier = [("knowledge.search", {"query": "plex", "mode": "all"})]
    assert missing_required("knowledge.search", call, schema, earlier, []) == (call, [], None)


def test_a_change_is_never_aimed_at_a_place_the_run_only_read() -> None:
    # review of #810: a write gets no target the model did not name; it is refused with the
    # places instead, so the model names one itself
    schema = {"type": "object", "required": ["path"], "properties": {"path": TEXT}}
    earlier = [("repo.read", {"path": "src/app.py"})]
    out, notes, refusal = missing_required(
        "repo.write", {"content": "x"}, schema, earlier, [], fill=False
    )
    assert out == {"content": "x"} and notes == []
    assert refusal is not None and "'src/app.py'" in refusal


def test_a_read_by_hit_number_is_mapped_before_the_check(client: TestClient, connect) -> None:
    # review of #810: knowledge.read {"hit": 2} names its path by the hit of the run's search
    # (agent_hits); the missing-input check must not refuse or fill it first
    tools_node(client, connect, "tools-a")
    knowledge = client.app.state.knowledge
    for name in ("plex-transcode.md", "plex-logs.md"):
        client.portal.call(
            lambda name=name: knowledge.put_upload(
                DEV_ADMIN_ID, None, "Notes", "private", name,
                "# Plex transcode\n\nThe server gives up transcoding when direct play is off.",
            )
        )  # fmt: skip
    use(
        client,
        tool("knowledge", "knowledge.search", query="plex transcode"),
        tool("knowledge", "knowledge.read", hit=2),
        finish(),
        max_same_results=0,
    )
    t = wait_for(client, _start(client), "done")
    obs = [s["data"] for s in t["steps"] if s["kind"] == "observation"]
    assert obs[0]["tool"]["ok"] is True, obs[0]["text"][:300]
    read = obs[1]
    assert read["tool"]["ok"] is True, read["text"]
    assert read["tool"]["input"].get("path") and "hit" not in read["tool"]["input"]
