"""#608: nearest-neighbour indexes on memory_items.embedding per vector size (migration mv01). The
column stays untyped; rows of other sizes and rows without a vector stay where they are, and the
nearest notes are the same whether a query goes through the index or scans exactly."""

import math
import random
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from topcoat_hub import memory_store
from topcoat_hub.memory_store import INDEXED_SIZES, MemoryStore
from topcoat_hub.models import DEV_ADMIN_ID, MemoryItem


def _unit(rng: random.Random, n: int) -> list[float]:
    v = [rng.gauss(0, 1) for _ in range(n)]
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


def _seed(db_url: str, rows: list[tuple[str, list[float] | None, str | None, uuid.UUID]]) -> None:
    from sqlalchemy.orm import Session

    engine = create_engine(db_url)
    with Session(engine) as s:
        for label, vec, embedder, user in rows:
            s.add(
                MemoryItem(
                    user_id=user,
                    text=label,
                    kind="operational",
                    application=None,
                    status="active",
                    confidence=0.9,
                    evidence="doc",
                    source_type="chat",
                    source_ref={},
                    version=1,
                    embedding=vec,
                    embedder=embedder,
                )
            )
        s.commit()
    engine.dispose()


@pytest.fixture
def sessionmaker(clean_db: str) -> Iterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(clean_db)
    yield async_sessionmaker(engine, expire_on_commit=False)


def test_the_migration_made_one_partial_index_per_size(clean_db: str) -> None:
    engine = create_engine(clean_db)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'memory_items' "
                "AND indexname LIKE 'ix_memory_items_embedding_hnsw_%' ORDER BY indexname"
            )
        ).all()
        kind = conn.scalar(
            text(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'memory_items'::regclass AND attname = 'embedding'"
            )
        )
    engine.dispose()
    assert sorted(r.indexname for r in rows) == sorted(
        f"ix_memory_items_embedding_hnsw_{n}" for n in INDEXED_SIZES
    )
    for r in rows:
        n = r.indexname.rsplit("_", 1)[1]
        assert "hnsw" in r.indexdef and f"vector({n})" in r.indexdef
        assert f"vector_dims(embedding) = {n}" in r.indexdef
    assert kind == "vector"  # the column itself stays untyped (both embedders fit)


@pytest.mark.parametrize("indexed", [False, True])
async def test_nearest_notes_are_the_same_through_the_index_with_mixed_sizes_and_nulls(
    clean_db: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    indexed: bool,
) -> None:
    rng = random.Random(608)  # noqa: S311 (test vectors, no secret)
    other = uuid.uuid4()
    engine = create_engine(clean_db)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, name, role) VALUES (:id, 'user-608', 'user') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": str(other)},
        )
    engine.dispose()
    big = [(f"b{i}", _unit(rng, 1024), "gateway:bge-m3", DEV_ADMIN_ID) for i in range(60)]
    rows: list[tuple[str, list[float] | None, str | None, uuid.UUID]] = [
        *big,
        *[(f"h{i}", _unit(rng, 384), "hashing-v1-384", DEV_ADMIN_ID) for i in range(20)],
        *[(f"x{i}", _unit(rng, 8), "odd-8", DEV_ADMIN_ID) for i in range(5)],
        *[(f"n{i}", None, None, DEV_ADMIN_ID) for i in range(5)],
        # another person's notes, closer to the query than any of ours: never in our answer
        *[(f"o{i}", big[0][1], "gateway:bge-m3", other) for i in range(30)],
    ]
    _seed(clean_db, rows)
    query = big[0][1]
    assert query is not None
    expected = sorted(
        (sum(a * b for a, b in zip(query, v, strict=True)), label)
        for label, v, emb, user in big
        if v is not None and user == DEV_ADMIN_ID and emb == "gateway:bge-m3"
    )[::-1][:8]

    calls: list[int] = []

    async def forced(db: AsyncSession, size: int) -> bool:
        calls.append(size)
        return indexed and size in INDEXED_SIZES

    monkeypatch.setattr(memory_store, "use_vector_index", forced)
    async with sessionmaker() as db:
        if indexed:  # make the planner take the index, as it would on a large table
            await db.execute(text("SET LOCAL enable_seqscan = off"))
        store = MemoryStore(db, DEV_ADMIN_ID)
        found = await store.nearest(query, "gateway:bge-m3", 8)
        small = await store.nearest(_unit(rng, 384), "hashing-v1-384", 5)
        odd = await store.nearest(_unit(rng, 8), "odd-8", 5)
        pairs = await store.similar_pairs("gateway:bge-m3", -1.0, 20, neighbours=3)
        plan = "\n".join(
            r[0]
            for r in await db.execute(
                text(
                    "EXPLAIN SELECT id FROM memory_items WHERE vector_dims(embedding) = 1024 "
                    "ORDER BY embedding::vector(1024) <=> CAST(:q AS vector(1024)) LIMIT 8"
                ),
                {"q": memory_store.vector_literal(query)},
            )
        )
    assert [i.text for i, _ in found] == [label for _, label in expected]
    assert all(t.startswith("h") for t in (i.text for i, _ in small)) and len(small) == 5
    assert all(t.startswith("x") for t in (i.text for i, _ in odd)) and len(odd) == 5
    assert pairs and all(a != b for a, b, _ in pairs)
    assert 1024 in calls and 384 in calls and 8 in calls
    if indexed:
        assert "ix_memory_items_embedding_hnsw_1024" in plan


async def test_the_index_is_used_only_from_pgvector_0_8(
    sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before 0.8 HNSW cannot look past rows the WHERE drops, so a filtered query could return
    fewer notes than asked for: older versions keep the exact scan."""
    seen: list[Any] = []
    async with sessionmaker() as db:
        monkeypatch.setattr(memory_store, "_pgvector", {"v": (0, 7, 4)})
        assert await memory_store.use_vector_index(db, 1024) is False
        monkeypatch.setattr(memory_store, "_pgvector", {"v": (0, 8, 1)})
        assert await memory_store.use_vector_index(db, 777) is False  # no index of that size
        seen.append(await memory_store._pgvector_version(db))
    assert seen == [(0, 8, 1)]
