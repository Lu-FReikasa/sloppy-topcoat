"""A request never waits for a second database connection while it holds one: with every connection
in the hand of a request that wants another, the whole hub stands still until the pool's timeout
(live 2026-12-22, fifteen page loads at once). A pool of one connection shows it at once."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.conftest import AUTH
from topcoat_hub import main
from topcoat_hub.config import Settings


def _one_connection(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_size=1, max_overflow=0, pool_timeout=1)


def _reads(app) -> list[str]:
    """Every GET route of the API without a stream; an id in the path is one that does not exist."""
    paths = {
        path
        for path, ops in app.openapi()["paths"].items()
        if "get" in ops and path.startswith("/api/") and not path.endswith("/stream")
    }
    return sorted(paths)


def test_no_read_needs_two_connections(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "make_engine", _one_connection)
    app = main.create_app(settings)
    stuck = []
    with TestClient(app, raise_server_exceptions=False) as client:
        for path in _reads(app):
            url = path
            while "{" in url:
                head, _, rest = url.partition("{")
                url = head + str(uuid.uuid4()) + rest.partition("}")[2]
            if client.get(url, headers=AUTH).status_code == 500:
                stuck.append(path)
    assert not stuck, "\n".join(stuck)
