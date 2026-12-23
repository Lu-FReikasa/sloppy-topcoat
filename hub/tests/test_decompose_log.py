"""The decompose function logs a warning when all attempts are exhausted."""

import json
import logging
import uuid
from typing import Any

import pytest

from topcoat_hub.decompose import TRIES, decompose


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: None for p in paths}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("{}", "the answer has no sub-tasks"),
        (
            json.dumps(
                {
                    "subtasks": [
                        {
                            "id": "s1",
                            "title": "Secret title",
                            "goal": "g",
                            "layer": "research",
                            "accept": ['ask Erika\'s "doctor" about it'],
                        }
                    ]
                }
            ),
            "a sub-task: … is not one of",
        ),
    ],
)
async def test_a_refused_decomposition_logs_the_reason_and_the_id_but_no_content(
    caplog: pytest.LogCaptureFixture, answer: str, reason: str
) -> None:
    async def ask(program: str, inputs: dict[str, Any]) -> tuple[str, str]:
        return answer, ""

    large_id = uuid.uuid4()
    with caplog.at_level(logging.WARNING, logger="topcoat_hub.decompose"):
        out = await decompose(ask, read, "Geheimes Vorhaben\n\nText", "", "c", large_id=large_id)

    assert out.decomposition is None
    assert len(out.answers) == TRIES
    [record] = [r for r in caplog.records if r.name == "topcoat_hub.decompose"]
    line = record.getMessage()
    assert str(large_id) in line
    assert reason in line
    for content in ("Geheim", "Secret", "Erika", "doctor"):
        assert content not in line
