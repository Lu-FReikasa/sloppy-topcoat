"""Ruff's safe fixes and its format for the Python files of a fix draft (#983).

A draft was red in the workshop for whitespace and other faults ruff mends by itself. The hub lets
ruff mend them before the person sees the draft, so the edits shown, their hash and the code the
workshop tests are the same. No unsafe fix, and only the files of the draft.

Ruff reads the text from stdin and writes the result to stdout: it runs none of the code, opens no
file of the repository (``--isolated``, no cache) and has no network. Where ruff is not installed
(a hub image from before it was a dependency) the text stays as it is.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
from pathlib import Path

log = logging.getLogger(__name__)

TIMEOUT = 20.0  # seconds for one call; a file takes some milliseconds
# the settings of hub/pyproject.toml ([tool.ruff]), which is not in the hub's overlay; the test
# test_ruff_fix.test_the_settings_are_the_repositorys keeps them equal
LINE_LENGTH = 100
TARGET = "py312"
SELECT = ("E", "F", "W", "I", "B", "UP", "S", "ASYNC", "RUF", "SIM")
IGNORE = ("B008",)
FIRST_PARTY = ("topcoat_hub", "tests")


def _binary() -> str | None:
    beside = Path(sys.executable).with_name("ruff")  # the hub's own environment first
    return str(beside) if beside.is_file() else shutil.which("ruff")


async def _ruff(binary: str, args: list[str], path: str, text: str) -> str | None:
    """Ruff's output for ``text``, ``None`` when it failed or took too long."""
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            "--isolated",
            "--no-cache",
            "--quiet",
            "--stdin-filename",
            path,
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={},
        )
    except OSError as exc:  # there, but not to be started: a help, never a reason to lose the draft
        log.warning("ruff could not be started: %s", exc)
        return None
    try:
        out, err = await asyncio.wait_for(proc.communicate(text.encode()), TIMEOUT)
    except BaseException as exc:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        if isinstance(exc, TimeoutError):
            log.warning("ruff took longer than %d s for %s", TIMEOUT, path)
            return None
        raise
    if proc.returncode != 0:
        log.info("ruff left %s as it is: %s", path, err.decode(errors="replace")[:300])
        return None
    return out.decode()


async def fixed(path: str, text: str) -> str:
    """``text`` of the hub's Python file ``path`` with ruff's safe fixes, its imports sorted,
    formatted. The text itself when it is no Python file of the hub (the scripts outside ``hub/``
    have other rules, /ruff.toml), does not parse, or ruff is not there."""
    mine = path.startswith("hub/") and path.endswith(".py")
    binary = _binary() if mine and text.strip() else None
    if binary is None:
        return text
    common = [f"--line-length={LINE_LENGTH}", f"--target-version={TARGET}"]
    lint = [
        f"--select={','.join(SELECT)}",
        f"--ignore={','.join(IGNORE)}",
        f"--config=lint.isort.known-first-party={json.dumps(FIRST_PARTY)}",
    ]
    linted = await _ruff(binary, ["check", "--fix-only", *lint, *common], path, text)
    if linted is None:
        return text
    return await _ruff(binary, ["format", *common], path, linted) or text
