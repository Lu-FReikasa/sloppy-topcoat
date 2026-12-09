"""The A/B measurement of #354 (scripts/dev/research_ab.py): its numbers and rule are plain code."""

# ruff: noqa: E501  (the step tables read best one event per line)

import json
import random
from pathlib import Path

from tests.test_live_scripts import DEV, load

ab = load("research_ab")


def steps() -> list[dict]:
    return [
        {"event": "step", "path": "stack[0]", "b": "ask", "state": "start", "at": 100.0},
        {"event": "call", "path": "stack[0]", "b": "ask", "node": "node-amd", "at": 100.0},
        {"event": "step", "path": "stack[0]", "b": "ask", "state": "done", "out": "subs", "at": 110.0},
        # two parts side by side from 110 to 150 and 120 to 140
        {"event": "step", "path": "stack[2].stack[0][0]", "b": "agent", "state": "start", "at": 110.0},
        {"event": "step", "path": "stack[2].stack[1][0]", "b": "agent", "state": "start", "at": 120.0},
        {"event": "activity", "path": "stack[2].stack[1][0]", "what": "tools_wait", "at": 121.0},
        {"event": "step", "path": "stack[2].stack[1][0]", "b": "agent", "state": "done", "at": 140.0},
        {"event": "step", "path": "stack[2].stack[0][0]", "b": "agent", "state": "end", "at": 150.0},
        {"event": "step", "path": "stack[5]", "b": "set", "state": "done", "out": "draft", "at": 160.0},
        {
            "event": "step", "path": "stack[6]", "b": "compare", "state": "done", "out": "verdict",
            "preview": json.dumps({"ok": False, "issues": ["a", "b"], "model": "rule"}), "at": 170.0,
        },
        {"event": "step", "path": "stack[7].stack[0]", "b": "revise", "state": "done", "out": "draft", "at": 190.0},
        {"event": "loop_end", "path": "stack[7]", "reason": "done", "rounds": 1, "at": 195.0},
        {"event": "run", "status": "ok", "at": 200.0},
    ]  # fmt: skip


META = {
    "sources": 6, "hosts": ["a.org", "b.org", "c.org"], "searches": 4, "pages": 5, "claims_total": 10,
    "claims_backed": 8, "chapters": ["x", "y", "z"], "complete": True, "end_reason": None,
    "models": [{"model": "m", "node": "node-nvidia", "ms": 30000}],
    "pool": {"parts": 3, "parts_failed": [2], "duplicate_reads": 4},
}  # fmt: skip


def test_measure_reads_the_report_and_the_steps() -> None:
    r = ab.measure({"status": "ok", "filed": ["r1"], "steps": steps()}, META, "x" * 5000)
    assert r["wall_s"] == 100 and r["first_draft_s"] == 60
    assert r["backed_share"] == 0.8 and r["hosts"] == 3 and r["chapters"] == 3
    assert r["first_check_issues"] == 2 and r["revisions"] == 1 and r["loop_end"] == "done"
    assert r["parts"] == 3 and r["parts_failed"] == 1 and r["duplicate_reads"] == 4
    assert r["busy_s"] == {"node-amd": 10, "node-nvidia": 30} and r["waits"] == 1
    assert r["parallel_share"] == 0.2  # 120 to 140 of 100 to 200: two agents at once
    assert r["floor"] == []  # above live_judge's floor


def test_a_run_without_a_report_is_below_the_floor() -> None:
    r = ab.measure({"status": "failed", "filed": [], "steps": steps()}, {}, "")
    assert r["floor"] == ["no report was filed"] and r["sources"] == 0


def results(team: dict, base: dict, n: int = 8) -> dict:
    return {
        f"{q:02d}": {"research_report": dict(base), "research_team": dict(team)}
        for q in range(1, n + 1)
    }


BASE = {"claims_total": 10, "claims_backed": 7, "sources": 5, "hosts": 3, "wall_s": 400}
TEAM = {"claims_total": 10, "claims_backed": 8, "sources": 9, "hosts": 5, "wall_s": 480}


def key_and_prefs(team_wins: int, n: int = 8) -> tuple[dict, dict]:
    key, prefs = {}, {}
    for q in range(1, n + 1):
        k = f"{q:02d}"
        key[k] = (
            {"A": "research_team", "B": "research_report"}
            if q % 2
            else {"A": "research_report", "B": "research_team"}
        )
        team_letter = "A" if q % 2 else "B"
        prefs[k] = team_letter if q <= team_wins else ("B" if team_letter == "A" else "A")
    return key, prefs


def test_the_candidate_is_adopted_when_every_part_of_the_rule_holds() -> None:
    key, prefs = key_and_prefs(6)
    lines = ab.decide(results(TEAM, BASE), key, prefs, "research_report", "research_team")
    assert lines[-1] == "ADOPT", lines
    assert "6 of 8" in lines[-2]


def test_five_of_eight_preferences_keep_the_baseline() -> None:
    key, prefs = key_and_prefs(5)
    assert (
        ab.decide(results(TEAM, BASE), key, prefs, "research_report", "research_team")[-1] == "KEEP"
    )


def test_too_slow_or_a_lower_backed_share_keeps_the_baseline() -> None:
    key, prefs = key_and_prefs(8)
    slow = {**TEAM, "wall_s": 501}  # 1.2525x
    assert (
        ab.decide(results(slow, BASE), key, prefs, "research_report", "research_team")[-1] == "KEEP"
    )
    weaker = {**TEAM, "claims_backed": 6}
    lines = ab.decide(results(weaker, BASE), key, prefs, "research_report", "research_team")
    assert lines[-1] == "KEEP" and any("LOWER" in line for line in lines)


