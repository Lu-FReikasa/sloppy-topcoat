"""Tests for sheets tool-group wiring: group_of, apply_scope, and ToolsAdapter.invoke routing."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from topcoat_hub.agent_service import ToolsAdapter
from topcoat_hub.sheet_tools import SHEETS_NODE_ID
from topcoat_hub.tool_groups import apply_scope, group_of


def test_group_of_sheets_read_returns_sheets():
    assert group_of("sheets.read") == "sheets"


def test_apply_scope_keeps_sheets_when_group_listed():
    tools = [
        {"node": "sheets-node", "capability": "sheets.read"},
        {"node": "other", "capability": "notes.read"},
    ]
    scope = {"nodes": None, "groups": ["notes", "wiki", "sheets"], "internet": False}
    result = apply_scope(tools, scope)
    caps = [t["capability"] for t in result]
    assert "sheets.read" in caps


def test_apply_scope_drops_sheets_when_group_not_listed():
    tools = [
        {"node": "sheets-node", "capability": "sheets.read"},
        {"node": "other", "capability": "notes.read"},
    ]
    scope = {"nodes": None, "groups": ["notes", "wiki"], "internet": False}
    result = apply_scope(tools, scope)
    caps = [t["capability"] for t in result]
    assert "sheets.read" not in caps


@pytest.mark.asyncio
async def test_tools_adapter_invoke_routes_to_sheets_run_tool():
    fake_sheets = MagicMock()
    fake_sheets.run_tool = AsyncMock(return_value="sheet result")
    fake_tools = MagicMock()
    fake_tools.invoke = AsyncMock(side_effect=AssertionError("should not be called"))

    adapter = ToolsAdapter(tools=fake_tools, sheets=fake_sheets)
    caller = MagicMock(allowed_capabilities=None)
    result = await adapter.invoke(caller, SHEETS_NODE_ID, "sheets.read", {})

    fake_sheets.run_tool.assert_awaited_once_with(caller, "sheets.read", {})
    fake_tools.invoke.assert_not_awaited()
    assert result == "sheet result"
