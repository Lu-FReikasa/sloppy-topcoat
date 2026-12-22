"""Inputs a model gets slightly wrong are put right before the call (live Verwaltung data
2026-12-06: docker.logs with lines 1000 and with a pattern)."""

from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, wait_for
from tests.test_tools import tools_node
from topcoat_hub.tool_inputs import (
    blank_text,
    events_fix,
    fit_numbers,
    logs_reroute,
    until_fix,
    wildcard_fix,
)

LOGS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["container"],
    "properties": {
        "container": {"type": "string"},
        "lines": {"type": "integer", "minimum": 1, "maximum": 500},
        "since": {"type": "string"},
    },
}
TOOLS = [
    {"node": "tools-a", "capability": "docker.logs", "input_schema": LOGS_SCHEMA},
    {"node": "tools-a", "capability": "logs.search", "input_schema": {}},
    {"node": "tools-b", "capability": "docker.logs", "input_schema": LOGS_SCHEMA},
]


def test_a_number_out_of_range_becomes_the_bound_and_says_so() -> None:
    out, notes = fit_numbers("docker.logs", {"container": "web", "lines": 1000}, LOGS_SCHEMA)
    assert out == {"container": "web", "lines": 500}
    assert notes == ["lines 1000 is more than docker.logs takes: 500 used"]
    out, notes = fit_numbers("docker.logs", {"container": "web", "lines": 0}, LOGS_SCHEMA)
    assert out["lines"] == 1 and "less than" in notes[0]


def test_empty_and_text_numbers() -> None:
    out, notes = fit_numbers("docker.logs", {"container": "web", "lines": ""}, LOGS_SCHEMA)
    assert out == {"container": "web"} and "default" in notes[0]
    out, notes = fit_numbers("docker.logs", {"container": "web", "lines": "2000"}, LOGS_SCHEMA)
    assert out["lines"] == 500 and notes
    out, notes = fit_numbers("docker.logs", {"container": "web", "lines": "200"}, LOGS_SCHEMA)
    assert out["lines"] == 200 and notes == []


def test_what_is_not_a_number_or_unknown_is_left_to_the_tool() -> None:
    given = {"container": "web", "lines": "many", "other": 9999, "since": 5}
    assert fit_numbers("docker.logs", given, LOGS_SCHEMA) == (given, [])
    assert fit_numbers("docker.logs", {"lines": True}, LOGS_SCHEMA) == ({"lines": True}, [])
    assert fit_numbers("x", {"lines": 9}, None) == ({"lines": 9}, [])
    # text that reads as no finite number must not break the run (int() of nan/inf raises)
    for text in ("nan", "inf", "-Infinity", "1e400"):
        assert fit_numbers("docker.logs", {"lines": text}, LOGS_SCHEMA) == ({"lines": text}, [])


def test_docker_logs_with_a_pattern_is_the_logs_search_of_the_same_node() -> None:
    moved = logs_reroute(
        "tools-a",
        "docker.logs",
        {"container": "plex", "pattern": "error", "lines": 1000, "since": "today"},
        TOOLS,
    )
    assert moved is not None
    capability, search, note = moved
    assert capability == "logs.search"
    assert search == {
        "pattern": "error",
        "where": "containers",
        "container": "plex",
        "since": "today",
    }
    assert "logs.search" in note and "tools-a" in note and "1 h" not in note
    _, _, note = logs_reroute("tools-a", "docker.logs", {"container": "x", "grep": "oom"}, TOOLS)
    assert "1 h" in note


def test_no_reroute_without_a_filter_or_without_logs_search_there() -> None:
    assert logs_reroute("tools-a", "docker.logs", {"container": "plex"}, TOOLS) is None
    # tools-b has no logs.search in this run: the call stays (and the node refuses the pattern)
    given = {"container": "plex", "pattern": "error"}
    assert logs_reroute("tools-b", "docker.logs", given, TOOLS) is None
    assert logs_reroute("tools-a", "docker.ps", given, TOOLS) is None
    # a filter key docker.logs knows itself is its own
    known = [
        {
            "node": "tools-a",
            "capability": "docker.logs",
            "input_schema": {"properties": {"pattern": {"type": "string"}}},
        },
        TOOLS[1],
    ]
    assert logs_reroute("tools-a", "docker.logs", given, known) is None


def test_a_windows_events_preset_drops_the_fields_it_sets_itself() -> None:
    out, notes = events_fix(
        "windows.events", {"preset": "system_crash", "log": "System", "ids": [41], "since": "7d"}
    )
    assert out == {"preset": "system_crash", "since": "7d"}
    assert notes == ["left out log, ids: the preset system_crash sets them itself"]
    out, notes = events_fix("windows.events", {"preset": "disk", "provider": ""})
    assert out == {"preset": "disk"} and notes == []  # an empty field goes quietly
    # an unknown preset is the node's to refuse, with the fields as the model gave them
    call = {"preset": "crash", "log": "System"}
    assert events_fix("windows.events", call) == (call, [])
    # a preset that is no text (models write lists) is the node's to refuse too, not a hub error
    for odd in (["app_crash"], {"name": "disk"}, 41):
        call = {"preset": odd, "log": "System"}
        assert events_fix("windows.events", call) == (call, [])


def test_a_provider_that_is_no_source_name_is_left_out() -> None:
    out, notes = events_fix(
        "windows.events",
        {"provider": "Microsoft-Windows-Winlogon? maybe not needed?", "since": "1d"},
    )
    assert out == {"since": "1d"}
    assert notes[0].startswith("left out the provider: it is no event source name")
    for bad in ("x" * 101, "Kernel-Power\n", 41):
        assert "provider" not in events_fix("windows.events", {"provider": bad})[0]
    for good in (
        "Microsoft-Windows-Kernel-Power",
        "volmgr",
        "Microsoft-Windows-*",
        "Application Error",
    ):
        assert events_fix("windows.events", {"provider": good}) == ({"provider": good}, [])
    # other capabilities are not touched
    call = {"provider": "what? no"}
    assert events_fix("windows.system", call) == (call, [])


