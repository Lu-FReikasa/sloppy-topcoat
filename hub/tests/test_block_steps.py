"""What a block step asked and got back is kept for its person, without secrets, and leaves."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from topcoat_hub import block_steps
from topcoat_hub.models import DEV_ADMIN_ID, BlockStep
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
