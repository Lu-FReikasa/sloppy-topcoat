"""#396: the map of the live code (repo.outline) is asked only where the dev node offers it."""

import uuid
from typing import Any

import pytest

from topcoat_hub.issue_fixes import FixService

NODE = uuid.uuid4()


class FakeTools:
    def __init__(self, usable: list[str]) -> None:
        self.usable = usable
        self.invoked: list[str] = []

    async def proposable_tools(self, caller: Any) -> list[dict[str, Any]]:
        return [{"capability": "repo.edit", "node_id": str(NODE)}]

    async def usable_tools(self, caller: Any) -> list[dict[str, Any]]:
        return [{"capability": c, "node_id": str(NODE)} for c in self.usable]

    async def invoke(self, caller: Any, node: uuid.UUID, cap: str, data: Any) -> dict[str, Any]:
        self.invoked.append(cap)
        return {"ok": True, "output": {"files": [{"path": data["path"], "symbols": []}]}}


@pytest.mark.asyncio
async def test_a_dev_node_without_repo_outline_switched_on_is_not_asked() -> None:
    tools = FakeTools(["repo.read", "repo.search"])
    assert await FixService(None, tools, None).outline_live(uuid.uuid4(), "hub/x.py") == []
    assert tools.invoked == []  # no call, so no capability_disabled row


@pytest.mark.asyncio
async def test_a_dev_node_with_repo_outline_is_asked() -> None:
    tools = FakeTools(["repo.read", "repo.outline"])
    files = await FixService(None, tools, None).outline_live(uuid.uuid4(), "hub/x.py")
    assert files == [{"path": "hub/x.py", "symbols": []}] and tools.invoked == ["repo.outline"]