STATS_SCHEMA = {
    "type": "object",
    "required": ["node"],
    "properties": {
        "node": {"type": "string"},
        "container": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]*$"},
        "sort_by": {"type": "string", "enum": ["memory", "cpu", "none"]},
    },
}


def test_an_optional_text_that_says_nothing_is_left_out() -> None:
    """Live u-d07c: docker.stats with container "null", then "", failed twice; the run ended
    without progress."""
    for nothing in ("null", "", "  ", "None", "undefined", None):
        out, notes = blank_text(
            "docker.stats", {"container": nothing, "sort_by": "memory"}, STATS_SCHEMA
        )
        assert out == {"sort_by": "memory"}
        assert notes == ["left out the empty container: docker.stats without it uses its default"]
    # a real value, a required field and a word the tool's enum offers stay as given
    call = {"container": "jellyfin", "node": "", "sort_by": "none"}
    assert blank_text("docker.stats", call, STATS_SCHEMA) == (call, [])
    assert blank_text("docker.stats", {"x": "null"}, {}) == ({"x": "null"}, [])


def test_a_searched_or_typed_text_keeps_its_word_for_nothing() -> None:
    """ "null" in a log line or a file is a real search, so only an empty one is left out."""
    schema = {
        "type": "object",
        "properties": {
            "contains": {"type": "string"},
            "grep": {"type": "string"},
            "value": {"type": "string"},
        },
    }
    call = {"contains": "null", "grep": "None", "value": "nil"}
    assert blank_text("compose.logs", call, schema) == (call, [])
    out, notes = blank_text("compose.logs", {"contains": " ", "grep": None}, schema)
    assert out == {}
    assert len(notes) == 2


def test_an_until_the_tool_does_not_take_is_left_out_with_a_note() -> None:
    """#754: older nodes' windows.events takes since but not until; the call runs, the note says
    the read went to now."""
    old = {"type": "object", "properties": {"since": {"type": "string"}, "log": {}}}
    call = {"log": "System", "since": "2026-12-06T00:00:00Z", "until": "2026-12-07T00:00:00Z"}
    out, notes = until_fix("windows.events", call, old)
    assert out == {"log": "System", "since": "2026-12-06T00:00:00Z"}
    assert len(notes) == 1 and "'2026-12-07T00:00:00Z'" in notes[0] and "since to now" in notes[0]
    assert until_fix("windows.events", {"until": ""}, old) == ({}, [])  # an empty one goes quietly
    # a tool that takes until, one without since and an input without until stay as they are
    new = {"properties": {"since": {}, "until": {}}}
    assert until_fix("windows.events", call, new) == (call, [])
    assert until_fix("docker.ps", call, {"properties": {"all": {}}}) == (call, [])
    assert until_fix("windows.events", {"since": "1d"}, old) == ({"since": "1d"}, [])
    assert until_fix("windows.events", call, None) == (call, [])
    # a model's reasoning written into until is not echoed back at length
    out, notes = until_fix("windows.events", {"until": "x" * 5000}, old)
    assert out == {} and "x" * 41 not in notes[0]
    out, notes = until_fix("media.history", {"until": ["2026-12-07"]}, old)
    assert out == {} and "not a time" in notes[0]


SEARCH = {"properties": {"pattern": {"type": "string"}, "regex": {"type": "boolean"}}}


def test_a_wildcard_pattern_is_read_as_the_regular_expression_it_is() -> None:
    out, notes = wildcard_fix("logs.search", {"pattern": ".*", "level": "error"}, SEARCH)
    assert out == {"pattern": ".*", "level": "error", "regex": True}
    assert "regex=true" in notes[0]
    assert wildcard_fix("logs.search", {"pattern": "MDE:.+mkv"}, SEARCH)[0]["regex"] is True


def test_a_plain_or_deliberate_pattern_stays() -> None:
    for call in (
        {"pattern": "error 5.0"},
        {"pattern": ".*", "regex": False},
        {"pattern": "a\\.*"},
        {"pattern": "(.*"},  # no regular expression
        {"pattern": "a{99999999999999999999}.*"},  # re raises OverflowError here, not re.error
        {"pattern": "(" * 3000 + ".*" + ")" * 3000},  # and RecursionError here
        {"level": "error"},
        # regex would also change how files.search reads the terms in all
        {"pattern": "error.*", "all": ["film (1080p)"]},
    ):
        assert wildcard_fix("logs.search", call, SEARCH) == (call, [])
    call = {"pattern": ".*"}  # a tool without regex
    assert wildcard_fix("files.list", call, {"properties": {"pattern": {}}}) == (call, [])
    assert wildcard_fix("files.list", call, None) == (call, [])


def test_the_node_gets_a_wildcard_search_as_a_regular_expression(
    client: TestClient, connect
) -> None:
    _, node = tools_node(client, connect, "tools-a", files=True)
    node.capability_answers["logs.search"] = {"matches": [], "total_matches": 0}
    use(client, tool("tools-a", "logs.search", pattern=".*"), finish())
    t = wait_for(client, start(client).json()["id"], "done")
    calls = [c["input"] for c in node.capability_calls if c["capability"] == "logs.search"]
    assert calls == [{"pattern": ".*", "regex": True}]
    obs = next(s["data"] for s in t["steps"] if s["kind"] == "observation")
    assert "set regex=true for .*" in obs["text"]
