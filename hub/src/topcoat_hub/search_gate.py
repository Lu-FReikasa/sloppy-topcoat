"""The gate every ``web.search`` of the hub goes through.

Live 2026-12-06: the research parts fired dozens of searches within seconds; the operator's
SearXNG then had its best engine (Google CSE) blocked for "unusual traffic", and 67 of 74 searches
of one run came back from the weak engines only. The gate therefore

* sends the searches of all runs one at a time, at least ``min_interval`` apart;
* answers the same query (same node, same input) from a cache for ``cache_seconds``;
* asks a search again when it failed or came back degraded (a main engine was unresponsive, or no
  hit at all while an engine failed), instead of dropping it: then ALL searches cool down for the
  next of ``retry_waits`` (longer with each degraded answer in a row, back to the first after a
  good one), so a blocked engine is not hammered; after its last attempt a search gives the best
  answer it got, with a note;
* books every second a run waited for the gate under its agent task, so that the run's time budget
  does not pay for it (:func:`waited`, :func:`take_waited`). Parts of one run that wait at the same
  time count that time once for the run (:func:`waited` takes the union of their waits).

Only successful, non-degraded answers are cached.
"""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from topcoat_hub.job_log import job_context

Send = Callable[[], Awaitable[dict[str, Any]]]

# errors of the node that another attempt cannot change
_FINAL_CODES = frozenset({"invalid_input", "private_data", "not_granted", "not_allowed"})
_MAX_CACHE = 2000
_MAX_TASKS = 5000

# seconds each agent task waited for the gate, how much of it the agent loop already took, and
# the spans (start, end on the gate's clock) of those waits
_waited: dict[str, float] = {}
_taken: dict[str, float] = {}
_spans: dict[str, list[tuple[float, float]]] = {}


def _book(start: float, end: float) -> None:
    task = job_context().task_id
    if task is None or end <= start:
        return
    key = str(task)
    if key not in _waited and len(_waited) >= _MAX_TASKS:
        oldest = next(iter(_waited))
        _waited.pop(oldest, None)
        _taken.pop(oldest, None)
        _spans.pop(oldest, None)
    _waited[key] = _waited.get(key, 0.0) + (end - start)
    _spans.setdefault(key, []).append((start, end))


def waited(task_ids: Sequence[str]) -> float:
    """Seconds during which at least one of the given agent tasks waited for the gate: parts of a
    run that wait side by side (queued behind the same cool-down) count that time once, so a
    run's time budget is not credited more than the time that passed."""
    spans = sorted(s for t in task_ids for s in _spans.get(str(t), ()))
    total, cur_start, cur_end = 0.0, 0.0, None
    for start, end in spans:
        if cur_end is None or start > cur_end:
            if cur_end is not None:
                total += cur_end - cur_start
            cur_start, cur_end = start, end
        else:
            cur_end = max(cur_end, end)
    if cur_end is not None:
        total += cur_end - cur_start
    return total


def take_waited(task_id: Any) -> float:
    """Seconds this task waited for the gate since the last call (the agent loop moves its
    deadline by them, as for a pause)."""
    key = str(task_id)
    new = _waited.get(key, 0.0) - _taken.get(key, 0.0)
    if new > 0:
        _taken[key] = _waited.get(key, 0.0)
    return max(0.0, new)


def cache_key(node_id: Any, tool_input: dict[str, Any]) -> str:
    norm = dict(tool_input)
    if isinstance(norm.get("query"), str):
        words = norm["query"].lower().split()
        # the same words in another order are the same question; a phrase or an operator
        # (quotes, -word, site:) keeps the order as written
        if not any('"' in w or ":" in w or w.startswith("-") for w in words):
            words = sorted(words)
        norm["query"] = " ".join(words)
    return f"{node_id}|{json.dumps(norm, sort_keys=True, ensure_ascii=False)}"


def _output(result: dict[str, Any]) -> dict[str, Any]:
    out = (result.get("result") or {}).get("output")
    if isinstance(out, dict) and isinstance(out.get("data"), dict) and "results" not in out:
        out = out["data"]
    return out if isinstance(out, dict) else {}


