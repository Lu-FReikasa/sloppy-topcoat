"""Slow mode: make the races of a slow machine likely on a fast one (``SLOW_MODE=1``).

Tests that pass on a fast machine and fail now and then on a slower one race: two things finish in
one order here and in the other order there. Slow mode delays the boundary where the hub waits for
something outside itself, the node session: every message a :class:`tests.fakenode.FakeNode` sends
(results, heartbeats, the chunks of a model's answer) arrives after a random delay, drawn fresh
for each message, and the fake node is slow to read what the hub sends. The code under test stays
untouched.

Rules (from the slow-mode hand-over that worked in a browser project):

- Order stays where reality keeps it: one connection delivers in order. One thread per fake node
  drains a FIFO of (due time, message), so message 2 never overtakes message 1.
- Each run draws other delays; ``SLOW_SEED`` replays one (a failing test prints its seed).
- Waits in tests (``eventually``) get ``SLOW_WAIT_FACTOR`` times as long; the test timeout stays.
- Tests in ``tests/test_slow_mode.py`` prove it is on; without them a green slow run might be a
  normal run.

Settings: ``SLOW_NODE_MS`` (default 250, the most a message waits), ``SLOW_WAIT_FACTOR`` (2),
``SLOW_SEED`` (random), ``SLOW_COUNT`` (3, how often each test runs; no retries). Run it with
``scripts/dev/remote-ci.sh slow``. Normal runs never import this module's install.
"""

from __future__ import annotations

import os
import queue
import random
import threading
import time
from collections.abc import Callable
from typing import Any

ON = os.environ.get("SLOW_MODE") == "1"
NODE_MAX = float(os.environ.get("SLOW_NODE_MS", "250")) / 1000
WAIT_FACTOR = float(os.environ.get("SLOW_WAIT_FACTOR", "2"))
COUNT = int(os.environ.get("SLOW_COUNT", "3"))
SEED = os.environ.get("SLOW_SEED") or str(random.SystemRandom().randrange(10**6))

# one generator per test, seeded by SEED and the test's id (seed_for), shared by its threads
rng = random.Random(SEED)  # noqa: S311 - delays for tests, not secrets
_STOP = object()


def seed_for(test_id: str) -> None:
    rng.seed(f"{SEED}:{test_id}")


class DelayedSender:
    """Delivers items to ``sink`` in the order they were put, each one a random time later.

    One consumer thread per connection: two timers due within a millisecond could fire the wrong
    way round, a single FIFO cannot. An item waits until its own due time, so a later item never
    leaves before an earlier one and never earlier than its own delay."""

    def __init__(self, sink: Callable[[Any], None], max_delay: float) -> None:
        self._sink = sink
        self._max = max_delay
        self._q: queue.Queue[tuple[float, Any]] = queue.Queue()
        self.errors: list[BaseException] = []
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def put(self, item: Any) -> None:
        self._q.put((time.monotonic() + rng.uniform(0, self._max), item))

    def _run(self) -> None:
        while True:  # ends at the _STOP item that close() puts last
            due, item = self._q.get()
            if item is _STOP:
                return
            time.sleep(max(0.0, due - time.monotonic()))
            try:
                self._sink(item)
            except Exception as exc:  # a closed socket: the item is lost as on a real link
                self.errors.append(exc)

    def close(self, timeout: float = 10.0) -> None:
        """Deliver what is queued, then stop the thread."""
        self._q.put((0.0, _STOP))
        self._thread.join(timeout)


def install() -> None:
    """Patch the fake node and the test waits. Called once from ``conftest.pytest_configure``,
    before any test module is imported, so every connection of every test is slow."""
    from tests import fakenode

    node = fakenode.FakeNode
    send, recv, close = node.send, node.recv, node.close

    def slow_send(self: Any, message: dict[str, Any]) -> None:
        sender = self.__dict__.get("_slow_sender")
        if sender is None:
            sender = self._slow_sender = DelayedSender(lambda m: send(self, m), NODE_MAX)
        sender.put(message)

    def slow_recv(self: Any) -> dict[str, Any]:
        time.sleep(rng.uniform(0, NODE_MAX / 2))  # a busy node reads late
        result: dict[str, Any] = recv(self)
        return result

    def slow_close(self: Any) -> None:
        sender = self.__dict__.get("_slow_sender")
        if sender is not None:
            sender.close()
        close(self)

    node.send = slow_send  # type: ignore[method-assign]
    node.recv = slow_recv  # type: ignore[method-assign]
    node.close = slow_close  # type: ignore[method-assign]
    node._slow_mode = True  # type: ignore[attr-defined]

    eventually = fakenode.eventually

    def slow_eventually(check: Callable[[], Any], timeout: float = 5.0) -> Any:
        return eventually(check, timeout * WAIT_FACTOR)

    fakenode.eventually = slow_eventually
