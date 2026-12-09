"""ck01: check runs of answers (D140 step 3)

Revision ID: ck01_check_runs
Revises: mv01_memory_vector_index
Create Date: 2026-12-09

Schema: a new table ``check_runs`` (one check of an assistant answer: its planned parts and, from
step 4, the verdict and whether it is being worded) and ``orders.check_id`` (the check an order is
a part of; NULL for every existing order, so nothing is moved).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ck01_check_runs"
down_revision: str | None = "mv01_memory_vector_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "check_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.BigInteger(),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("status", sa.String(12), nullable=False, server_default="planning"),
        sa.Column("planned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "parts",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("verdict", sa.Text()),
        sa.Column("verdict_state", sa.String(12)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_check_runs_user_id", "check_runs", ["user_id"])
    op.create_index("ix_check_runs_conversation_id", "check_runs", ["conversation_id"])
    op.add_column(
        "orders",
        sa.Column(
            "check_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("check_runs.id", ondelete="SET NULL"),
        ),
    )
    op.create_index("ix_orders_check_id", "orders", ["check_id"])


def downgrade() -> None:
    op.drop_index("ix_orders_check_id", table_name="orders")
    op.drop_column("orders", "check_id")
    op.drop_index("ix_check_runs_conversation_id", table_name="check_runs")
    op.drop_index("ix_check_runs_user_id", table_name="check_runs")
    op.drop_table("check_runs")
