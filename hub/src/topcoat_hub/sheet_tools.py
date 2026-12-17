import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub.knowledge_store import utcnow
from topcoat_hub.sheets.store import SheetError, SheetStore
from topcoat_hub.tools import Caller, ToolError

SHEETS_NODE_ID = uuid.UUID("00000000-0000-4000-8000-00000000a1c2")
SHEETS_NODE = "sheets"
LIST_CAPABILITY = "sheets.list"
READ_CAPABILITY = "sheets.read"
# None: a check of a chat runs without an application, so that its server tools are not narrowed to
# the chat's ceiling (chat_engine/answer.py); it reads the person's own sheets like the chat does
APPLICATIONS = ("chat", "sheets", None)

LIST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "maxLength": 200,
            "description": "Optional filter string matched against sheet title and artist.",
        },
    },
    "additionalProperties": False,
}

READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {
            "type": "string",
            "format": "uuid",
            "description": "UUID of the sheet to read.",
        },
    },
    "required": ["id"],
    "additionalProperties": False,
}

LIST_DESCRIPTION = "List available sheets, optionally filtered by a query string."
READ_DESCRIPTION = "Read the full content of a single sheet by its UUID."

MAX_SHEETS = 20
MAX_CONTENT = 8000


def tools() -> list[dict[str, Any]]:
    """Return the tool descriptors for the sheets node."""
    return [
        {
            "node_id": str(SHEETS_NODE_ID),
            "node": SHEETS_NODE,
            "capability": LIST_CAPABILITY,
            "description": LIST_DESCRIPTION,
            "input_schema": LIST_SCHEMA,
        },
        {
            "node_id": str(SHEETS_NODE_ID),
            "node": SHEETS_NODE,
            "capability": READ_CAPABILITY,
            "description": READ_DESCRIPTION,
            "input_schema": READ_SCHEMA,
        },
    ]


class SheetTools:
    """Provides sheets.list and sheets.read tools for the agent."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def offer(self, caller: Caller) -> list[dict[str, Any]]:
        """Return tool descriptors if the caller's application is allowed and the person has a
        sheet: a chat with no sheets must not count as one that has something to look at."""
        if caller.application not in APPLICATIONS:
            return []
        async with self._sessionmaker() as db:
            own = await SheetStore(db, caller.user_id).sheets()
        return tools() if own else []

    async def run_tool(
        self, caller: Caller, capability: str, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute a sheets tool and return the result envelope."""
        if caller.application not in APPLICATIONS:
            raise ToolError(403, "forbidden", "application not allowed")

        if capability == LIST_CAPABILITY:
            self._validate_list_input(tool_input)
            output = await self._list(caller.user_id, tool_input.get("query"))
        elif capability == READ_CAPABILITY:
            self._validate_read_input(tool_input)
            output = await self._read(caller.user_id, tool_input)
        else:
            raise ToolError(404, "not_found", f"unknown capability: {capability}")

        return {
            "ok": True,
            "output": output,
            "at": utcnow().isoformat(),
            "bytes": len(str(output)),
        }

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_list_input(tool_input: dict[str, Any]) -> None:
        allowed = {"query"}
        unknown = set(tool_input) - allowed
        if unknown:
            raise ToolError(400, "bad_input", f"unknown keys: {sorted(unknown)}")
        query = tool_input.get("query")
        if query is not None and not isinstance(query, str):
            raise ToolError(400, "bad_input", "query must be a string")
        if isinstance(query, str) and len(query) > 200:
            raise ToolError(400, "bad_input", "query exceeds 200 characters")

    @staticmethod
    def _validate_read_input(tool_input: dict[str, Any]) -> None:
        allowed = {"id"}
        unknown = set(tool_input) - allowed
        if unknown:
            raise ToolError(400, "bad_input", f"unknown keys: {sorted(unknown)}")
        id_str = tool_input.get("id")
        if not isinstance(id_str, str):
            raise ToolError(400, "bad_input", "id is required and must be a string")
        try:
            uuid.UUID(id_str)
        except ValueError:
            raise ToolError(400, "bad_input", "id is not a valid UUID") from None

    async def _list(self, user_id: uuid.UUID, query: str | None) -> dict[str, Any]:
        async with self._sessionmaker() as db:
            store = SheetStore(db, user_id)
            rows = await store.sheets()

        sheets: list[dict[str, Any]] = []
        for row in rows:
            if query:
                q = query.casefold()
                title = (row.title or "").casefold()
                artist = (row.artist or "").casefold()
                if q not in title and q not in artist:
                    continue
            sheets.append(
                {
                    "id": str(row.id),
                    "title": row.title,
                    "artist": row.artist,
                    "key": row.key,
                    "capo": row.capo,
                }
            )
            if len(sheets) >= MAX_SHEETS:
                break

        return {"sheets": sheets}

    async def _read(self, user_id: uuid.UUID, tool_input: dict[str, Any]) -> dict[str, Any]:
        sheet_id = uuid.UUID(tool_input["id"])
        async with self._sessionmaker() as db:
            store = SheetStore(db, user_id)
            try:
                row = await store.get(sheet_id)
            except SheetError as exc:
                raise ToolError(404, "not_found", "sheet not found") from exc

        content = row.chordpro or ""
        if len(content) > MAX_CONTENT:
            content = content[:MAX_CONTENT]

        return {
            "title": row.title,
            "artist": row.artist,
            "key": row.key,
            "capo": row.capo,
            "content": content,
        }
