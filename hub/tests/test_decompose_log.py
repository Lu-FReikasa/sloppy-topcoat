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


SUBTASK = {
    "id": "s1",
    "title": "t",
    "goal": "g",
    "layer": "api",
    "files": ["hub/src/topcoat_hub/a.py"],
    "accept": ["test:hub/tests/test_a.py"],
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"id": "Secret: Erika"}, "a sub-task: the id is a short name"),
        ({"id": "Secret\nWARNING Erika"}, "a sub-task: the id is a short name"),
        ({"files": ["Secret of Erika's.md"]}, "a sub-task: … is not under hub/src/topcoat_hub/"),
        ({"files": ["/Secret 'Erika'"]}, "a sub-task: … is not a path in the repository"),
        ({"symbols": ['Erika\'s "Secret"']}, "a sub-task: the symbol … is not in …"),
        ({"depends_on": ["Secret Erika"]}, "a sub-task: depends on …, which is not in"),
        ({"layer": "Secret Erika"}, "a sub-task: the layer is one of store, api"),
    ],
)
async def test_whatever_an_id_or_a_path_holds_stays_out_of_the_log(
    caplog: pytest.LogCaptureFixture, changed: dict[str, Any], reason: str
) -> None:
    async def ask(program: str, inputs: dict[str, Any]) -> tuple[str, str]:
        return json.dumps({"subtasks": [{**SUBTASK, **changed}]}), ""

    async def read_code(paths: list[str]) -> dict[str, str | None]:
        return dict.fromkeys(paths, "x = 1\n")

    with caplog.at_level(logging.WARNING, logger="topcoat_hub.decompose"):
        await decompose(ask, read_code, "t", "", "c", large_id=uuid.uuid4())

    [record] = [r for r in caplog.records if r.name == "topcoat_hub.decompose"]
    line = record.getMessage()
    assert reason in line
    for content in ("secret", "erika", "\n"):
        assert content not in line.lower()
