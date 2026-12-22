"""An order to Sheets ends with a card the person can click, or it failed (D149)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from tests.test_project_queue import QueueFake
from tests.test_secretary import _conversation, _service
from topcoat_hub import secretary, sheet_proposals
from topcoat_hub.models import DEV_ADMIN_ID, AgentProposal, AgentTask

WHY = "a proposal was dropped: sheets.edit: edit 1: 'x' is not in the sheet"


@pytest.mark.parametrize(
    ("card", "state"), [("pending", "accepted"), ("expired", "accepted"), (None, "failed")]
)
async def test_a_run_that_finishes_without_a_card_did_not_do_the_order(
    client: TestClient, card: str | None, state: str
) -> None:
    """The change is part of the finish, and the hub may drop it there: the summary alone must not
    make the order done."""
    sm = client.app.state.sessionmaker
    service = _service(client, QueueFake(sm))
    conv = await _conversation(client)
    decision = secretary.Route("hand_on", "sheets", "Remove the extra text", (), False)
    handed = await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, decision)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    async with sm() as db:
        task = await db.get(AgentTask, request.task_id)
        task.status = "done"
        task.diagnosis = {"summary": "Removed the text.", "findings": [], "notes": [WHY]}
        if card:
            db.add(
                AgentProposal(
                    id=uuid.uuid4(),
                    task_id=task.id,
                    user_id=DEV_ADMIN_ID,
                    node_name=sheet_proposals.NODE,
                    kind=sheet_proposals.SHEET_EDIT,
                    capability=sheet_proposals.CAPABILITY,
                    input={},
                    evidence=[],
                    status=card,
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                    reason="r",
                    content_hash="0" * 64,
                    **sheet_proposals.texts("Lied", "en"),
                )
            )
        await db.commit()
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "done")
    after = await service.store.get_node(DEV_ADMIN_ID, request.id)
    assert after.msg_state == state
    if state == "failed":
        chain = await service.store.messages_of(
            DEV_ADMIN_ID, request.project_id, chain_id=request.chain_id
        )
        [failure] = [m for m in chain if m.message_type == "sheets.failure"]
        assert "No change to the sheet" in failure.payload["detail"]
        assert "is not in the sheet" in failure.payload["detail"]  # why there is no card
