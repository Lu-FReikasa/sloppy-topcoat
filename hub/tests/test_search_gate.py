"""The web.search gate: one at a time, cached, asked again when the main engine is blocked."""

import asyncio
import uuid
from typing import Any

from topcoat_hub import search_gate
from topcoat_hub.job_log import set_job_context
from topcoat_hub.search_gate import SearchGate


def answer(count: int, down: list[str] | None = None, ok: bool = True) -> dict[str, Any]:
    if not ok:
        return {"ok": False, "error": {"code": "capability_failed", "message": "HTTP 502"}}
    out: dict[str, Any] = {"query": "q", "count": count, "results": [{}] * count}
    if down:
        out["unresponsive"] = [{"engine": e, "reason": "too many requests"} for e in down]
    return {"ok": True, "result": {"output": out}}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def gate(clock: Clock, **kw: Any) -> SearchGate:
    return SearchGate(clock=clock, sleep=clock.sleep, **kw)


def sender(answers: list[dict[str, Any]], calls: list[float], clock: Clock) -> Any:
    async def send() -> dict[str, Any]:
        calls.append(clock.now)
        return answers.pop(0)

    return send


def test_a_blocked_main_engine_is_asked_again_after_a_wait_not_dropped() -> None:
    clock, calls = Clock(), []
    g = gate(clock, retry_waits=(30, 60))
    send = sender([answer(5, ["google cse"]), answer(5)], calls, clock)
    result = asyncio.run(g.run("k", send))
    assert len(calls) == 2 and clock.slept == [30]
    assert (
        result["result"]["output"]["retried"] == 1
        and "unresponsive" not in result["result"]["output"]
    )


def test_after_the_last_wait_the_best_answer_comes_with_a_note() -> None:
    clock, calls = Clock(), []
    g = gate(clock, retry_waits=(10, 20))
    send = sender(
        [answer(0, ["google cse"], ok=False), answer(3, ["google cse"]), answer(1, ["google cse"])],
        calls,
        clock,
    )
    result = asyncio.run(g.run("k", send))
    out = result["result"]["output"]
    assert len(calls) == 3 and out["count"] == 3
    assert "asked 3 times, waited 30 s" in out["gate_note"] and "google cse" in out["gate_note"]


def test_a_failure_that_cannot_change_is_not_repeated() -> None:
    clock, calls = Clock(), []
    bad = {"ok": False, "error": {"code": "invalid_input", "message": "x"}}
    result = asyncio.run(gate(clock).run("k", sender([bad], calls, clock)))
    assert result is bad and len(calls) == 1 and clock.slept == []


def test_searches_go_out_one_at_a_time_with_a_gap_and_are_cached() -> None:
    clock, calls = Clock(), []
    g = gate(clock, min_interval=3, cache_seconds=100)
    send = sender([answer(2), answer(4)], calls, clock)

    async def main() -> list[dict[str, Any]]:
        a = await g.run("a", send)
        b = await g.run("b", send)
        again = await g.run("a", send)  # from the cache: no third call
        return [a, b, again]

    a, _b, again = asyncio.run(main())
    assert calls == [0.0, 3.0]
    assert again["result"]["output"]["cached"] is True and again["result"]["output"]["count"] == 2
    assert "cached" not in a["result"]["output"]  # the cache keeps its own copy


def test_degraded_answers_are_not_cached() -> None:
    clock, calls = Clock(), []
    g = gate(clock, retry_waits=(), cache_seconds=100)
    send = sender([answer(1, ["google cse"]), answer(5)], calls, clock)

    async def main() -> dict[str, Any]:
        await g.run("a", send)
        return await g.run("a", send)

    assert asyncio.run(main())["result"]["output"]["count"] == 5 and len(calls) == 2


