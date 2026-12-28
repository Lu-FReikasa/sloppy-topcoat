"""Old node events and old audit rows leave; nothing else does."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from tests.fakenode import online_node
from topcoat_hub.models import DEV_ADMIN_ID, Node, NodeBenchmark, NodeEvent, ToolCall
from topcoat_hub.retention import Retention


def _rows(client: TestClient, node_id: uuid.UUID):
    state = client.app.state

    async def count() -> tuple[int, int]:
        async with state.sessionmaker() as db:
            from sqlalchemy import func, select

            events = await db.scalar(select(func.count()).select_from(NodeEvent))
            calls = await db.scalar(select(func.count()).select_from(ToolCall))
            return events or 0, calls or 0

    return client.portal.call(count)


def _seed(client: TestClient, node_id: uuid.UUID, days_ago: list[int]) -> None:
    state = client.app.state
    now = datetime.now(UTC)

    async def go() -> None:
        async with state.sessionmaker() as db:
            for days in days_ago:
                at = now - timedelta(days=days)
                db.add(NodeEvent(node_id=node_id, kind="test", data={}, ts=at, received_at=at))
                db.add(
                    ToolCall(
                        user_id=DEV_ADMIN_ID,
                        node_name="node-a",
                        capability="docker.ps",
                        via="gui",
                        ok=True,
                        created_at=at,
                    )
                )
            await db.commit()

    client.portal.call(go)


def test_old_rows_go_and_recent_ones_stay(client: TestClient, connect) -> None:
    online_node(client, connect, "node-a")
    state = client.app.state

    async def node_id() -> uuid.UUID:
        from sqlalchemy import select

        async with state.sessionmaker() as db:
            return (await db.scalars(select(Node.id).where(Node.name == "node-a"))).one()

    nid = client.portal.call(node_id)
    before = _rows(client, nid)
    # one row of each kind is 10 days old, one 100 days (node events go after 90), one 400 (both go)
    _seed(client, nid, [10, 100, 400])
    settings = client.app.state.settings
    settings.retention_node_events_days = 90
    settings.retention_tool_calls_days = 365
    gone = client.portal.call(Retention(state.sessionmaker, settings).prune)
    assert gone == {
        "node_events": 2,
        "tool_calls": 1,
        "node_benchmarks": 0,
        "lab_digests": 0,
        "block_steps": 0,
    }
    events, calls = _rows(client, nid)
    assert events == before[0] + 1 and calls == before[1] + 2


def test_zero_days_keeps_for_ever(client: TestClient, connect) -> None:
    online_node(client, connect, "node-a")
    state = client.app.state
    from sqlalchemy import select

    async def node_id() -> uuid.UUID:
        async with state.sessionmaker() as db:
            return (await db.scalars(select(Node.id).where(Node.name == "node-a"))).one()

    nid = client.portal.call(node_id)
    _seed(client, nid, [4000])
    settings = state.settings
    settings.retention_node_events_days = 0
    settings.retention_tool_calls_days = 0
    settings.retention_node_benchmarks_days = 0
    gone = client.portal.call(Retention(state.sessionmaker, settings).prune)
    assert gone == {
        "node_events": 0,
        "tool_calls": 0,
        "node_benchmarks": 0,
        "lab_digests": 0,
        "block_steps": 0,
    }


def test_a_big_backlog_goes_in_batches(client: TestClient, connect, monkeypatch) -> None:
    import topcoat_hub.retention as retention

    online_node(client, connect, "node-a")
    state = client.app.state
    from sqlalchemy import select

    async def node_id() -> uuid.UUID:
        async with state.sessionmaker() as db:
            return (await db.scalars(select(Node.id).where(Node.name == "node-a"))).one()

    nid = client.portal.call(node_id)
    monkeypatch.setattr(retention, "BATCH", 3)
    _seed(client, nid, [500] * 8)
    gone = client.portal.call(Retention(state.sessionmaker, state.settings).prune)
    assert gone["node_events"] == 8 and gone["tool_calls"] == 8


def test_old_benchmarks_go_but_the_newest_with_a_speed_per_node_and_model_stays(
    client: TestClient, connect
) -> None:
    """#607: the benchmark history gets a retention; the row the gateway reads for its estimates
    (the newest with a speed per node and model) stays however old it is."""
    from sqlalchemy import select

    from topcoat_hub.gateway import newest_benchmarks

    online_node(client, connect, "node-a")
    state = client.app.state
    now = datetime.now(UTC)

    async def seed() -> uuid.UUID:
        async with state.sessionmaker() as db:
            nid = (await db.scalars(select(Node.id).where(Node.name == "node-a"))).one()
            rows = [  # (model, days ago, tg): small has a recent run; big only old ones
                ("small", 5, 40.0), ("small", 400, 35.0), ("small", 500, 30.0),
                ("big", 400, 0.0), ("big", 450, 12.0), ("big", 600, 10.0),
            ]  # fmt: skip
            for model, days, tg in rows:
                db.add(
                    NodeBenchmark(
                        node_id=nid, benchmark_id=uuid.uuid4(), model=model, backend="cpu",
                        threads=4, n_gpu_layers=None, pp_tps=100.0, tg_tps=tg,
                        ts=now - timedelta(days=days),
                    )
                )  # fmt: skip
            await db.commit()
            return nid

    nid = client.portal.call(seed)
    state.settings.retention_node_benchmarks_days = 365
    gone = client.portal.call(Retention(state.sessionmaker, state.settings).prune)
    assert gone["node_benchmarks"] == 4  # small 400 + 500, big 400 (no speed) + 600

    async def left() -> tuple[list[tuple[str, float]], dict[str, float]]:
        async with state.sessionmaker() as db:
            rows = await db.execute(
                select(NodeBenchmark.model, NodeBenchmark.tg_tps)
                .where(NodeBenchmark.node_id == nid)
                .order_by(NodeBenchmark.model)
            )
            newest = await db.execute(newest_benchmarks())
            return [(m, t) for m, t in rows.all()], {m: t for n, m, t in newest.all() if n == nid}

    rows, newest = client.portal.call(left)
    assert rows == [("big", 12.0), ("small", 40.0)]
    assert newest == {"big": 12.0, "small": 40.0}
