"""#530 remainder: paging a long log is capped (the next ask points to logs.search), and a claim
that cites a read of another source than the one it names goes back to the model once."""

import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.test_agent import LOGS, finish, start, task, tool, use, wait_for
from tests.test_tools import tools_node
from topcoat_hub import agent_sources
from topcoat_hub.agent_loop import LOG_PAGES_PER_CALL, KeptOutput, log_page_cap


def _observations(model) -> list[str]:
    return [str(call[-1]["content"]) for call in model.calls[1:]]


def _codes(client: TestClient, tid: str) -> list[str]:
    return [
        s["data"]["tool"]["code"]
        for s in task(client, tid)["steps"]
        if s["kind"] == "observation" and (s["data"].get("tool") or {}).get("code")
    ]


@pytest.fixture
def vm(client: TestClient, connect):
    """A tool node with docker.logs, logs.search and docker.inspect."""
    node_id, node = tools_node(client, connect, "vm-docker", files=True, extra=("docker.inspect",))
    node.capability_answers["docker.logs"] = LOGS
    return node_id, node


def _long_log(n: int = 400) -> dict:
    lines = "\n".join(f"2026-12-06T10:{i // 60:02d}:{i % 60:02d}Z GET /api 302" for i in range(n))
    return {"container": "proxy", "lines": n, "log": lines, "truncated": False, "masked": 0}


def test_after_three_pages_of_one_log_the_next_ask_points_to_a_search(
    client: TestClient,
    vm,
) -> None:
    _, node = vm
    node.capability_answers["docker.logs"] = _long_log()
    same = tool("vm-docker", "docker.logs", container="proxy", lines=500)
    model = use(
        client,
        same,
        *[same] * (LOG_PAGES_PER_CALL + 2),
        finish("Only access lines."),
        observation_chars=500,
    )
    tid = start(client).json()["id"]
    t = wait_for(client, tid, "done")
    assert len([c for c in node.capability_calls if c["capability"] == "docker.logs"]) == 1
    obs = _observations(model)
    pages = obs[1 : 1 + LOG_PAGES_PER_CALL]
    assert all("continued: earlier lines" in o for o in pages)
    assert "more part(s); ask the same again" in pages[0]
    capped = obs[1 + LOG_PAGES_PER_CALL]
    assert "No next part" in capped and "characters are still not shown" in capped
    assert "logs.search" in capped and '"container": "proxy"' in capped
    assert '"where": "containers"' in capped
    assert "docker.inspect shows its exit code" in capped
    assert '"level": "error"' not in capped  # this node's logs.search has no level filter
    codes = _codes(client, tid)
    assert codes.count("continued") == LOG_PAGES_PER_CALL
    assert codes.count("page_cap") == 2
    assert t["stop_reason"] in (None, "")


def test_a_short_log_read_to_its_end_is_not_capped(client: TestClient, vm) -> None:
    _, node = vm
    node.capability_answers["docker.logs"] = _long_log(60)
    same = tool("vm-docker", "docker.logs", container="proxy", lines=500)
    model = use(client, same, same, same, finish("Read it."), observation_chars=1500)
    tid = start(client).json()["id"]
    wait_for(client, tid, "done")
    assert not any("No next part" in o for o in _observations(model))
    assert "page_cap" not in _codes(client, tid)


def test_the_run_caps_log_pages_over_all_its_log_calls(client: TestClient, vm) -> None:
    _, node = vm
    node.capability_answers["docker.logs"] = _long_log()
    a = tool("vm-docker", "docker.logs", container="proxy", lines=500)
    b = tool("vm-docker", "docker.logs", container="proxy", lines=499)
    c = tool("vm-docker", "docker.logs", container="proxy", lines=498)
    model = use(
        client,
        *[a] * 4,
        *[b] * 4,
        c,
        c,
        finish("Only access lines."),
        observation_chars=500,
        max_same_results=0,  # the fake answers every range with the same log
    )
    tid = start(client).json()["id"]
    wait_for(client, tid, "done")
    codes = _codes(client, tid)
    assert codes.count("continued") == 6  # three of a, three of b; c gets none
    last = _observations(model)[9]
    assert "this run has read 6 log parts already" in last


