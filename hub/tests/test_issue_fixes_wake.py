"""A sleeping dev node is woken before a fix is applied (FixService._workshop)."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from topcoat_hub import issue_fixes as fx


class _Db:
    def __init__(self, nodes: list[SimpleNamespace]) -> None:
        self.nodes = nodes

    async def __aenter__(self) -> "_Db":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def scalars(self, statement: object) -> list[SimpleNamespace]:
        return self.nodes


def _service(*offers: object) -> fx.FixService:
    """``offers``: what _dev_node answers, call by call (an id, or a refusal)."""
    node = SimpleNamespace(id=uuid.uuid4(), config={"capabilities": ["repo.edit"]})
    tools = MagicMock()
    tools.sessions.is_connected.return_value = False
    service = fx.FixService(lambda: _Db([node]), tools, SimpleNamespace())
    service._dev_node = AsyncMock(side_effect=list(offers))  # type: ignore[method-assign]
    service.sleep = AsyncMock()
    service.waker = AsyncMock(return_value=1)
    return service


ASLEEP = fx.FixError(409, "no_workshop", "no connected dev node offers the workshop")


async def test_a_connected_workshop_is_not_woken() -> None:
    node = uuid.uuid4()
    service = _service(node)
    assert await service._workshop(MagicMock()) == node
    service.waker.assert_not_awaited()


async def test_a_sleeping_workshop_is_woken_and_waited_for() -> None:
    node = uuid.uuid4()
    service = _service(ASLEEP, ASLEEP, node)
    assert await service._workshop(MagicMock()) == node
    service.waker.assert_awaited_once()
    assert service.sleep.await_count == 2


async def test_without_a_way_to_wake_it_the_refusal_stands() -> None:
    service = _service(ASLEEP)
    service.waker = None
    with pytest.raises(fx.FixError) as refused:
        await service._workshop(MagicMock())
    assert refused.value.code == "no_workshop"
