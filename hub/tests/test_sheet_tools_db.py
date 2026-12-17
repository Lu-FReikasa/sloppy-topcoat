"""The sheet tools as the agent loop calls them, on a real stored sheet."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.sheet_tools import SheetTools
from topcoat_hub.tools import Caller

SONG = "{title: Test Song}\n{artist: Nobody}\n[C]la la [G]la\n"


def test_a_check_of_a_chat_lists_and_reads_a_stored_sheet(client: TestClient) -> None:
    assert client.post("/api/sheets", headers=AUTH, json={"text": SONG}).status_code == 201
    sheets = SheetTools(client.app.state.sessionmaker)
    caller = Caller(DEV_ADMIN_ID, True, "agent", None)

    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        offered = {t["capability"]: t for t in await sheets.offer(caller)}
        # the loop reads the node id from the offer as text (agent_loop._tool)
        assert uuid.UUID(offered["sheets.list"]["node_id"])
        listed = await sheets.run_tool(caller, "sheets.list", {"query": "test"})
        sheet = listed["output"]["sheets"][0]["id"]
        return listed, await sheets.run_tool(caller, "sheets.read", {"id": sheet})

    listed, read = client.portal.call(run)
    assert listed["output"]["sheets"][0]["title"] == "Test Song"
    assert read["ok"] and "la la" in read["output"]["content"]
