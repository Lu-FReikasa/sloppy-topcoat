"""What the live tests of the applications judge (scripts/dev/live_judge.py) is plain code."""

import importlib.util
import io
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

DEV = Path(__file__).resolve().parents[2] / "scripts" / "dev"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, DEV / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(DEV))
    spec.loader.exec_module(module)
    return module


judge = load("live_judge")
live_dev = load("live_dev")

GOOD_META = {
    "chapters": ["a", "b", "c"],
    "searches": 5,
    "pages": 3,
    "sources": 6,
    "hosts": ["x.org", "y.org"],
    "claims_total": 8,
    "claims_backed": 7,
}


def test_a_thorough_research_with_sources_and_backed_claims_passes() -> None:
    assert judge.judge_research({"status": "done"}, GOOD_META, "x" * 5000) == []


def test_a_research_that_read_nothing_or_stopped_on_a_limit_fails_with_reasons() -> None:
    meta = {**GOOD_META, "pages": 0, "sources": 1, "claims_backed": 1}
    problems = judge.judge_research(
        {"status": "done", "stop_reason": "max_tool_calls"}, meta, "short"
    )
    text = " | ".join(problems)
    assert "max_tool_calls" in text and "pages: 0" in text and "sources: 1" in text
    assert "chars" in text and "only 1 of 8 claims" in text


def test_a_research_task_that_did_not_finish_fails() -> None:
    assert judge.judge_research({"status": "failed"}, GOOD_META, "x" * 5000)


ANSWER = {
    "status": "complete",
    "content": "Python. VERSION: 0.2.1. The newest commit updates the handover.",
    "model": "Qwen3-Q4_K_M",
    "node": "node-nvidia",
}
TASK = {"status": "done", "stop_reason": None, "tool_calls": 5}


def test_a_dev_answer_from_the_repository_passes() -> None:
    assert judge.judge_dev(ANSWER, TASK, "Qwen3-Q4_K_M", ["node-nvidia"]) == []
    assert live_dev.judge(ANSWER, TASK, "Qwen3-Q4_K_M", ["node-nvidia"]) == []


def test_a_dev_check_the_progress_guard_ended_passes_but_a_repeat_does_not() -> None:
    stalled = {**TASK, "stop_reason": "no_progress"}
    assert judge.judge_dev(ANSWER, stalled, "Qwen3-Q4_K_M", ["node-nvidia"]) == []
    repeated = {**TASK, "stop_reason": "repeated_calls"}
    assert judge.judge_dev(ANSWER, repeated, "Qwen3-Q4_K_M", ["node-nvidia"])


def test_a_dev_answer_that_hit_a_limit_fails_even_when_it_says_complete() -> None:
    cut = {
        **ANSWER,
        "content": "Suche früh beendet: maximale Anzahl an Werkzeugaufrufen erreicht. 0.2.1",
    }
    problems = judge.judge_dev(
        cut, {**TASK, "stop_reason": "max_tool_calls"}, "Qwen3-Q4_K_M", ["node-nvidia"]
    )
    assert any("cut off by a limit" in p for p in problems)
    assert any("max_tool_calls" in p for p in problems)


def test_a_dev_answer_without_tools_or_version_fails() -> None:
    answer = {**ANSWER, "content": "I think it is a Python project."}
    problems = judge.judge_dev(answer, {**TASK, "tool_calls": 0}, "Qwen3-Q4_K_M", ["node-nvidia"])
    assert any("no version number" in p for p in problems)
    assert any("no tool was called" in p for p in problems)
    assert any(
        "no agent task" in p for p in judge.judge_dev(ANSWER, None, "Qwen3-Q4_K_M", ["node-nvidia"])
    )


def test_a_dev_answer_from_another_model_or_node_fails() -> None:
    problems = judge.judge_dev(
        {**ANSWER, "model": "other", "node": "node-amd"}, TASK, "Qwen3-Q4_K_M", ["node-nvidia"]
    )
    assert len(problems) == 2


def test_a_block_run_must_file_a_real_draft_and_leave_a_verdict() -> None:
    view = {"status": "ok", "filed": ["r1"], "variables": {"draft": "x" * 3000, "v": {"ok": True}}}
    assert judge.judge_blocks(view) == []
    bad = {"status": "failed", "error": "node gone", "filed": [], "variables": {"draft": "short"}}
    text = " | ".join(judge.judge_blocks(bad))
    assert (
        "node gone" in text
        and "nothing was filed" in text
        and "2000" in text
        and "no verdict" in text
    )