def test_kept_output_counts_its_parts_and_what_is_left() -> None:
    log = "\n".join(f"line {i}" for i in range(400))
    shown = "[… earlier lines left out]\n" + log[-300:].split("\n", 1)[1]
    kept = KeptOutput.kept(log, shown, newest=True)
    before = kept.left()
    assert 0 < before < len(log)
    kept.next_part(500)
    assert kept.parts == 1 and kept.left() == before - 500


# --- a claim and the source it names ------------------------------------------------------------

READS = {
    "E1": ("docker.logs", {"container": "proxy", "lines": 500}),
    "E2": ("docker.inspect", {"container": "proxy"}),
    "E3": ("logs.search", {"pattern": "error"}),
    "E4": ("logs.search", {"pattern": "oom", "where": "journal"}),
}


def test_a_claim_about_the_journal_citing_a_search_of_everything_is_flagged() -> None:
    found = agent_sources.mismatched("Access to the journal failed so far [E3].", [], READS)
    assert len(found) == 1 and found[0][1] == ["E3"]
    note = agent_sources.wrong_source("Access to the journal failed so far [E3].", [], READS)
    assert "E3 is logs.search" in note and "journal.logs" in note


def test_claims_that_cite_a_read_of_what_they_name_pass() -> None:
    ok = [
        "No OOM in the journal [E4].",
        "The docker logs show only access lines [E1].",
        "docker.inspect shows exit code 137 [E2].",
        "logs.search found no error [E3].",
        "The container restarted 11 times [E2].",  # names no source: left alone
        "The journal holds nothing [E3, E4].",  # one of the marks reads the journal
        "The journal was not read [E9].",  # a mark the run does not have: citation_check's
    ]
    for sentence in ok:
        assert agent_sources.mismatched(sentence, [], READS) == [], sentence


@pytest.mark.parametrize(
    "summary",
    [
        "docker.inspect shows an OOM kill [E1].",
        "The exit code comes from docker.inspect [E1].",
        "Exit code 137 [E1] comes from docker.inspect.",
        "Ich habe docker.inspect gelesen: OOM-Kill [E3].",
        "Version 1.5 runs. journal.logs shows the restarts [E1].",
    ],
)
def test_a_summary_sentence_naming_a_capability_keeps_its_dotted_name(summary: str) -> None:
    # the dot inside "docker.inspect" (or a sentence-ending one after it) is no sentence end
    assert len(agent_sources.mismatched(summary, [], READS)) == 1, summary


def test_a_finding_naming_a_capability_its_evidence_is_not_is_flagged() -> None:
    findings = [{"claim": "docker.inspect shows an OOM kill", "evidence": ["E1"]}]
    found = agent_sources.mismatched("", findings, READS)
    assert [f[0] for f in found] == ["docker.inspect shows an OOM kill"]
    assert agent_sources.mismatched("", [{"claim": "x", "evidence": ["E1"]}], READS) == []


def test_reads_come_from_tool_evidence_only() -> None:
    rows = [
        SimpleNamespace(ref="E1", source={"capability": "docker.logs", "input": {"lines": 5}}),
        SimpleNamespace(ref="E2", source={"path": "notes/x.md"}),
    ]
    assert agent_sources.reads_of(rows) == {"E1": ("docker.logs", {"lines": 5})}


def test_the_draft_goes_back_once_for_a_claim_citing_another_source(
    client: TestClient,
    vm,
) -> None:
    _, node = vm
    node.capability_answers["logs.search"] = {"matches": [], "count": 0, "scanned": 100}
    wrong = finish("Access to the journal failed so far [E1].")
    model = use(
        client,
        tool("vm-docker", "logs.search", pattern="error"),
        wrong,
        wrong,
    )
    tid = start(client).json()["id"]
    t = wait_for(client, tid, "done")
    obs = _observations(model)
    assert "do not show what the claim is about" in obs[1] and "E1 is logs.search" in obs[1]
    assert len(model.calls) == 3  # sent back once, the second draft is delivered
    notes = " ".join(str(n) for n in (t["diagnosis"] or {}).get("notes") or [])
    assert "another source" in notes


