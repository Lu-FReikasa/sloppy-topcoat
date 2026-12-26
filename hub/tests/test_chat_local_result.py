"""The chat's own reads (node state, monitors) reach the tools (live 2026-11-11: every
"Wie ist der Stand von node-nvidia?" ended without an answer: AgentService has no ``invoke``)."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

from topcoat_hub import local_tools
from topcoat_hub.chat_engine.answer import _local_result
from topcoat_hub.topcoat_self import TOPCOAT_NODE_ID


class _Tools:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def invoke(self, caller, node_id, capability, tool_input, task_id=None):
        self.calls.append((caller.user_id, node_id, capability, tool_input))
        return {"ok": True, "output": {"nodes": [{"name": "node-nvidia", "state": "available"}]}}


def test_the_node_state_read_goes_through_the_service_tools() -> None:
    tools = _Tools()
    state = SimpleNamespace(agents=SimpleNamespace(tools=tools))
    user = SimpleNamespace(uuid=uuid.uuid4(), is_admin=True, via_key=False)
    offer = {"node_id": str(TOPCOAT_NODE_ID), "capability": local_tools.NODE_STATE_CAPABILITY}
    turn = SimpleNamespace(application="admin", scope=None, decide_available=[offer])
    text = asyncio.run(
        _local_result(state, user, turn, local_tools.NODE_STATE, {"node": "node-nvidia"})
    )
    assert tools.calls and tools.calls[0][1] == TOPCOAT_NODE_ID
    assert tools.calls[0][2] == local_tools.NODE_STATE_CAPABILITY
    assert isinstance(text, str) and text
    # a chat that was not offered it does not read it either
    turn.decide_available = []
    text = asyncio.run(_local_result(state, user, turn, local_tools.NODE_STATE, {}))
    assert "not in this chat's scope" in text and len(tools.calls) == 1


def test_the_monitors_that_are_down_are_named() -> None:
    """The answer of a call comes in an envelope: read as the monitors themselves it always said
    "no monitor has a problem" (found 2026-12-23)."""

    class Down(_Tools):
        async def invoke(self, *args, **kw):  # type: ignore[no-untyped-def]
            return {"ok": True, "output": {"monitors": [{"name": "web", "status": "down"}]}}

    state = SimpleNamespace(agents=SimpleNamespace(tools=Down()))
    user = SimpleNamespace(uuid=uuid.uuid4(), is_admin=True, via_key=False)
    kuma = {"node_id": str(uuid.uuid4()), "capability": local_tools.MONITOR_CAPABILITY}
    turn = SimpleNamespace(application=None, scope=None, decide_available=[kuma])
    text = asyncio.run(_local_result(state, user, turn, local_tools.MONITOR_STATE, {}))
    assert text == "web: down"