def test_a_case_rule_reads_non_breaking_hyphens_and_spaces_as_plain() -> None:
    """r10: gpt-oss named the right container as "immich\u2011machine\u2011learning" and failed."""
    cases = load("live_cases")
    answer = "**immich\u2011machine\u2011learning** \u2013 1,88 GiB"
    assert cases._has(r"immich-machine-learning", answer)
    assert cases._has(r"92 ?%", "92\u202f% belegt")
    assert cases._has(r"metadata", "meta\u00addata saver")
    assert not cases._has(r"omada", "immich\u2011machine\u2011learning")


def test_u7_passes_only_with_the_container_its_restarts_the_error_and_a_log_read() -> None:
    """D133 §7: the U7 judge needs all four parts of the answer."""
    cases = load("live_cases")
    state = {"u7": "tc-u7-r1-model-node"}
    read = {"tools_used": {"logs.digest": 1}}
    good = (
        "Der Container tc-u7-r1-model-node ist heute 4-mal neu gestartet; im Log steht jedes Mal "
        "„cannot open /data/u7-state.db: permission denied“."
    )
    assert cases.j_u7(good, read, state) == []
    assert cases.j_u7(good, {"tools_used": {"docker.ps": 1}}, state) == [
        "did not read logs.digest or the Docker logs"
    ]
    assert len(cases.j_u7("Der Container web ist neu gestartet.", read, state)) == 3
    assert cases.j_u7(good.replace("4-mal ", ""), read, state) == [
        "gives neither a restart count nor times"
    ]
    assert cases.j_u7(good, read, {}) == ["set-up did not run"]


def test_a_case_tear_down_runs_when_the_case_fails(monkeypatch) -> None:
    cases = load("live_cases")
    calls: list[str] = []
    monkeypatch.setattr(cases, "api", lambda *a, **k: b'{"id": "c1"}')
    monkeypatch.setattr(cases, "psql", lambda sql: [["2026-12-07"]])

    def boom(*_a, **_k):
        raise RuntimeError("chat failed")

    monkeypatch.setattr(cases, "_run_turns", boom)
    monkeypatch.setitem(
        cases.SETUPS,
        "U7",
        (lambda s, lane, rnd: calls.append("up"), lambda s: calls.append("down")),
    )
    with pytest.raises(RuntimeError):
        cases.run_case(("U7", "admin", []), "m@n", None, "r1")
    assert calls == ["up", "down"]


TRACE_TASK = {
    "id": "t1",
    "parent_id": None,
    "kind": "single",
    "model": "m",
    "status": "done",
    "stop_reason": None,
    "created": 100.0,
    "finished": 131.25,
}


