"""Filing the end of a task fails: the request goes to "failed" instead of staying "running".

When deliver_failure raises inside on_task_event the exception is caught, the request's message
state is set to "failed" and the secretary is told, so the request does not hang in "running".
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_secretary import (
    _hand_on,
    _order,
    _service,
)
from topcoat_hub.models import DEV_ADMIN_ID


async def test_filing_failure_exception_sets_request_to_failed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When deliver_failure raises, on_task_event catches it and marks the request failed."""
    handed, fake, _conv = await _hand_on(client)
    service = _service(client, fake)

    # Replace deliver_failure so it raises, simulating a filing error
    async def exploding_deliver_failure(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("filing exploded")

    monkeypatch.setattr(service, "deliver_failure", exploding_deliver_failure)

    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.task_id is not None

    # Start the task so it is in "running" state
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")

    # Trigger the failed event — deliver_failure will raise, but on_task_event catches it
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "failed")

    # The request must be "failed", not stuck in "running"
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    assert request.msg_state == "failed"

    # The order's status should reflect the failure
    order = await _order(client, handed)
    assert order is not None
    assert order.status == "failed"