class SearchGate:
    def __init__(
        self,
        min_interval: float = 3.0,
        cache_seconds: float = 6 * 3600.0,
        retry_waits: Sequence[float] = (30.0, 60.0, 120.0, 240.0),
        main_engines: Sequence[str] = ("google cse",),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.min_interval = max(0.0, min_interval)
        self.cache_seconds = max(0.0, cache_seconds)
        self.retry_waits = [max(0.0, float(w)) for w in retry_waits]
        self.main_engines = {e.strip().lower() for e in main_engines if e.strip()}
        self.clock, self.sleep = clock, sleep
        self._lock = asyncio.Lock()
        self._last = -1e18
        self._cool_until = -1e18  # no search goes out before this (a main engine blocked)
        self._strikes = 0  # blocked answers in a row: each makes the next cool-down longer
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @classmethod
    def from_settings(cls, settings: Any) -> SearchGate:
        waits = [float(w) for w in str(settings.search_retry_waits or "").split(",") if w.strip()]
        return cls(
            min_interval=settings.search_min_interval_seconds,
            cache_seconds=settings.search_cache_seconds,
            retry_waits=waits,
            main_engines=str(settings.search_main_engines or "").split(","),
        )

    # --- judging an answer ---------------------------------------------------------------------

    def degraded(self, result: dict[str, Any]) -> str:
        """Why this answer should be asked again ("" = it is fine or cannot get better)."""
        if not result.get("ok"):
            code = str((result.get("error") or {}).get("code") or "")
            return "" if code in _FINAL_CODES else "the search failed"
        out = _output(result)
        down = [
            str(u.get("engine", "")).lower()
            for u in out.get("unresponsive") or []
            if isinstance(u, dict)
        ]
        blocked = sorted(self.main_engines.intersection(down))
        if blocked:
            return f"{', '.join(blocked)} did not answer"
        if down and not out.get("count"):
            return "no hit while engines failed"
        return ""

    # --- the call ------------------------------------------------------------------------------

    async def run(self, key: str, send: Send) -> dict[str, Any]:
        cached = self._cache.get(key)
        now = self.clock()
        if cached and cached[0] > now:
            result = copy.deepcopy(cached[1])
            _output(result)["cached"] = True
            return result
        best: dict[str, Any] | None = None
        why = ""
        waited_total = 0.0
        for attempt in range(len(self.retry_waits) + 1):
            result, waited_now = await self._send_in_turn(send)
            waited_total += waited_now
            why = self.degraded(result)
            if not why:
                self._strikes = 0  # the engines answer again: the next block starts short
                if result.get("ok") and self.cache_seconds:
                    self._remember(key, result)
                if attempt:
                    _output(result)["retried"] = attempt
                return result
            if best is None or _better(result, best):
                best = result
            if (
                not result.get("ok")
                and str((result.get("error") or {}).get("code")) in _FINAL_CODES
            ):
                break
            self._cool_down()
        if best is None:  # pragma: no cover - the loop runs at least once
            raise RuntimeError("the search gate sent nothing")
        if best.get("ok"):
            _output(best)["gate_note"] = (
                f"asked {len(self.retry_waits) + 1} times, waited {int(waited_total)} s; "
                f"still: {why}. These hits come from the other engines only."
            )
        return best

    def _cool_down(self) -> None:
        """A degraded answer: ALL searches wait (not only this one), each block in a row longer,
        so that a blocked engine is not asked again and again while it blocks (live r12: with
        each search waiting on its own, Google CSE stayed blocked for over 7 minutes)."""
        if not self.retry_waits:
            return
        self._strikes += 1
        pause = self.retry_waits[min(self._strikes, len(self.retry_waits)) - 1]
        self._cool_until = max(self._cool_until, self.clock() + pause)

    async def _send_in_turn(self, send: Send) -> tuple[dict[str, Any], float]:
        # the wait counts from before the lock: a search that queues behind another one's
        # cool-down or spacing waits for the gate as much as the one that sleeps
        started = self.clock()
        async with self._lock:
            gap = max(self._last + self.min_interval, self._cool_until) - self.clock()
            if gap > 0:
                await self.sleep(gap)
            now = self.clock()
            waited = max(0.0, now - started)
            _book(started, now)
            try:
                return await send(), waited
            finally:
                self._last = self.clock()

    def _remember(self, key: str, result: dict[str, Any]) -> None:
        if len(self._cache) >= _MAX_CACHE:
            now = self.clock()
            for k in [k for k, (until, _) in self._cache.items() if until <= now]:
                self._cache.pop(k, None)
            while len(self._cache) >= _MAX_CACHE:
                self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (self.clock() + self.cache_seconds, copy.deepcopy(result))


def _better(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """An answer with hits beats a failure; more hits beat fewer."""
    if bool(a.get("ok")) != bool(b.get("ok")):
        return bool(a.get("ok"))
    return int(_output(a).get("count") or 0) > int(_output(b).get("count") or 0)
