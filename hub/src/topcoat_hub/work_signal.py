"""Tells the open pages that the machines' work changed (the event ``work`` of the GUI stream), so
"Running now" is up to date without asking all the time (D153).

The gateway begins and ends many short requests, so changes are gathered: at most one event per
``EVERY`` seconds, and the last change is always told. The event carries nothing; a page asks for
its own list."""

import asyncio
from collections.abc import Callable

EVERY = 0.5


class WorkSignal:
    def __init__(self, tell: Callable[[], None], every: float = EVERY) -> None:
        self._tell = tell
        self._every = every
        self._timer: asyncio.TimerHandle | None = None

    def __call__(self) -> None:
        if self._timer is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # a script or a test without a loop has no open pages
            return
        self._timer = loop.call_later(self._every, self._fire)

    def _fire(self) -> None:
        self._timer = None
        self._tell()