def test_the_waits_are_booked_under_the_agent_task() -> None:
    clock, calls = Clock(), []
    task = uuid.uuid4()
    g = gate(clock, min_interval=0, retry_waits=(30,))

    async def main() -> None:
        set_job_context(task_id=task)
        await g.run("k", sender([answer(1, ["google cse"]), answer(2)], calls, clock))

    asyncio.run(main())
    assert search_gate.waited([str(task)]) == 30
    assert search_gate.take_waited(task) == 30 and search_gate.take_waited(task) == 0


def test_cache_key_ignores_case_and_spacing_of_the_query() -> None:
    a = search_gate.cache_key("n", {"query": "RED4ext   GPU crash", "limit": 5})
    b = search_gate.cache_key("n", {"limit": 5, "query": "red4ext gpu crash"})
    assert a == b and a != search_gate.cache_key("n", {"query": "red4ext gpu crash", "limit": 6})


def test_a_block_makes_every_search_wait_and_each_block_in_a_row_longer() -> None:
    clock, calls = Clock(), []
    g = gate(clock, min_interval=0, retry_waits=(10, 40))
    answers = [answer(2, ["google cse"]), answer(2, ["google cse"]), answer(5), answer(4)]
    send = sender(answers, calls, clock)

    async def main() -> None:
        await g.run("a", send)  # blocked, cool 10; blocked again, cool 40; then fine
        await g.run("b", send)  # the block is over: straight out

    asyncio.run(main())
    assert calls == [0.0, 10.0, 50.0, 50.0]

    clock2, calls2 = Clock(), []
    g2 = gate(clock2, min_interval=0, retry_waits=(10, 40))
    send2 = sender([answer(2, ["google cse"]), answer(3), answer(4)], calls2, clock2)

    async def two() -> None:
        await g2.run("a", send2)  # blocked at 0: everyone waits 10 s
        await g2.run("b", send2)

    asyncio.run(two())
    assert calls2 == [0.0, 10.0, 10.0]


def test_a_search_queued_behind_another_ones_cool_down_books_its_wait_too() -> None:
    # review of #564: B waited on the lock while A slept through its cool-down and booked 0 s
    class YieldingClock(Clock):
        async def sleep(self, seconds: float) -> None:
            await asyncio.sleep(0)  # the other search starts and queues on the lock meanwhile
            await super().sleep(seconds)

    clock, calls = YieldingClock(), []
    a, b = uuid.uuid4(), uuid.uuid4()
    g = gate(clock, min_interval=0, retry_waits=(30,))
    first = sender([answer(1, ["google cse"]), answer(2)], calls, clock)
    second = sender([answer(3)], calls, clock)

    async def run(task: uuid.UUID, key: str, send: Any) -> None:
        set_job_context(task_id=task)
        await g.run(key, send)

    async def main() -> None:
        await asyncio.gather(run(a, "a", first), run(b, "b", second))

    asyncio.run(main())
    assert len(calls) == 3
    assert search_gate.waited([str(a)]) == 30 and search_gate.waited([str(b)]) == 30
    # a run of both parts waited 30 s of wall time, not 60 (its time budget takes the union)
    assert search_gate.waited([str(a), str(b)]) == 30
    assert search_gate.take_waited(a) == 30 and search_gate.take_waited(b) == 30


def test_a_run_is_credited_its_parts_waits_one_after_another_in_full() -> None:
    clock, calls = Clock(), []
    a, b = uuid.uuid4(), uuid.uuid4()
    g = gate(clock, min_interval=0, retry_waits=(10,))

    async def run(task: uuid.UUID, key: str, answers: list[dict[str, Any]]) -> None:
        set_job_context(task_id=task)
        await g.run(key, sender(answers, calls, clock))

    asyncio.run(run(a, "a", [answer(1, ["google cse"]), answer(2)]))
    clock.now += 100  # the part works on
    asyncio.run(run(b, "b", [answer(1, ["google cse"]), answer(2)]))
    assert search_gate.waited([str(a), str(b)]) == 10 + 10
