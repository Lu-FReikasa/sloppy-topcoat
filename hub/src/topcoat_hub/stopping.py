"""The hub's stop signal, for the parts that would otherwise hold a stop up.

uvicorn waits for open connections before it stops (``timeout_graceful_shutdown`` in serve.py),
and the GUI's live streams (``/api/stream``) never end on their own: without a signal they keep
the stop waiting for the whole grace time, and the GUI learns the hub is gone only when the
connection is cut. serve.py marks the stop as soon as uvicorn receives SIGTERM or SIGINT; each
stream then ends at once and the GUI shows the lost hub straight away (#79 follow-up)."""

import asyncio

_stopping = False
_events: dict[asyncio.AbstractEventLoop, asyncio.Event] = {}


def stopping() -> asyncio.Event:
    """The stop event of the running loop: set once the hub is stopping (also when the stop
    began before this was asked)."""
    loop = asyncio.get_running_loop()
    event = _events.get(loop)
    if event is None:
        for old in [other for other in _events if other.is_closed()]:
            del _events[old]
        event = _events[loop] = asyncio.Event()
        if _stopping:
            event.set()
    return event


def begin() -> None:
    """Mark the stop. Called from uvicorn's signal handler, so it only schedules the wake-ups."""
    global _stopping
    _stopping = True
    for loop, event in list(_events.items()):
        if not loop.is_closed():
            loop.call_soon_threadsafe(event.set)


def reset() -> None:
    """Forget a stop (tests)."""
    global _stopping
    _stopping = False
    _events.clear()
