"""What the live tests of the applications judge (scripts/dev/live_judge.py) is plain code."""

import importlib.util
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
