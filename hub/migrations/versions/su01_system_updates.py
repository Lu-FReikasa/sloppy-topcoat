"""System updates: what each apt node would install next, and the research started about one.

Additive: two new tables.

Revision ID: su01_system_updates
Revises: nf01_akte_identifiers
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "su01_system_updates"
down_revision = "nf01_akte_identifiers"
branch_labels = None
depends_on = None


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def _node_id(**kw: object) -> sa.Column:
    return sa.Column(
        "node_id", _uuid(), sa.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False, **kw
    )


def upgrade() -> None:
    op.create_table(
        "node_system_updates",
        _node_id(primary_key=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True)),
        sa.Column("collected_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.Text()),
        sa.Column("data", postgresql.JSONB()),
    )
    op.create_table(
        "system_update_research",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id", _uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        _node_id(),
        sa.Column("package", sa.String(101), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("task_id", _uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_system_update_research_node", "system_update_research", ["node_id", "user_id"]
    )


def downgrade() -> None:
    op.drop_table("system_update_research")
    op.drop_table("node_system_updates")
