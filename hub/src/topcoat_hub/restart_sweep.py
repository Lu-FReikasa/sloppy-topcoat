"""What a hub that died in the middle of something left "in progress" (at startup, before any new
work): nothing goes on with it, so it would stay that way for ever and refuse every new attempt.

Each kind of work ends its own rows (``sweep_interrupted`` beside the code that claims them). The
rule they share: an action that may have reached a machine or a tool ends as "the outcome is
unknown, please check" and never runs again by itself. ``tests/test_restart_sweep.py`` lists every
state column of the database with who ends its in-progress states, so a new one is not forgotten.
"""

import logging
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import issue_fixes, knowledge, project_changesets, proposals
from topcoat_hub.releases import ReleaseService

log = logging.getLogger(__name__)


async def sweep(
    sessionmaker: async_sessionmaker[AsyncSession], releases: ReleaseService
) -> dict[str, int]:
    """End what was cut off; returns how many of each kind."""
    sweeps: dict[str, Callable[[], Awaitable[int]]] = {
        "confirmation card(s)": lambda: proposals.sweep_interrupted(sessionmaker),
        "change set(s)": lambda: project_changesets.sweep_interrupted(sessionmaker),
        "issue fix(es)": lambda: issue_fixes.sweep_interrupted(sessionmaker),
        "knowledge source(s)": lambda: knowledge.sweep_interrupted(sessionmaker),
        "release build(s)": releases.sweep_interrupted,
    }
    ended: dict[str, int] = {}
    for what, run in sweeps.items():
        ended[what] = await run()
        if ended[what]:
            log.warning("restart: %d %s were cut off when the hub went down", ended[what], what)
    return ended
