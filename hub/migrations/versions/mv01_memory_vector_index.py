"""mv01: nearest-neighbour indexes on memory_items.embedding, per vector size (#608)

Revision ID: mv01_memory_vector_index
Revises: ak05_akte_confidential
Create Date: 2026-12-09

SCHEMA CHANGE (indexes only). ``memory_items.embedding`` stays an untyped ``vector``: the
transitional hashing embedder writes 384 values and bge-m3 1024, and both live in the table while
the consolidation re-embeds, so a typed column would refuse one of them (and tie the hub to one
embedder, the maintainer's reason to keep it untyped). Instead each common size gets a partial HNSW
index over the column cast to that size, holding only the rows of that size: rows of another size
and rows without a vector (NULL) are not in it, nothing is rewritten, and no existing row can make
the build fail. A query uses an index only when it filters on ``vector_dims(embedding) = n``
and orders by ``embedding::vector(n) <=> …`` (``memory_store.nearest``); other sizes keep the
exact scan.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "mv01_memory_vector_index"
down_revision: str | None = "ak05_akte_confidential"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# the sizes of the embedders the hub ships (embedding.py): hashing-v1-384 and bge-m3
SIZES = (384, 1024)


def upgrade() -> None:
    for n in SIZES:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS ix_memory_items_embedding_hnsw_{n} ON memory_items "
            f"USING hnsw ((embedding::vector({n})) vector_cosine_ops) "
            f"WHERE vector_dims(embedding) = {n}"
        )


def downgrade() -> None:
    for n in SIZES:
        op.execute(f"DROP INDEX IF EXISTS ix_memory_items_embedding_hnsw_{n}")
