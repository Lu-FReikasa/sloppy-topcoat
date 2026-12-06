"""The research team program (#354 step 3): planner, parts side by side, pool, gap round, a writer
per part, the frame, three checks, revisions, one report. All with fake ports, no model, no node."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_blocks import FakePorts, verdict_json
from topcoat_hub.blocks import bindings, builtin, program
from topcoat_hub.blocks.engine import AgentOutcome, BlockEngine
from topcoat_hub.report_pool import Part, PartTask, part_texts, pool_parts, pooled_text

TEAM = builtin.RESEARCH_TEAM


def _goal(messages: list[dict[str, str]]) -> str:
    return messages[-1]["content"]


class TeamPorts(FakePorts):
    """Scripted team: the planner's list, which parts fail, the gap questions, and the verdicts of
    the three checks per round (a list of (facts, coverage, form) per round, the last repeats)."""

    def __init__(
        self,
        subs: list[str],
        gaps: list[str] | None = None,
        failing: tuple[str, ...] = (),
        verdicts: list[tuple[bool, bool, bool]] | None = None,
    ) -> None:
        super().__init__(self._reply)
        self.subs = subs
        self.gaps = gaps or []
        self.failing = failing
        self.verdicts = verdicts or [(True, True, True)]
        self.check_rounds: dict[str, int] = {}
        self.prompts: list[str] = []
        self.agent_extra: list[dict[str, Any]] = []
        self.pooled: list[tuple[list[str], list[list[str]]]] = []
        self.filed_with: list[dict[str, Any]] = []
        self.parts_running = 0
        self.parts_peak = 0

    def _reply(self, model: str, messages: list[dict[str, str]]) -> str:
        text = _goal(messages)
        if "Split the question" in text:
            return json.dumps(self.subs)
        if "follow-up questions" in text:
            return json.dumps(self.gaps)
        if "Write the chapter from the findings of ONE part" in text:
            part = text.rsplit("Part ", 1)[1].split(":", 1)[0]
            return f"## Chapter {part}\n\nFinding of part {part} [S{part}]."
        if "Write only what comes BEFORE them" in text:
            return "## Foreword\n\n> **At a glance**\n> - result [S1]"
        if "Write only what comes AFTER them" in text:
            return "## Where sources disagree\n\nThey agree.\n\n## Conclusions\n\nDo it [S1]."
        if text.startswith("Text:"):  # a revision
            return "## Foreword\n\nREVISED [S1]"
        for i, lane in enumerate(("facts", "coverage", "form")):
            if text.startswith(f"Question:\nCheck the {lane}"):
                n = self.check_rounds.get(lane, 0)
                self.check_rounds[lane] = n + 1
                ok = self.verdicts[min(n, len(self.verdicts) - 1)][i]
                return verdict_json(ok, *([] if ok else [f"{lane} fault"]))
        raise AssertionError(f"unexpected call: {text[:80]}")

    async def agent(self, prompt, application, depth, picked, hooks=None, progress=None, **kw):  # type: ignore[no-untyped-def]
        self.prompts.append(prompt)
        self.agent_extra.append({"depth": depth, "hooks": hooks, **kw})
        sub = prompt.split("YOUR part is this sub-question:\n", 1)[1].split("\n", 1)[0]
        self.parts_running += 1
        self.parts_peak = max(self.parts_peak, self.parts_running)
        try:
            await asyncio.sleep(0.01)  # the parts overlap in time
        finally:
            self.parts_running -= 1
        if sub in self.failing:
            return AgentOutcome(False, error="node gone", task_id=f"task-{sub}")
        return AgentOutcome(
            True, f"Sub-question: {sub}\n\nfound {sub} (E1)", model="m", task_id=f"task-{sub}"
        )

    async def pool_sources(self, texts: list[str], tasks: list[list[str]]) -> tuple[str, Any]:
        self.pooled.append((list(texts), [list(t) for t in tasks]))
        return f"POOLED {len(texts)} [S1]", SimpleNamespace(texts=list(texts))

    async def free_places(self) -> int:
        return 2

    async def pool_part_texts(self, pooled: Any) -> list[str]:
        return [f"Part {n}:\n{t}" for n, t in enumerate(pooled.texts, 1) if t]

    async def file_report(self, title: str, body: str, **kw: Any) -> str | None:  # type: ignore[override]
        self.filed_with.append(kw)
        return await super().file_report(title, body)


def run(ports: TeamPorts, question: str = "Which tool fits?") -> Any:
    return asyncio.run(BlockEngine(ports, seed=1).run(TEAM, {"question": question}))


def test_the_program_is_valid_and_fits_the_research_report_function() -> None:
    copy = {**TEAM, "name": "my_team"}
    bindings.check_fits("research_report", copy)  # an admin can try it through a binding (X3)
    assert "research_team" in builtin.PROGRAMS
    # not the default: the hub keeps running research_report until the measurement says so
    from topcoat_hub.project_programs import DEFAULT_PROGRAMS

    assert DEFAULT_PROGRAMS["research"] == "research_report"


def test_the_team_researches_side_by_side_pools_fills_a_gap_and_files_one_report() -> None:
    ports = TeamPorts(["a", "b", "c", "d"], gaps=["e"], failing=("b",))
    result = run(ports)
    assert result.status == "ok", result.error
    # every part files no report of its own and gets the whole question and its siblings
    assert all(x["report"] is False for x in ports.agent_extra)
    assert all(x["depth"] == "default" for x in ports.agent_extra)
    assert len(ports.prompts) == 5
    assert "Which tool fits?" in ports.prompts[0] and '["a","b","c","d"]' in ports.prompts[0]
    # side by side, as many at a time as the port names free places (the fake: 2)
    assert ports.parts_peak == 2
    assert [s["rounds_at_once"] for s in result.steps if s["event"] == "width"] == [2, 2]
    # pooled after round 1 and again after the gap round, which appended its part
    assert [len(texts) for texts, _ in ports.pooled] == [4, 5]
    texts, tasks = ports.pooled[1]
    assert texts[1] == "" and tasks[1] == ["task-b"]  # the failed part keeps its task
    assert texts[4].startswith("Sub-question: e") and tasks[4] == ["task-e"]
    # a writer per part that found something (4 of 5), in the order of the parts
    draft = result.vars["draft"]
    assert [line for line in draft.splitlines() if line.startswith("## Chapter")] == [
        "## Chapter 1",
        "## Chapter 3",
        "## Chapter 4",
        "## Chapter 5",
    ]
    assert draft.index("## Foreword") < draft.index("## Chapter 1") < draft.index("## Conclusions")
    # all three checks were satisfied at once: no revision, one report on the pool
    assert result.vars["verdict"]["ok"] is True
    (filed,) = ports.filed_with
    assert len(filed["sources"].texts) == 5  # the pool of both rounds
    assert ports.filed[0][0] == "Which tool fits?"


def test_a_check_lane_that_fails_sends_the_report_to_revision_until_all_three_pass() -> None:
    ports = TeamPorts(["a", "b"], verdicts=[(True, False, True), (True, True, True)])
    result = run(ports)
    assert result.status == "ok", result.error
    assert result.vars["draft"] == "## Foreword\n\nREVISED [S1]"
    revisions = [m for _, m in ports.asked if _goal(m).startswith("Text:")]
    assert len(revisions) == 1
    assert "coverage fault" in _goal(revisions[0])  # the merged verdict names the lane's fault
    assert "POOLED 2 [S1]" in _goal(revisions[0])  # the reviser sees the findings, never fetches
    assert ports.check_rounds == {"facts": 2, "coverage": 2, "form": 2}
    assert len(ports.filed) == 1


def test_no_gap_round_when_nothing_is_missing() -> None:
    ports = TeamPorts(["a", "b"], gaps=[])
    result = run(ports)
    assert result.status == "ok", result.error
    assert len(ports.pooled) == 1 and len(ports.prompts) == 2


def test_the_planner_and_the_gap_round_are_bounded() -> None:
    ports = TeamPorts([f"q{i}" for i in range(9)], gaps=["x", "y", "z"])
    result = run(ports)
    assert result.status == "ok", result.error
    assert len(ports.prompts) == 6 + 2  # at most 6 parts, at most 2 follow-ups
    assert any("the first 6 are kept" in n for n in result.notes)
    assert any("the first 2 are kept" in n for n in result.notes)


def test_a_planner_without_sub_questions_stops_before_any_research() -> None:
    ports = TeamPorts([])
    result = run(ports)
    assert result.status == "ok" and result.reason == "the planner named no sub-question"
    assert ports.prompts == [] and ports.filed == []


def test_when_every_part_fails_nothing_is_written_or_filed() -> None:
    ports = TeamPorts(["a", "b"], failing=("a", "b"))
    result = run(ports)
    assert result.reason == "no part of the research found anything"
    assert ports.filed == [] and not any("ONE part" in _goal(m) for _, m in ports.asked)


# --- the blocks the program needed -------------------------------------------------------------


def _prog(*stack: dict[str, Any]) -> dict[str, Any]:
    return {"name": "t", "inputs": {"question": "text"}, "stack": list(stack)}


def test_join_leaves_out_empty_items() -> None:
    ports = FakePorts(lambda m, msgs: '["one", "", "two"]')
    p = _prog(
        {"b": "ask", "prompt": "list", "as": "texts", "out": "xs"},
        {"b": "join", "in": "xs", "out": "all"},
    )
    result = asyncio.run(BlockEngine(ports, seed=1).run(p, {"question": "q"}))
    assert result.vars["all"] == "one\n\ntwo"


def test_a_port_without_part_texts_ends_the_run_with_a_reason() -> None:
    class Plain(TeamPorts):
        pool_part_texts = None  # type: ignore[assignment]

    result = run(Plain(["a"]))
    assert result.status == "failed" and "parts of a pool cannot be read" in result.error


@pytest.mark.parametrize(
    ("block", "error"),
    [
        ({"b": "ask", "prompt": "x", "max_items": 2, "out": "a"}, "only for as: texts"),
        ({"b": "ask", "prompt": "x", "as": "texts", "max_items": 0, "out": "a"}, "1 to 50"),
        ({"b": "join", "in": "question", "out": "a"}, "needs texts"),
    ],
)
def test_the_validator_refuses(block: dict[str, Any], error: str) -> None:
    with pytest.raises(program.ProgramError, match=error):
        program.validate(_prog(block))


def test_a_pick_may_avoid_the_author_of_a_list() -> None:
    program.validate(
        _prog(
            {"b": "ask", "prompt": "x", "as": "texts", "out": "subs"},
            {"b": "ask", "prompt": "y", "pick": {"other_than": ["subs"]}, "out": "a"},
        )
    )


# --- part texts of a pool (pure) ---------------------------------------------------------------


def _row(ref: str, url: str, excerpt: str) -> Any:
    source = {"capability": "web.fetch", "node": "tools-a", "url": url}
    return SimpleNamespace(ref=ref, tag="live", source=source, excerpt=excerpt)


def _three_parts() -> Any:
    a = PartTask("t1", [_row("E1", "https://docs.example.org/a", "A says 1.")])
    b = PartTask(
        "t2",
        [
            _row("E1", "https://docs.example.org/b", "B says 2."),
            _row("E2", "https://docs.example.org/a", "A again."),
        ],
    )
    return pool_parts(
        [Part("one (E1)", [a]), Part("", [PartTask("t3", [])]), Part("two (E1) S1", [b])]
    )


def test_each_part_text_holds_its_findings_and_only_the_sources_it_cites() -> None:
    texts = part_texts(_three_parts())
    assert len(texts) == 2  # the failed part is left out: no chapter from nothing
    first, third = texts
    assert first.startswith("Part 1:\none [S1]")
    assert "S1: https://docs.example.org/a" in first and "S2:" not in first
    # the third part cites S2 only; a bare "S1" in its prose is no mark
    assert third.startswith("Part 3:\ntwo [S2] S1")
    assert "S2: https://docs.example.org/b" in third and "S1: https" not in third


def test_a_part_that_cites_nothing_shows_the_sources_it_read() -> None:
    a = PartTask(
        "t1",
        [
            _row("E1", "https://docs.example.org/a", "A."),
            _row("E2", "https://docs.example.org/b", "B."),
        ],
    )
    (text,) = part_texts(pool_parts([Part("no marks here", [a])]))
    assert "S1: https://docs.example.org/a" in text and "S2: https://docs.example.org/b" in text


def test_a_bare_s_token_in_prose_lists_no_extra_source() -> None:
    a = PartTask("t1", [_row("E1", "https://docs.example.org/a", "A.")])
    b = PartTask(
        "t2",
        [
            _row("E1", "https://docs.example.org/b", "B."),
            _row("E2", "https://docs.example.org/c", "C."),
        ],
    )
    pooled = pool_parts([Part("one (E1)", [a]), Part("two (E1), see appendix S3", [b])])
    listed = [line.split(":", 1)[0] for line in pooled_text(pooled).splitlines()]
    assert "S2" in listed and "S3" not in listed  # S3 was read, but only named in prose


def test_picks_and_calls_of_parallel_lanes_name_their_own_lane() -> None:
    class Slow(FakePorts):
        async def candidates(self):  # type: ignore[no-untyped-def]
            await asyncio.sleep(0.01)  # the other lane starts its block meanwhile
            return await super().candidates()

    ports = Slow(lambda m, msgs: "x")
    lanes = [
        [{"b": "ask", "prompt": f"lane {i}", "pick": {"rank": "best"}, "out": f"a{i}"}]
        for i in range(3)
    ]
    p = _prog({"b": "parallel", "max_parallel": 3, "lanes": lanes})
    result = asyncio.run(BlockEngine(ports, seed=1).run(p, {"question": "q"}))
    assert result.status == "ok", result.error
    named = [s for s in result.steps if s["event"] in ("pick", "call")]
    assert len(named) == 6
    for s in named:  # a call and its pick name the lane whose block made them
        lane = int(s["path"].split("lanes[", 1)[1][0])
        assert s["path"] == f"stack[0].lanes[{lane}][0]"
    assert sorted(s["path"] for s in named if s["event"] == "call") == [
        f"stack[0].lanes[{i}][0]" for i in range(3)
    ]


def test_picks_and_calls_of_side_by_side_rounds_name_their_own_round() -> None:
    class Slow(FakePorts):
        async def candidates(self):  # type: ignore[no-untyped-def]
            await asyncio.sleep(0.01)  # the other rounds start their block meanwhile
            return await super().candidates()

    p = _prog(
        {"b": "ask", "prompt": "split", "as": "texts", "out": "subs"},
        {
            "b": "for_each",
            "in": "subs",
            "as": "sub",
            "max_parallel": 3,
            "stack": [{"b": "ask", "prompt": "{{sub}}", "pick": {"rank": "best"}, "out": "x"}],
        },
        {"b": "ask", "prompt": "after", "pick": {"rank": "best"}, "out": "y"},
    )
    ports = Slow(lambda m, msgs: '["a", "b", "c"]')
    result = asyncio.run(BlockEngine(ports, seed=1).run(p, {"question": "q"}))
    assert result.status == "ok", result.error
    calls = [s for s in result.steps if s["event"] == "call"]
    rounds = [s["path"] for s in calls if ".stack[" in s["path"]]
    assert sorted(rounds) == [f"stack[1].stack[{i}][0]" for i in range(3)]
    picks = [s["path"] for s in result.steps if s["event"] == "pick"]
    assert sorted(picks) == sorted([*rounds, "stack[2]"])
    assert calls[-1]["path"] == "stack[2]"  # the block after the rounds names itself again


def test_a_range_mark_cites_every_source_in_it() -> None:
    rows = [_row(f"E{i}", f"https://docs.example.org/{i}", f"page {i}.") for i in range(1, 6)]
    pooled = pool_parts([Part("all (E1)", [PartTask("t1", rows)])])
    pooled.texts[0] = "all [S2-S4] and [S5]"  # a writer's range, as the revisions keep it
    listed = [line.split(":", 1)[0] for line in pooled_text(pooled).splitlines()]
    assert [x for x in listed if x[1:].isdigit()] == ["S2", "S3", "S4", "S5"]


def test_range_marks_are_written_out_for_the_report() -> None:
    from topcoat_hub.report_pool import expand_ranges

    assert expand_ranges("a [S2-S4], b [S7; S1\u2013S2] c [S9-S3] S4-S5") == (
        "a [S2, S3, S4], b [S7, S1, S2] c [S9] S4-S5"
    )
