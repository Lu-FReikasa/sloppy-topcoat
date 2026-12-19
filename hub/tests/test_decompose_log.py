"""The decompose function logs a warning when all attempts are exhausted."""

import logging
from typing import Any

import pytest

from topcoat_hub.decompose import TRIES, decompose


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: None for p in paths}


@pytest.mark.asyncio
async def test_decompose_logs_warning_when_all_attempts_exhausted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When decompose exhausts all tries and returns None decomposition,
    it logs exactly one warning with the first problem code."""

    async def ask(program: str, inputs: dict[str, Any]) -> tuple[str, str]:
        # Always return invalid JSON to trigger problems
        return "{}", ""

    with caplog.at_level(logging.WARNING, logger="topcoat_hub.decompose"):
        out = await decompose(ask, read, "t", "", "c")

    # Should have exactly one warning
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1, f"Expected 1 warning, got {len(warnings)}"

    # The warning should contain the first problem code
    assert "the answer has no sub-tasks" in caplog.text

    # Should NOT contain task name or person names
    assert "coder@" not in caplog.text
    assert "node-amd" not in caplog.text

    # Verify the outcome is as expected
    assert out.decomposition is None
    assert out.problems == ["the answer has no sub-tasks"]
    assert len(out.answers) == TRIES