def test_the_cap_names_the_level_filter_where_the_search_has_one() -> None:
    log = "\n".join(f"line {i}" for i in range(400))
    kept = KeptOutput.kept(log, "[… earlier lines left out]\n" + log[-300:], newest=True)
    tools = [
        {"node": "vm", "capability": "journal.logs"},
        {
            "node": "vm",
            "capability": "logs.search",
            "input_schema": {"properties": {"pattern": {}, "level": {}}},
        },
    ]
    note = log_page_cap("vm", "journal.logs", {"unit": "proxy.service"}, "E1", kept, 6, tools)
    assert '"where": "journal"' in note and '"unit": "proxy.service"' in note
    assert '"level": "error"' in note and "docker.inspect" not in note


# --- a log search is shown newest first with its totals in front (#569) ---------------------------


def _search(n: int) -> dict:
    lines = [
        {"source": "plex", "line": f"2026-12-06T10:{i:02d}:00Z error number {i}"} for i in range(n)
    ]
    return {
        "counts": {"plex": n},
        "matches": lines,  # oldest first, as the node sends them
        "scanned": {"containers": 1, "container_lines": 90000},
        "total_matches": n + 40,
        "truncated": True,
    }


def test_a_log_search_shows_its_totals_and_the_newest_match_first() -> None:
    from topcoat_hub.agent_prompts import cut, output_text

    text = output_text(_search(50), "logs.search")
    head, first = text.split("\n")[0], text.split("\n")[2]
    assert head.startswith('{"total_matches":90,"truncated":true')
    assert first == "plex | 2026-12-06T10:49:00Z error number 49"
    shown, was_cut = cut(text, 600, newest=False)
    assert was_cut and "error number 49" in shown and "error number 0\n" not in shown
    assert '"total_matches":90' in shown
    # anything else, and a search of another shape, stays JSON
    assert output_text({"matches": [1, 2]}, "logs.search") == '{"matches":[1,2]}'
    assert output_text(_search(1), "files.search").startswith("{")


def test_the_next_part_of_a_log_search_goes_on_to_older_matches(
    client: TestClient,
    vm,
) -> None:
    _, node = vm
    node.capability_answers["logs.search"] = _search(60)
    search = tool("vm-docker", "logs.search", pattern="error")
    model = use(client, search, search, finish("Errors since 10:00."), observation_chars=600)
    tid = start(client).json()["id"]
    wait_for(client, tid, "done")
    first, second = _observations(model)[:2]
    assert "error number 59" in first and '"total_matches":100' in first
    numbers = [[int(x) for x in re.findall(r"error number (\d+)", o)] for o in (first, second)]
    assert numbers[1] and max(numbers[1]) < min(numbers[0])  # the next part: older matches


@pytest.mark.parametrize(
    ("claim", "digest_input", "flagged"),
    [
        ("The container log shows two restarts [E9].", {}, False),
        ("The journal shows a failed mount [E9].", {"since": "24h"}, False),
        ("The journal shows a failed mount [E9].", {"source": "journal"}, False),
        ("The container log shows two restarts [E9].", {"source": "containers"}, False),
        # a digest of another source (an app's own log files) is no read of the journal
        ("The journal shows a failed mount [E9].", {"source": "plex"}, True),
        ("The journal shows a failed mount [E9].", {"source": "containers"}, True),
    ],
)
def test_a_log_digest_counts_as_a_read_of_the_sources_it_summed_up(
    claim: str, digest_input: dict, flagged: bool
) -> None:
    # from the #641 review: an answer backed by a digest was sent back once as "another source"
    reads = {**READS, "E9": ("logs.digest", digest_input)}
    assert bool(agent_sources.mismatched(claim, [], reads)) is flagged