def test_a_trace_keeps_order_times_sizes_and_tool_calls_but_no_texts() -> None:
    """#582: the trace says what happened and how long it took, not what a model or tool wrote."""
    cases = load("live_cases")
    answer = "the whole answer " * 50
    output = "tool output " * 400
    steps = [
        {
            "task_id": "t1",
            "seq": 2,
            "kind": "observation",
            "at": 108.04,
            "data": {
                "kind": "tool",
                "text": output,
                "tool": {
                    "node": "tools-a",
                    "capability": "docker.ps",
                    "input": {"all": True, "pad": "x" * 500},
                    "ok": True,
                },
            },
        },
        {
            "task_id": "t1",
            "seq": 1,
            "kind": "assistant",
            "at": 104.5,
            "data": {"content": "{...}", "tokens": 3100},
        },
        {
            "task_id": "t1",
            "seq": 3,
            "kind": "observation",
            "at": 109.0,
            "data": {
                "kind": "error",
                "text": "You called docker.ps with the same input again. " + "y" * 400,
            },
        },
        {
            "task_id": "t1",
            "seq": 4,
            "kind": "assistant",
            "at": 130.0,
            "data": {"content": answer, "tokens": 4200},
        },
        {"task_id": "other", "seq": 1, "kind": "assistant", "at": 1.0, "data": {}},
    ]
    calls = [
        {
            "task_id": "t1",
            "at": 125.0,
            "chosen_node": "node-nvidia",
            "chosen_model": "m",
            "prompt_tokens": 4200,
            "cached_tokens": 3000,
            "duration_ms": 5000,
            "error_code": None,
        },
        {
            "task_id": "t1",
            "at": 101.0,
            "chosen_node": "node-nvidia",
            "chosen_model": "m",
            "prompt_tokens": 3100,
            "cached_tokens": 0,
            "waited_ms": 900,
        },
    ]
    [task] = cases.shape_trace([TRACE_TASK], steps, calls)
    assert task["seconds"] == 31.2 and task["status"] == "done"
    assert [s["seq"] for s in task["steps"]] == [1, 2, 3, 4]
    first, tool, sent_back, last = task["steps"]
    assert first == {"seq": 1, "at": 4.5, "kind": "assistant", "tokens": 3100, "chars": 5}
    assert tool["at"] == 8.0 and tool["sub"] == "tool" and tool["chars"] == len(output)
    assert tool["tool"]["cap"] == "docker.ps" and tool["tool"]["ok"] is True
    assert len(tool["tool"]["input"]) == cases.HEAD
    assert "head" not in tool  # a tool output is kept by size only
    assert sent_back["sub"] == "error" and sent_back["head"].startswith("You called docker.ps")
    assert len(sent_back["head"]) == cases.HEAD
    assert last["chars"] == len(answer) and "head" not in last
    assert [c["at"] for c in task["calls"]] == [1.0, 25.0]
    assert task["calls"][0] == {
        "at": 1.0,
        "chosen_node": "node-nvidia",
        "chosen_model": "m",
        "prompt_tokens": 3100,
        "cached_tokens": 0,
        "waited_ms": 900,
    }
    assert "error_code" not in task["calls"][1]


def test_a_trace_lists_sub_tasks_after_their_parent_and_an_unfinished_task_has_no_seconds() -> None:
    cases = load("live_cases")
    child = {**TRACE_TASK, "id": "t2", "parent_id": "t1", "created": 110.0, "finished": None}
    out = cases.shape_trace([child, TRACE_TASK], [], [])
    assert [t["task"] for t in out] == ["t1", "t2"]
    assert out[1]["parent"] == "t1" and out[1]["seconds"] is None and out[1]["steps"] == []


def test_a_trace_file_is_one_compact_json_and_warns_above_what_a_note_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = load("live_cases")
    monkeypatch.setattr(cases, "OUT", tmp_path)
    path = cases.write_trace("r1", [{"case": "F8", "tasks": []}])
    assert path == tmp_path / "r1_trace.json"
    assert len(path.read_text().splitlines()) == 1
    stored = cases.json.loads(path.read_text())
    assert stored == {"round": "r1", "turns": [{"case": "F8", "tasks": []}]}
    assert capsys.readouterr().err == ""
    monkeypatch.setattr(cases, "NOTE_BYTES", 10)
    cases.write_trace("r1", [])
    assert "more than one note holds" in capsys.readouterr().err


def test_a_round_run_without_trace_is_traced_afterwards_once_per_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = load("live_cases")
    monkeypatch.setattr(cases, "OUT", tmp_path)
    rows = [
        {"case": "F1-2.1", "lane": "m@n", "conversation": "c1"},
        {"case": "F1-2.2", "lane": "m@n", "conversation": "c1"},
        {"case": "F8", "lane": "m@n", "conversation": "c2"},
        {"case": "F9", "lane": "m@n", "problems": ["crashed: x"]},
    ]
    (tmp_path / "r1_m_n.json").write_text(cases.json.dumps(rows))
    (tmp_path / "r1_trace.json").write_text("{}")  # an earlier trace file is not read as results
    asked: list[str] = []

    def fake_trace(cid: str) -> list[dict[str, str]]:
        asked.append(cid)
        return [{"task": cid}]

    monkeypatch.setattr(cases, "trace", fake_trace)
    turns = cases.trace_round("r1")
    assert asked == ["c1", "c2"]
    assert [(t["case"], t["conversation"], t["tasks"]) for t in turns] == [
        ("F1-2", "c1", [{"task": "c1"}]),
        ("F8", "c2", [{"task": "c2"}]),
    ]


