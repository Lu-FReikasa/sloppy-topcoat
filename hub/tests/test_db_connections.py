"""A request never waits for a second database connection while it holds one: with every connection
in the hand of a request that wants another, the whole hub stands still until the pool's timeout
(live 2026-12-22, fifteen page loads at once). A pool of one connection shows it at once."""

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.conftest import AUTH
from tests.fakenode import online_node
from topcoat_hub import main
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.config import Settings
from topcoat_hub.models import DEV_ADMIN_ID


def _one_connection(url: str) -> AsyncEngine:
    # long enough for the hub's own start-up work to give the connection back on a slow machine
    return create_async_engine(url, pool_size=1, max_overflow=0, pool_timeout=5)


@pytest.fixture
def client(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The hub with one database connection; a fake node (``connect``) meets it too."""
    monkeypatch.setattr(main, "make_engine", _one_connection)
    with TestClient(main.create_app(settings), raise_server_exceptions=False) as client:
        yield client


def _reads(app) -> list[str]:
    """Every GET route of the API without a stream; an id in the path is one that does not exist."""
    paths = {
        path
        for path, ops in app.openapi()["paths"].items()
        if "get" in ops and path.startswith("/api/") and not path.endswith("/stream")
    }
    return sorted(paths)


def test_no_read_needs_two_connections(client: TestClient) -> None:
    stuck = []
    for path in _reads(client.app):
        url = path
        while "{" in url:
            head, _, rest = url.partition("{")
            url = head + str(uuid.uuid4()) + rest.partition("}")[2]
        if client.get(url, headers=AUTH).status_code == 500:
            stuck.append(path)
    assert not stuck, "\n".join(stuck)


def test_a_task_that_exists_is_read_with_one_connection(client: TestClient) -> None:
    """The walk above asks for ids that do not exist: such an answer ends before the second look."""

    async def make() -> uuid.UUID:
        async with client.app.state.sessionmaker() as db:
            task = await AgentStore(db, DEV_ADMIN_ID).create_task("why?", None, "gui")
            await db.commit()
            return task.id

    task_id = client.portal.call(make)
    r = client.get(f"/api/agent/tasks/{task_id}", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["proposals"] == []


def test_changes_that_look_at_the_nodes_need_one_connection(client: TestClient, connect) -> None:
    online_node(client, connect, "node-a", loaded=["m1"])
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("PUT", "/api/scheduling/applications", {"rows": {"chat": {"models": ["m1"]}}}),
        ("PUT", "/api/scheduling/pools", {"pools": {"node-a": {"available": ["m1"]}}}),
        ("PUT", "/api/scheduling/house", {"house": {"node-a": "m1"}}),
        ("POST", "/api/memory/crosscheck", None),
        ("POST", "/api/memory/digest", None),
        # before care: it refuses (409) while any run of the memory is open, care only another care
        ("POST", "/api/memory/consolidate", None),
        ("POST", "/api/memory/care", None),
    ]
    got = {path: client.request(m, path, headers=AUTH, json=body) for m, path, body in calls}
    assert {p: r.status_code for p, r in got.items() if r.status_code >= 400} == {}


def test_an_open_stream_holds_no_connection(client: TestClient) -> None:
    """#1025: fifteen open pages held every connection of the pool for as long as they lived."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/stream",
        "raw_path": b"/api/stream",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), (b"authorization", AUTH["Authorization"].encode())],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "state": {},
    }

    async def look() -> int:
        opened, leave = asyncio.Event(), asyncio.Event()
        asked = False

        async def receive() -> dict[str, Any]:
            nonlocal asked
            if not asked:
                asked = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await leave.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                assert message["status"] == 200
            elif message.get("body"):
                opened.set()

        page = asyncio.create_task(client.app(scope, receive, send))
        try:
            await asyncio.wait_for(opened.wait(), 10)
            async with client.app.state.sessionmaker() as db:
                return (await db.execute(text("SELECT 1"))).scalar_one()
        finally:
            leave.set()
            await asyncio.wait_for(page, 10)

    assert client.portal.call(look) == 1


def test_a_message_is_stored_only_when_its_turn_can_be_prepared(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Giving the connection back is a commit: it comes before the message is written, so a turn
    that fails while it is prepared leaves no question without an answer behind."""
    made = client.post("/api/conversations", headers=AUTH, json={})
    assert made.status_code < 300, made.text
    url = f"/api/conversations/{made.json()['id']}"

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("no look at the nodes")

    monkeypatch.setattr(client.app.state.gateway.resolver, "resolve", broken)
    r = client.post(f"{url}/messages", headers=AUTH, json={"content": "hello"})
    assert r.status_code == 500
    assert client.get(url, headers=AUTH).json()["messages"] == []
