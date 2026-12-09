"""ak04: an order belongs to its Akte, and an Akte reports its finished orders (D138 step 5)

Revision ID: ak04_akte_reports
Revises: ak03_turn_filings
Create Date: 2026-12-09

Schema: ``orders.project_id`` (the Akte the order belongs to, NULL for the old orders and the
orders of no Akte) and ``projects.report_orders`` (the person's per-Akte switch, true by default).
Nothing existing changes meaning: old orders keep reporting only when they were asked to.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ak04_akte_reports"
down_revision: str | None = "ak03_turn_filings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("report_orders", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "orders",
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_orders_project_id", "orders", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_orders_project_id", table_name="orders")
    op.drop_column("orders", "project_id")
    op.drop_column("projects", "report_orders")