def test_without_preferences_the_decision_stays_open() -> None:
    assert (
        ab.decide(results(TEAM, BASE), {}, None, "research_report", "research_team")[-1] == "OPEN"
    )


def test_the_blind_pair_names_both_programs_once() -> None:
    pair = ab.blind(1, "research_report", "research_team", random.Random(3))  # noqa: S311 - a test order
    assert sorted(pair.values()) == ["research_report", "research_team"] and set(pair) == {"A", "B"}


def test_the_example_question_list_holds_eight_public_questions() -> None:
    questions = json.loads(Path(DEV / "research_ab.example.json").read_text())
    assert len(questions) == 8 and all(isinstance(q, str) and q.strip() for q in questions)


def test_a_run_over_two_questions_writes_results_pairs_and_key(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    started: list[dict] = []

    def fake_api(method: str, path: str, body: object | None = None) -> object:
        if method == "POST" and path == "/api/blocks/runs":
            started.append(body)  # type: ignore[arg-type]
            return {"id": f"run{len(started)}"}
        if path.startswith("/api/blocks/runs/"):
            n = int(path.rsplit("run", 1)[1])
            return {"status": "ok", "filed": [f"rep{n}"], "steps": steps()}
        if path.startswith("/api/reports/rep"):
            n = path.rsplit("rep", 1)[1]
            return {"shown": {"version": 1, "meta": META, "body": f"report {n}"}}
        raise AssertionError(path)

    monkeypatch.setattr(ab, "api", fake_api)
    questions = tmp_path / "q.json"
    questions.write_text(json.dumps(["first?", "second?"]))
    opts = {
        "baseline": "research_report",
        "candidate": "research_team",
        "out": str(tmp_path / "o"),
        "minutes": "1",
    }
    assert ab.cmd_run(str(questions), opts) == 0
    # one after the other, the order alternating per question
    assert [s["name"] for s in started] == [
        "research_report",
        "research_team",
        "research_team",
        "research_report",
    ]
    results = json.loads((tmp_path / "o" / "results.json").read_text())
    assert set(results) == {"01", "02"} and set(results["01"]) == {
        "research_report",
        "research_team",
    }
    key = json.loads((tmp_path / "o" / "key.json").read_text())
    pair = tmp_path / "o" / "pairs" / "q01"
    texts = {key["01"][x]: (pair / f"{x}.md").read_text() for x in ("A", "B")}
    assert texts == {"research_report": "report 1", "research_team": "report 2"}
    assert not (tmp_path / "o" / "pairs" / "key.json").exists()  # the key is not among the pairs


def test_stages_say_where_the_time_went() -> None:
    st = ab.stages(steps())
    assert [s["stage"] for s in st] == [
        "stack[0] ask -> subs",
        "stack[2]",
        "stack[5] set -> draft",
        "stack[6] compare -> verdict",
        "stack[7]",
    ]
    by = {s["stage"].split()[0]: s for s in st}
    assert by["stack[0]"]["wall_s"] == 10 and by["stack[0]"]["model_s"] == 10
    # two agents side by side: 40 s of wall time, 60 s of model time, one tool wait
    assert by["stack[2]"]["wall_s"] == 40 and by["stack[2]"]["model_s"] == 60
    assert by["stack[2]"]["waits"] == 1
    assert by["stack[7]"]["wall_s"] == 5


def test_gpu_seconds_and_an_avoided_node_show_in_the_tables() -> None:
    r = ab.measure({"status": "ok", "filed": ["r1"], "steps": steps()}, META, "x" * 5000)
    assert r["gpu_s"] == 40  # node-amd 10 + node-nvidia 30
    assert ab.avoided(r, frozenset({"node-nvidia", "node-x"})) == ["node-nvidia"]
    results = {"01": {"research_team": r}}
    assert "used a node it must not: node-nvidia" in ab.table(
        results, "research_report", "research_team", frozenset({"node-nvidia"})
    )
    shown = ab.stage_table(results, frozenset({"node-nvidia"}))
    assert "wall 100 s, GPU 40 s" in shown
    assert "node node-nvidia: busy 30 s (30% of the wall time), model changes 0" in shown
    assert "used a node it must not: node-nvidia" in shown
    assert "used a node" not in ab.stage_table(results)


def test_model_changes_per_node_count_likely_reloads() -> None:
    picks = [
        {"event": "pick", "path": "stack[0]", "model": "big", "node": "node-amd"},
        {"event": "pick", "path": "stack[1]", "model": "big", "node": "node-amd"},
        {"event": "pick", "path": "stack[2]", "model": "small", "node": "node-amd"},
        {"event": "pick", "path": "stack[3]", "model": "big", "node": "node-amd"},
        {"event": "pick", "path": "stack[3]", "model": "small", "node": "node-nvidia"},
        {"event": "pick", "path": "stack[4]", "model": "x", "node": ""},
    ]
    assert ab.swaps(picks) == {"node-amd": 2}


def test_runs_measured_before_stages_get_them_from_their_saved_steps(tmp_path: Path) -> None:
    old = {
        "wall_s": 100,
        "busy_s": {"node-amd": 10, "node-nvidia": 30},
        "nodes": ["node-amd", "node-nvidia"],
    }
    (tmp_path / "results.json").write_text(
        json.dumps({"01": {"research_team": old, "judge": {"winner": "="}}})
    )
    (tmp_path / "q01-research_team.json").write_text(
        json.dumps({"view": {"steps": steps()}, "meta": {}})
    )
    results, _key = ab._load(tmp_path)
    r = results["01"]["research_team"]
    assert r["gpu_s"] == 40 and r["swaps"] == {}
    assert [s["stage"] for s in r["stages"]][:2] == ["stack[0] ask -> subs", "stack[2]"]
    assert results["01"]["judge"] == {"winner": "="}
