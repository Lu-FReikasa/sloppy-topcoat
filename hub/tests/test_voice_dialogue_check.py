"""The voice check script's case set and summary (scripts/dev/voice_dialogue_check.py, the voice
speed plan's M0) are plain code: the case set must route the way the hub routes today."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from topcoat_hub.voice_agent import agent_reason, is_confirmation, topic_rule

DEV = Path(__file__).resolve().parents[2] / "scripts" / "dev"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, DEV / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(DEV))
    spec.loader.exec_module(module)
    return module


check = load("voice_dialogue_check")


def routed(sentences: list[str]) -> list[tuple[str, str]]:
    """The route and reason of each utterance as LiveDialogue decides them when every turn is
    heard on its own (no hold time-out): a yes after a remark on a topic hands it to the agent."""
    out, offer = [], False
    for text in sentences:
        why = agent_reason(text)
        if why is None and offer and is_confirmation(text):
            why = "confirm:"
        offer = why is None and topic_rule(text) is not None
        out.append(("agent", why) if why is not None else ("haru", "small_talk"))
    return out


@pytest.mark.parametrize("language", sorted(check.CASE))
def test_each_turn_of_the_case_set_goes_the_way_it_expects(language: str) -> None:
    turns = check.CASE[language]
    for turn, (route, reason) in zip(turns, routed([t.sentence for t in turns]), strict=True):
        assert (route, reason.startswith(turn.reason)) == (turn.route, True), turn


def test_the_case_set_is_the_same_turns_in_each_language_and_covers_every_way() -> None:
    names = {
        lang: [(t.name, t.route, t.reason) for t in turns] for lang, turns in check.CASE.items()
    }
    assert names["de"] == names["en"]
    assert {t.reason for t in check.CASE["de"]} == {"small_talk", "wake", "rule:", "confirm:"}
    assert len(check.CASE["de"]) >= 10


def test_a_made_case_reads_back_with_its_expectations(tmp_path: Path) -> None:
    check.write_case(tmp_path, "en")
    language, paths, routes, reasons = check.read_case(tmp_path)
    assert language == "en"
    assert paths[2] == tmp_path / "03-wake.wav"
    assert routes[2:4] == ["agent", "agent"] and reasons[6] == "confirm:"
    assert "Topcoat" not in (tmp_path / "case.json").read_text()  # files and routes, no sentences


def audio(at: float, ms: float = 80.0) -> tuple[float, dict[str, Any]]:
    return at, {"type": "live_audio", "_ms": ms}


def test_frames_here_count_gaps_inside_an_answer_and_the_late_ones() -> None:
    got = [audio(0.0), audio(0.08), audio(0.25), (0.3, {"type": "diag"}), audio(5.0), audio(5.09)]
    here = check.client_frames(got)
    # 80 ms on time, 170 ms late (> 80 + 20), the 4.75 s pause starts the next answer, 90 ms ok
    assert here == {"frames": 5, "gaps_ms": [80, 170, 90], "late_frames": 1}


def test_percentiles_are_nearest_rank() -> None:
    values = list(range(1, 21))  # 1..20
    assert (check.pct(values, 50), check.pct(values, 95), check.pct([7], 95)) == (10, 19, 7)


def record(load_ms: int, whisper: list[int], *, timeout: bool = False) -> dict[str, Any]:
    utterances = [
        {"route": "haru", "reason": "timeout" if timeout and i == 0 else "small_talk",
         "whisper_ms": w, "speech_ms": 1500, "held_ms": 0}
        for i, w in enumerate(whisper)
    ]  # fmt: skip
    utterances.append(
        {"route": "agent", "reason": "wake", "whisper_ms": 900, "first_word_ms": 2000}
    )
    return {
        "ready_ms": load_ms + 200,
        "start": {"load_ms": load_ms},
        "utterances": utterances,
        "end": {},  # a hub without the frame clock
        "client": {"gaps_ms": [80, 85, 300], "late_frames": 1},
        "turns": [{"verdict": []}, {"verdict": ["expected agent"]}, {"verdict": ["two answers"]}],
        "fragments": 1,
    }


def test_the_summary_gives_each_number_against_its_target_and_counts_the_routes() -> None:
    lines = check.summary([record(21000, [3000, 4000], timeout=True), record(2000, [800, 700])])
    row = {line.split()[0]: line for line in lines[2:] if line and not line.endswith(":")}
    assert lines[0] == "2 dialogue(s)"
    assert row["ready_ms"].split()[1:5] == ["2", "2200", "21200", "21200"]
    assert row["ready_ms"].endswith("p50 < 3000: met")
    assert row["whisper_ms"].endswith("p95 < 1000: MISSED")
    assert row["first_word_ms"].endswith("p50 < 2500: met")
    assert row["gaps_ms"].endswith("p95 < 120: MISSED")
    assert row["gap_max_ms"].split()[1:3] == ["0", "-"]  # not measured by that hub
    assert "routes: haru 4, agent 2" in lines
    assert "reasons: small_talk 3, wake 2, timeout 1" in lines
    assert lines[-1] == "time-outs: 1, failed turns: 4 (two answers: 2), fragments: 2"


def test_summarize_reads_the_out_file_without_a_hub(tmp_path: Path, capsys: Any) -> None:
    out = tmp_path / "m0.jsonl"
    out.write_text(json.dumps(record(2000, [800])) + "\n\n")
    sys_argv = sys.argv
    sys.argv = ["voice_dialogue_check.py", "--summarize", str(out)]
    try:
        assert check.main() == 0
    finally:
        sys.argv = sys_argv
    printed = capsys.readouterr().out
    assert printed.startswith(f"== {out}\n1 dialogue(s)")


class FakeSocket:
    """The hub's side of the voice socket: ready at once, then, once the client ends the dialogue,
    the given messages (a WAV after each one that says it has bytes)."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        import queue

        self.inbox: queue.Queue[str | bytes] = queue.Queue()
        self.inbox.put(json.dumps({"type": "live_ready"}))
        self.messages = messages

    def send(self, data: str | bytes) -> None:
        if isinstance(data, str) and json.loads(data)["type"] == "live_end":
            for m in self.messages:
                self.inbox.put(json.dumps(m))
                if m.get("bytes"):
                    self.inbox.put(wav(80))

    def recv(self) -> str | bytes:
        return self.inbox.get(timeout=5)

    def close(self) -> None:
        pass


