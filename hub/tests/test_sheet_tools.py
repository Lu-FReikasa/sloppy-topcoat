import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from topcoat_hub.sheet_tools import SheetTools, tools
from topcoat_hub.sheets.store import SheetError
from topcoat_hub.tools import Caller, ToolError


def _caller(application: str = "chat") -> Caller:
    return Caller(
        user_id=uuid.uuid4(),
        admin=False,
        via="api",
        application=application,
    )


def test_tools_returns_two_definitions():
    result = tools()
    assert len(result) == 2
    caps = {t["capability"] for t in result}
    assert caps == {"sheets.list", "sheets.read"}


async def _offer(application: str, sheets: list[object]) -> list[dict[str, object]]:
    with patch("topcoat_hub.sheet_tools.SheetStore") as store:
        store.return_value.sheets = AsyncMock(return_value=sheets)
        return await SheetTools(MagicMock()).offer(_caller(application))


@pytest.mark.asyncio
async def test_offer_chat_returns_tools():
    assert len(await _offer("chat", [MagicMock()])) == 2


@pytest.mark.asyncio
async def test_offer_sheets_returns_tools():
    assert len(await _offer("sheets", [MagicMock()])) == 2


@pytest.mark.asyncio
async def test_offer_to_a_check_without_an_application_returns_tools():
    assert len(await _offer(None, [MagicMock()])) == 2


@pytest.mark.asyncio
async def test_offer_without_a_sheet_returns_empty():
    assert await _offer("chat", []) == []


@pytest.mark.asyncio
async def test_offer_dev_returns_empty():
    st = SheetTools(MagicMock())
    caller = _caller("dev")
    result = await st.offer(caller)
    assert result == []


@pytest.mark.asyncio
async def test_run_tool_list():
    st = SheetTools(MagicMock())
    caller = _caller("chat")

    fake_row = MagicMock()
    fake_row.id = uuid.uuid4()
    fake_row.title = "Wonderwall"
    fake_row.artist = "Oasis"
    fake_row.key = "F"
    fake_row.capo = 2

    mock_store = AsyncMock()
    mock_store.sheets = AsyncMock(return_value=[fake_row])

    with patch("topcoat_hub.sheet_tools.SheetStore", return_value=mock_store):
        envelope = await st.run_tool(caller, "sheets.list", {})

    assert envelope["ok"] is True
    assert "sheets" in envelope["output"]
    assert len(envelope["output"]["sheets"]) == 1
    sheet = envelope["output"]["sheets"][0]
    assert sheet["title"] == "Wonderwall"
    assert sheet["artist"] == "Oasis"
    assert "at" in envelope
    assert "bytes" in envelope


@pytest.mark.asyncio
async def test_run_tool_read():
    st = SheetTools(MagicMock())
    caller = _caller("chat")
    sheet_id = uuid.uuid4()

    fake_row = MagicMock()
    fake_row.title = "Wonderwall"
    fake_row.artist = "Oasis"
    fake_row.key = "F"
    fake_row.capo = 2
    fake_row.chordpro = "[Chorus] G  D  Em  C"

    mock_store = AsyncMock()
    mock_store.get = AsyncMock(return_value=fake_row)

    with patch("topcoat_hub.sheet_tools.SheetStore", return_value=mock_store):
        envelope = await st.run_tool(caller, "sheets.read", {"id": str(sheet_id)})

    assert envelope["ok"] is True
    output = envelope["output"]
    assert output["title"] == "Wonderwall"
    assert output["artist"] == "Oasis"
    assert output["key"] == "F"
    assert output["capo"] == 2
    assert output["content"] == "[Chorus] G  D  Em  C"
    assert "at" in envelope
    assert "bytes" in envelope


@pytest.mark.asyncio
async def test_run_tool_read_not_found():
    st = SheetTools(MagicMock())
    caller = _caller("chat")
    sheet_id = uuid.uuid4()

    mock_store = AsyncMock()
    mock_store.get = AsyncMock(side_effect=SheetError(404, "not_found", "Sheet not found"))

    with (
        patch("topcoat_hub.sheet_tools.SheetStore", return_value=mock_store),
        pytest.raises(ToolError) as exc_info,
    ):
        await st.run_tool(caller, "sheets.read", {"id": str(sheet_id)})

    assert exc_info.value.status == 404
    assert exc_info.value.code == "not_found"
