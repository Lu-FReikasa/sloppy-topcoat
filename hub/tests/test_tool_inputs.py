"""Inputs a model gets slightly wrong are put right before the call (live Verwaltung data
2026-12-06: docker.logs with lines 1000 and with a pattern)."""

from topcoat_hub.tool_inputs import fit_numbers, logs_reroute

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