def wav(ms: int, rate: int = 24000) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * (rate * ms // 1000))
    return buf.getvalue()


def test_a_dialogue_is_judged_by_route_and_reason_and_recorded_without_its_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    diag = {"type": "diag", "dialogue": "abcd1234"}
    hub = FakeSocket(
        [
            {**diag, "event": "start", "node": "node-nvidia", "load_ms": 21000, "one_voice": True},
            {"type": "live_audio", "bytes": True, "text": "Mir geht es gut, danke."},
            {**diag, "event": "utterance", "n": 1, "route": "haru", "reason": "small_talk"},
            {**diag, "event": "utterance", "n": 2, "route": "agent", "reason": "rule:node"},
            {**diag, "event": "end", "gap_max_ms": 140, "frames": 1},
            {"type": "live_ended"},
        ]
    )
    monkeypatch.setattr(check, "socket", lambda: hub)
    monkeypatch.setattr(check, "call", lambda *a: {"messages": []})
    monkeypatch.setattr(check, "settle", lambda *a: None)  # the fake answers at the end
    turn = (b"\x00\x00" * 1600, 16000)  # 0.1 s
    code, rec = check.check("c1", [turn, turn], 16000, ["haru", "agent"], ["small_talk", "wake"],
                            "de", 0)  # fmt: skip
    assert code == 1
    assert rec["failures"] == ["turn 2: expected reason wake"]
    assert rec["start"]["load_ms"] == 21000 and rec["end"]["gap_max_ms"] == 140
    assert rec["client"]["frames"] == 1 and rec["ready_ms"] >= 0
    assert "Mir geht" not in json.dumps(rec)  # nothing spoken goes into --out


def test_a_cut_read_as_nothing_does_not_shift_the_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    diag = {"type": "diag", "dialogue": "abcd1234"}
    hub = FakeSocket(
        [
            {**diag, "event": "start", "node": "node-nvidia"},
            {**diag, "event": "utterance", "n": 1, "route": "haru", "reason": "small_talk"},
            {**diag, "event": "utterance", "n": 2, "route": "none", "reason": "artefact"},
            {**diag, "event": "utterance", "n": 3, "route": "agent", "reason": "wake"},
            {"type": "live_ended"},
        ]
    )
    monkeypatch.setattr(check, "socket", lambda: hub)
    monkeypatch.setattr(check, "call", lambda *a: {"messages": []})
    monkeypatch.setattr(check, "settle", lambda *a: None)  # the fake answers at the end
    turn = (b"\x00\x00" * 1600, 16000)
    code, rec = check.check("c1", [turn, turn], 16000, ["haru", "agent"], ["small_talk", "wake"],
                            "de", 0)  # fmt: skip
    assert (code, rec["failures"]) == (0, [])
    assert len(rec["utterances"]) == 3  # the summary still sees every cut


def test_the_agents_answer_plays_out_before_the_next_turn() -> None:
    def agent(at: float, ms: float) -> tuple[float, dict[str, Any]]:
        return at, {"type": "agent_audio", "_ms": ms}

    # before the turn ended: not this turn's; then two sentences, the second comes while the
    # first still plays, so it plays after it
    got = [agent(1.0, 5000), audio(10.5), agent(11.0, 2000), agent(12.0, 3000)]
    assert check.played_until(got, 10.0) == 16.0
    assert check.played_until([audio(11.0)], 10.0) is None


class Clock:
    """time.monotonic and a silence stream that moves it on, for settle()."""

    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now

    def stream(self, ws: Any, pcm: bytes, rate: int, seconds: float) -> None:
        self.now += seconds


def test_settle_waits_for_the_answer_only_where_one_is_meant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = Clock()
    monkeypatch.setattr(check, "time", SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(check, "stream", clock.stream)
    collector = check.Collector(None)
    check.settle(None, collector, 16000, 100.0, agent=False)
    assert clock.now == 100.0  # a turn for Haru: nothing to wait for
    collector.got.append((101.0, {"type": "agent_audio", "_ms": 4000}))
    check.settle(None, collector, 16000, 100.0, agent=True)
    assert clock.now == 106.0  # played 101-105, plus a second
    check.settle(None, collector, 16000, 200.0, agent=True)
    assert clock.now == 100.0 + 100.0 + check.AGENT_WAIT_S  # no answer came: up to the limit
