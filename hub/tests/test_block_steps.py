"""What a block step asked and got back is kept for its person, without secrets, and leaves."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from topcoat_hub import block_steps
from topcoat_hub.blocks import service
from topcoat_hub.gateway import GatewayError
from topcoat_hub.models import DEV_ADMIN_ID, BlockStep
from topcoat_hub.node_policy import NodePolicy
from topcoat_hub.retention import Retention

SECRET = "sk-" + "a1B2c3D4" * 4


async def test_a_call_is_kept_without_its_secrets_and_leaves_in_time(client: TestClient) -> None:
    state = client.app.state  # type: ignore[attr-defined]
    run = uuid.uuid4()
    await block_steps.record(
        state.sessionmaker,
        user_id=DEV_ADMIN_ID,
        run_id=run,
        task_id=None,
        program="fix_step",
        role="author",
        model="m@node",
        messages=[{"role": "user", "content": f"the key is {SECRET}"}],
        data={
            "choices": [
                {"message": {"content": "answer", "reasoning_content": "thought"},
                 "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        },
        error=None,
        duration_ms=12,
    )  # fmt: skip
    async with state.sessionmaker() as db:
        row = await db.scalar(select(BlockStep).where(BlockStep.run_id == run))
    assert row is not None and row.user_id == DEV_ADMIN_ID
    assert (row.answer, row.reasoning, row.completion_tokens) == ("answer", "thought", 2)
    assert SECRET not in row.messages[0]["content"]
    gone = await Retention(state.sessionmaker, state.settings).prune(
        datetime.now(UTC) + timedelta(days=31)
    )
    assert gone["block_steps"] == 1


def test_the_text_that_is_filtered_is_the_text_that_is_kept() -> None:
    """A character the database refuses must not hide a secret from the filter, nor cost the
    record."""
    for hidden in (SECRET[:12] + "\x00" + SECRET[12:], "pass\x00word=" + SECRET[-12:]):
        kept = block_steps._clean(f"before {hidden} after")
        assert SECRET[-12:] not in kept and "REDACTED" in kept
        assert kept.startswith("before ") and kept.endswith(" after")
    assert block_steps._clean("half \ud83d a sign") == "half ? a sign"
    assert block_steps._clean("a\x00b") == "ab"


def test_a_long_run_of_characters_is_kept_as_its_length() -> None:
    kept = block_steps._clean("see " + "ab1." * 500 + " end")
    assert kept == "see [2000 characters without a break] end"


@pytest.mark.parametrize("run", ["ab1." * 150, "-" * 600])
@pytest.mark.parametrize(
    "said",
    [
        "password: {}", "api_key={}", "--token {}", "https://me:{}@hub.example.lan/",
        "-----BEGIN PRIVATE KEY-----{}-----END PRIVATE KEY-----",
        "-----BEGIN PGP PRIVATE KEY BLOCK-----{}-----END PGP PRIVATE KEY BLOCK-----",
        "---- BEGIN SSH2 PRIVATE KEY ----{}---- END SSH2 PRIVATE KEY ----",
    ],
)  # fmt: skip
def test_what_is_shortened_does_not_change_what_the_filter_finds(run: str, said: str) -> None:
    value = "Zq7" + "aB3x" * 2
    for text in (run + said.format(value), said.format(value) + run):
        kept = block_steps._clean(text + "\nthe end")
        assert value not in kept and "REDACTED" in kept and kept.endswith("the end")


def test_values_with_a_refused_character_between_them_are_filtered_each() -> None:
    key = "sk-" + "a1B2c3D4" * 2
    kept = block_steps._clean(f"a\x00{key}\x00 b")
    assert key not in kept and "\x00" not in kept


class _Gateway:
    """A gateway whose one node answers, refuses, breaks or never comes back."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.policy = NodePolicy()
        self.resolver = SimpleNamespace(house_entries=lambda *_: [], default_model=self._default)

    async def _default(self) -> str:
        return "m"

    async def call_streamed(self, *_: Any, **__: Any) -> dict[str, Any]:
        if self.answer is None:
            await asyncio.sleep(60)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


OK = {"choices": [{"message": {"content": "yes"}, "finish_reason": "stop"}]}


@pytest.mark.parametrize(
    ("answer", "text", "error"),
    [
        (OK, "yes", None),
        (GatewayError(400, "bad_request", "no such form"), "", "bad_request: no such form"),
        (KeyError("choices"), "", "KeyError: 'choices'"),
        (None, "", "cancelled"),
    ],
)
async def test_a_step_leaves_its_record_however_it_ends(
    client: TestClient, answer: Any, text: str, error: str | None
) -> None:
    state = client.app.state  # type: ignore[attr-defined]
    person = SimpleNamespace(uuid=DEV_ADMIN_ID)
    ports = service.HubBlockPorts(_Gateway(answer), None, state.sessionmaker, None, person)  # type: ignore[arg-type]
    run = ports.name_run("fix_step")
    asked = [{"role": "user", "content": "is it so?"}]
    step = asyncio.ensure_future(ports.ask(asked, None, 100, 0.0, role="author"))
    if answer is None:
        await asyncio.sleep(0.2)
        step.cancel()
    await asyncio.gather(step, return_exceptions=True)
    async with state.sessionmaker() as db:
        rows = (await db.scalars(select(BlockStep).where(BlockStep.run_id == run))).all()
    assert [(r.user_id, r.program, r.role, r.answer, r.error) for r in rows] == [
        (DEV_ADMIN_ID, "fix_step", "author", text, error)
    ]
    assert rows[0].messages == asked


async def test_a_record_that_fails_leaves_no_text_in_the_log(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    state = client.app.state  # type: ignore[attr-defined]
    with caplog.at_level(logging.WARNING):
        await block_steps.record(
            state.sessionmaker,
            user_id=uuid.uuid4(),  # nobody: the database refuses the row
            run_id=uuid.uuid4(),
            task_id=None,
            program="fix_step",
            role="author",
            model="m",
            messages=[{"role": "user", "content": "a private question"}],
            data=None,
            error=None,
            duration_ms=1,
        )
    assert "not recorded (IntegrityError)" in caplog.text
    assert "a private question" not in caplog.text