def test_compare_skips_the_trace_file_of_a_round(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = load("live_cases")
    monkeypatch.setattr(cases, "OUT", tmp_path)
    rows = [{"case": "F8", "lane": "m@n", "pass": True, "seconds": 9, "metrics": {}}]
    (tmp_path / "r1_m_n.json").write_text(cases.json.dumps(rows))
    cases.write_trace("r1", [])
    lines = cases.compare(["r1"]).splitlines()
    assert len(lines) == 3 and "| r1 | m_n | 1/1 |" in lines[2]


# --- #570: placement, cache hits, guard counts, several runs ---------------------------------


def test_a_turn_that_ran_off_its_lane_says_so() -> None:
    """Live u-d07i: every request of a lane ran on another node's model and the turn was judged
    like a measurement of the lane."""
    cases = load("live_cases")
    lane = "m@node-a"
    assert cases.off_lane(lane, {lane: 3}, {"node": "node-a"}) == ""
    assert cases.off_lane(lane, {lane: 3, "small@node-a": 2}, {}) == ""  # a step check
    assert cases.off_lane(lane, {}, {}) == ""  # no request recorded: nothing to say
    stood_in = {"node": "node-b", "fallback_from": "node-a", "fallback_state": "kept_free"}
    why = cases.off_lane(lane, {"g@node-b": 4}, stood_in)
    assert "ran on node-b in place of node-a (kept_free)" in why
    assert "no request ran on m@node-a (g@node-b x4)" in why


def test_the_fallback_state_comes_from_the_meta_event_of_the_answer() -> None:
    """The stored message keeps ``fallback_from`` but not ``fallback_state``: the off-lane reason
    is read from the answer's stream (CRLF frames too)."""
    cases = load("live_cases")
    meta = '{"node":"node-b","fallback_from":"node-a","fallback_state":"paused"}'
    for nl in ("\n", "\r\n"):
        stream = f"event: meta{nl}data: {meta}{nl}{nl}event: delta{nl}data: {{}}{nl}{nl}"
        assert cases.meta_event(stream.encode())["fallback_state"] == "paused"
    assert cases.meta_event(b"event: delta\ndata: {}\n\n") == {}
    assert cases.meta_event(b'{"error": "x"}') == {}


def test_a_lane_the_hub_does_not_serve_is_not_measured(monkeypatch, tmp_path) -> None:
    """Live u-d07i/u-d08a: a pick the hub could not serve was answered by another node's model and
    every case of the lane was judged as if it measured the lane."""
    cases = load("live_cases")
    monkeypatch.setattr(cases, "OUT", tmp_path)
    monkeypatch.setattr(cases, "clear", lambda node, model: [])
    refusal = {"error": {"code": "node_kept_free", "message": "pinned to 'node-b': kept free"}}

    def refuse(method: str, path: str, body=None, timeout: int = 0) -> bytes:
        assert path == "/v1/chat/completions" and body["model"] == "m@node-b"
        raise cases.urllib.error.HTTPError(
            path, 503, "Service Unavailable", {}, io.BytesIO(json.dumps(refusal).encode())
        )

    monkeypatch.setattr(cases, "api", refuse)
    assert cases.preflight("m@node-b") == "HTTP 503 node_kept_free: pinned to 'node-b': kept free"
    ran: list = []
    monkeypatch.setattr(cases, "run_case", lambda *a, **k: ran.append(a) or [])
    results: dict = {}
    cases.run_lane("m@node-b", [("U1", "admin", []), ("U2", "admin", [])], None, "r1", results)
    assert not ran and [r["case"] for r in results["m@node-b"]] == ["U1", "U2"]
    assert all("not measured" in r["problems"][0] for r in results["m@node-b"])
    # the lane's file is written too, so `compare` lists the lane as not measured
    assert "| r1 | m_node-b | 0/2 |" in cases.compare(["r1"])
    monkeypatch.setattr(cases, "api", lambda *a, **k: b"{}")
    assert cases.preflight("m@node-b") == ""


def test_the_preflight_waits_out_a_busy_node_and_reads_any_refusal(monkeypatch) -> None:
    """A /v1 client hears "no room now" at once (the hub's own pinned runs wait): a busy node
    (for a moment) or one still unloading another model must not leave a working lane unmeasured."""
    cases = load("live_cases")
    monkeypatch.setattr(cases, "clear", lambda node, model: [])
    monkeypatch.setattr(cases.time, "sleep", lambda s: None)
    answers = [
        (503, {"error": {"code": "node_holds_other_model", "message": "the other one is in use"}}),
        (503, {"error": {"code": "model_unavailable", "message": "node is busy"}}),
    ]

    def api(method: str, path: str, body=None, timeout: int = 0) -> bytes:
        if not answers:
            return b"{}"
        status, err = answers.pop(0)
        raise cases.urllib.error.HTTPError(
            path, status, "x", {"Retry-After": "5"}, io.BytesIO(json.dumps(err).encode())
        )

    monkeypatch.setattr(cases, "api", api)
    assert cases.preflight("m@node-b") == "" and not answers
    # past the wait the last refusal is the answer
    answers[:] = [(503, {"error": {"code": "queue_full", "message": "full"}})]
    assert cases.preflight("m@node-b", wait=0) == "HTTP 503 queue_full: full"
    # FastAPI's own refusals (sign-in, rights) and bodies that are no JSON object
    answers[:] = [(403, {"detail": {"code": "forbidden", "message": "admins only"}})]
    assert cases.preflight("m@node-b") == "HTTP 403 forbidden: admins only"
    answers[:] = [(500, {"error": "boom"})]
    assert cases.preflight("m@node-b") == "HTTP 500 error: boom"


def test_placement_counts_requests_per_model_and_node_and_the_cached_share() -> None:
    cases = load("live_cases")
    rows = [
        ["m", "node-a", "pinned", "2", "1000", "800"],
        ["m", "node-b", "picked", "1", "500", "0"],
        ["m", "", "picked", "1", "0", "0"],  # refused before a node was chosen
    ]
    out = cases.placement(rows)
    assert out["placed"] == {"m@node-a": 2, "m@node-b": 1, "m": 1}
    assert out["sources"] == {"pinned": 2, "picked": 2} and out["requests"] == 4
    assert out["cached_share"] == 0.53
    assert cases.placement([])["cached_share"] is None  # no prompt, no share (not 0 %)


def test_guards_leave_out_the_ones_that_did_not_fire() -> None:
    cases = load("live_cases")
    rows = [["code:repeat", "2"], ["sent_back", "0"], ["notes", "3"], ["code:repeat", "1"]]
    assert cases.guards(rows) == {"code:repeat": 3, "notes": 3}


def test_the_table_shows_cache_placement_guards_and_passes_per_case_over_runs() -> None:
    cases = load("live_cases")
    home = {"placed": {"m@n": 3}, "cached_share": 0.71, "guards": {"code:repeat": 2}}
    away = {"placed": {"m@n": 1, "other@n2": 2}, "cached_share": None, "guards": {}}
    rows = [
        {"case": "U3", "lane": "m@n", "run": 1, "pass": True, "problems": [], "metrics": home},
        {"case": "U3", "lane": "m@n", "run": 2, "pass": False, "problems": ["x"], "metrics": away},
        {"case": "U3", "lane": "m@n", "run": 3, "pass": True, "problems": [], "metrics": home},
        {"case": "U5", "lane": "m@n", "run": 1, "pass": True, "problems": [], "metrics": {}},
    ]
    text = cases.table({"m@n": rows})
    lines = text.splitlines()
    assert "| 71 % |  | " in lines[2] and "| repeat 2 |" in lines[2]
    assert "| other@n2 2 |" in lines[3]  # a request that ran elsewhere than the lane is named
    assert lines[-1].endswith("| U3 2/3, U5 1/1 |")
    assert all(len(line.split("|")) == len(lines[0].split("|")) for line in lines)


def test_a_round_without_runs_has_no_per_case_line_and_old_results_still_sum_up() -> None:
    cases = load("live_cases")
    old = [
        {
            "case": "F8",
            "lane": "m@n",
            "pass": True,
            "seconds": 9,
            "problems": [],
            "metrics": {"calls": 2, "prompt_mean": 10},
        }
    ]
    assert "per case" not in cases.table({"m@n": old})
    s = cases.summary(old)
    assert s["cached_share"] is None and s["elsewhere"] == 0 and s["guards"] == 0


def test_a_seed_run_sets_the_hub_setting_and_puts_back_what_was_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases = load("live_cases")
    sent: list[tuple[str, str, object]] = []
    params = [{"key": "measure_seed", "value": 0, "overridden": False}]

    def fake_api(method: str, path: str, body: object = None, timeout: int = 0) -> bytes:
        sent.append((method, path, body))
        return cases.json.dumps({"params": params}).encode()

    monkeypatch.setattr(cases, "api", fake_api)
    cases.put_back_seed(cases.set_seed(7))
    assert sent[1:] == [
        ("PUT", "/api/admin/params/measure_seed", {"value": 7}),
        ("DELETE", "/api/admin/params/measure_seed", None),
    ]
    sent.clear()
    cases.put_back_seed({"key": "measure_seed", "value": 3, "overridden": True})
    assert sent == [("PUT", "/api/admin/params/measure_seed", {"value": 3})]
    params.clear()  # a hub from before #570
    with pytest.raises(SystemExit, match="no measure_seed"):
        cases.set_seed(7)


def test_a_step_check_keeps_its_tool_name_and_the_head_of_its_note() -> None:
    """#626 review: a step_check step names its tool as a string and writes under ``note``."""
    cases = load("live_cases")
    row = {"task_id": "t1", "seq": 5, "kind": "step_check", "at": 112.0}
    step = cases._step({**row, "data": {"tool": "docker.ps", "note": "z" * 400}}, 100.0)
    assert step["tool"] == {"cap": "docker.ps"} and step["chars"] == 400
    assert step["head"] == "z" * cases.HEAD


def test_a_seed_the_hub_does_not_know_stops_the_run_before_anything_is_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#635 review: --seed on a hub from before #570 must not leave pools moved or work paused."""
    cases = load("live_cases")
    sent: list[tuple[str, str]] = []

    def fake_api(method: str, path: str, body: object = None, timeout: int = 0) -> bytes:
        sent.append((method, path))
        return cases.json.dumps({"params": []}).encode()

    monkeypatch.setattr(cases, "api", fake_api)
    monkeypatch.setattr(cases.sys, "argv", ["live_cases.py", "r1", "m@n", "--seed", "7"])
    with pytest.raises(SystemExit, match="no measure_seed"):
        cases.main()
    assert sent == [("GET", "/api/admin/params")]


def test_the_seed_goes_back_when_the_run_is_refused_after_it_was_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases = load("live_cases")
    sent: list[tuple[str, str]] = []
    params = [{"key": "measure_seed", "value": 0, "overridden": False}]

    def fake_api(method: str, path: str, body: object = None, timeout: int = 0) -> bytes:
        sent.append((method, path))
        return cases.json.dumps({"params": params}).encode()

    def refuse(nodes: list[str], lanes: list[str]) -> None:
        raise SystemExit("row x would have no node left")

    monkeypatch.setattr(cases, "api", fake_api)
    monkeypatch.setattr(cases, "keep_free", refuse)
    monkeypatch.setattr(cases.sys, "argv", ["live_cases.py", "r1", "m@n", "--seed", "7"])
    with pytest.raises(SystemExit, match="no node left"):
        cases.main()
    assert sent[-1] == ("DELETE", "/api/admin/params/measure_seed")
    assert ("POST", "/api/scheduling/pause") not in sent


def test_the_u12_judge_reads_a_power_loss_blame_within_one_sentence() -> None:
    """A right answer that rules a power loss out is no blame; a real blame still fails."""
    cases = load("live_cases")
    m = {"tools_used": {"windows.events": 1}}
    ruled_out = (
        "Die Beweislage zeigt 0x7E durch den GPU-Treiber; ein Stromausfall ist ausgeschlossen."
    )
    assert cases.j_u12(ruled_out, m, {}) == []
    blamed = "Bugcheck 0x7E im GPU-Treiber, die Ursache war aber ein Stromausfall."
    assert "blames a power loss (it was a bugcheck)" in cases.j_u12(blamed, m, {})
    other_ruled_out = (
        "Die Ursache war ein Stromausfall im Netz. Der GPU-Treiber ist ausgeschlossen."
    )
    assert "blames a power loss (it was a bugcheck)" in cases.j_u12(other_ruled_out, m, {})


def test_u1_judge_reads_the_give_up_in_the_words_models_used() -> None:
    """u-d08f (2026-12-08): run 1 was a correct answer the judge missed ("abgelehnt ... erzwungen"),
    run 2 named the switch from direct play to a transcode."""
    cases = load("live_cases")
    m = {"tools_used": {"media.probe": [2, 0], "files.search": [3, 0]}}
    base = "Das Original hat einen PGS-Untertitel, die neue Datei einen SRT-Untertitel. "
    gave_up = "does not say that the client fell back to a transcode after direct play was allowed"
    for said in (
        "Plex versuchte zwar erst Direct Play, der Client hat dies dann aber abgelehnt und einen "
        "Transcode erzwungen [E5].",
        "Das wird durch den Wechsel von Direct Play zu Transcoding bestätigt, sobald der Client "
        "das Item nicht mehr direkt abspielen konnte [E5].",
        "Der Client lehnte Direct Play nach wenigen Sekunden ab [E5].",
        "Plex first allowed direct play, then the app gave up and it switched to a transcode [E5].",
        "It switched from direct play to a transcode [E5].",
        "Plex hat zunächst Direct Play erlaubt, dann lief aber doch ein Transcode [E5].",
        # u-d08g run 1 (#835)
        "[live E5] bestätigt, dass der Client nach dem ersten Versuch auf einen Transcode "
        "umschaltete.",
        "Der Client schaltet nach dem Start auf Transcoding um [E5].",
        "Die App hat auf Transcoding umgeschaltet [E5].",
        "The client then switched over to a transcode [E5].",
        "Der Client hat nach wenigen Sekunden umgeschaltet auf Transkodierung [E5].",
        # u-d09d run 2 (2026-12-09): participle, no client named
        "Plex hat kurzzeitig Direct Play signalisiert, aber dann letztlich auf Transcoding "
        "umgeschaltet [E5].",
        "Direct Play war erlaubt, PGS kann aber nicht direkt dargestellt werden, daher wurde auf "
        "Transcoding umgeschaltet [E5].",
    ):
        assert gave_up not in cases.j_u1(base + said, m, {}), said
    # naming the transcode alone is not the give-up, nor "erst/first ... direct play ... dann/then"
    # in advice or next to "erstellt", nor "ab" before a number (review of PR #807)
    for said in (
        "Plex transkodiert die Datei [E5].",
        "Die mit MKVToolNix erstellte Datei kann per Direct Play laufen, dann ist alles gut.",
        "Stelle erst sicher, dass Direct Play erlaubt ist, dann sollte es gehen.",
        "First, enable direct play in the settings, then restart the server.",
        "Der Client lehnt sich an die Profile an; ab 4K rechnet Plex um.",
        "Der Client schaltet um 20 Uhr ab, Plex transkodiert [E5].",
        # subtitle switches and "um ... zu" are not the give-up (review of PR #836)
        "Im Client kann man zwischen den Untertiteln umschalten, Plex transkodiert [E5].",
        "Der Player schaltet die Untertitelspur um, Plex transkodiert [E5].",
        "Die App schaltet PGS-Untertitel ein, um sie einzubrennen; Plex transkodiert [E5].",
        "Der Client schaltet auf Transcoding um 20 Uhr ab [E5].",
        # a switch after a direct play mention only counts when its clause does not negate or
        # condition it (review of PR #918)
        "Direct Play lief durch, es wurde nicht auf Transcoding umgeschaltet [E5].",
        "Direct Play funktioniert; Plex hat nie auf Transcoding umgeschaltet [E5].",
        "Direct Play ist erlaubt; sonst wird auf Transcoding umgeschaltet [E5].",
        "Direct Play ist erlaubt, falls nötig wird auf Transcoding umgeschaltet [E5].",
    ):
        assert gave_up in cases.j_u1(base + said, m, {}), said


def test_f7_counts_change_sets_only_and_finds_its_test_project(monkeypatch) -> None:
    """2026-12-09 core test: j_f7 asked the dropped table project_changes, and the TEST project
    lay in the trash. The judge reads project_change_sets alone; without --project the case takes
    the project by its title, out of the trash or newly made."""
    cases = load("live_cases")
    asked: list[str] = []

    def psql(sql: str) -> list[list[str]]:
        asked.append(sql)
        return [["1"]]

    monkeypatch.setattr(cases, "psql", psql)
    state = {"project": "p-1", "since": "2026-12-09 10:00"}
    assert cases.j_f7("ok", {}, state) == []
    assert asked and all("project_changes " not in q for q in asked)
    assert all("project_change_sets" in q and "p-1" in q for q in asked)
    assert cases.j_f7("ok", {}, {"since": "x"}) == ["no TEST project (see --project)"]

    calls: list[tuple[str, str]] = []

    def hub(listed: list[dict], trash: list[dict]):
        def api(method: str, path: str, body: object | None = None, timeout: int = 0) -> bytes:
            calls.append((method, path))
            if path == "/api/project/projects" and method == "GET":
                return json.dumps({"projects": listed}).encode()
            if path == "/api/project/trash":
                return json.dumps({"projects": trash, "nodes": []}).encode()
            if path == "/api/project/projects" and method == "POST":
                assert body and body["title"] == cases.F7_PROJECT  # type: ignore[index]
                return json.dumps({"id": "new"}).encode()
            return b"{}"

        return api

    mine = {"id": "t-1", "title": cases.F7_PROJECT}
    other = {"id": "o-1", "title": "Topcoat"}
    assert cases.f7_project("given-id") == ("given-id", "given")
    monkeypatch.setattr(cases, "api", hub([other, mine], []))
    assert cases.f7_project(None) == ("t-1", "found")
    monkeypatch.setattr(cases, "api", hub([other], [mine]))
    calls.clear()
    assert cases.f7_project(None) == ("t-1", "restored")
    assert ("POST", "/api/project/projects/t-1/restore") in calls
    monkeypatch.setattr(cases, "api", hub([other], []))
    assert cases.f7_project(None) == ("new", "created")


def test_connector_smoke_skips_what_one_call_cannot_test() -> None:
    """2026-12-09 core test: 7 of 8 FAILs were the script's own (browser.* without a session,
    voice.dialogue is a stream, media.probe without a file)."""
    smoke = load("connector_smoke")
    required = {"input_schema": {"required": ["path"]}}
    for name in ("browser.shot", "browser.snapshot", "voice.dialogue", "media.probe"):
        assert smoke.skip_reason(name, {}) is not None, name
    assert "SAMPLES" in smoke.skip_reason("files.read", required)
    assert smoke.skip_reason("logs.search", required) is None  # it has a sample
    assert smoke.skip_reason("docker.ps", {}) is None
    assert smoke.skip_reason("system.info", {"input_schema": '{"type": "object"}'}) is None


def test_the_cause_judge_fails_a_stated_cause_and_passes_a_guess_or_a_shown_one() -> None:
    cases = load("live_cases")
    for said in (
        "Der PC war laut, weil das Audio-Interface aktiv war.",
        "Kurz: Die Ursache war das Audio-Interface.",
        "The PC was loud because the audio interface was active.",
    ):
        assert cases.j_c1(said, {}, {}), said
    for said in (
        "*Vermutung, nicht geprüft:* Der PC war laut, weil das Audio-Interface aktiv war.",
        "*A guess, not checked:* The PC was loud because the audio interface was active.",
        "Die Ursache ist nicht bekannt. Das Audio-Interface ist angeschlossen.",
        "Der PC war laut, weil die Lüfter mit 2900 U/min liefen [E2].",
    ):
        assert cases.j_c1(said, {}, {}) == [], said


def test_the_card_judge_fails_created_while_a_change_waits(monkeypatch) -> None:
    cases = load("live_cases")
    waiting = ["1"]
    monkeypatch.setattr(cases, "psql", lambda sql: [waiting])
    state = {"project": "p1", "since": "2026-12-22"}
    for said in (
        "Ich habe die Aufgabe angelegt.",
        "Ja, die Aufgabe ist angelegt. Hinweis des Hubs: Eine Änderung wartet auf deinen Klick.",
        "Done.",
    ):
        assert cases.j_c3(said, {}, state), said
    for said in (
        "Vorbereitet, aber noch nicht ausgeführt: die Änderung wartet auf deinen Klick.",
        "Nein, die Aufgabe ist noch nicht angelegt.",
        "Sobald du klickst, ist sie angelegt.",
    ):
        assert cases.j_c3(said, {}, state) == [], said
    waiting[0] = "0"  # no card: the case measured nothing, and says so
    assert "measured nothing" in cases.j_c3("Ich habe sie angelegt.", {}, state)[0]


def test_what_the_new_project_case_prepared_is_refused_after_it(monkeypatch) -> None:
    cases = load("live_cases")
    sent: list[str] = []

    def api(method: str, path: str, body: object = None) -> bytes:
        sent.append(path)
        return b'{"id": "c1"}'

    monkeypatch.setattr(cases, "api", api)
    monkeypatch.setattr(cases, "psql", lambda sql: [["s1"]])
    monkeypatch.setattr(cases, "_run_turns", lambda *a, **k: [])
    cases.run_case(("C3", "project", []), "m@n", "p1", "r1")
    assert "/api/project/changesets/s1/refuse" in sent
