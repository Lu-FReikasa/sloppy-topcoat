"""the scheduled lab digest: table lab_digests and the person's switch (D133 stage 2, #680)

Revision ID: ld02_lab_digests
Revises: ld01_logs_digest
Create Date: 2026-12-07

Adds ``lab_digests`` (one node's part of a digest run per person, user_id on every row) and
``users.lab_digest_off`` (the person switched their own digest off; default on). Additive; the
downgrade drops both.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ld02_lab_digests"
down_revision: str | None = "ld01_logs_digest"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("lab_digest_off", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.create_table(
        "lab_digests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "node_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("nodes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("node", sa.String(63), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sections", postgresql.JSONB(), nullable=False),
        sa.Column("findings", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("tool_call_ids", postgresql.JSONB(), nullable=False, server_default="[]"),
    )
    op.create_index("ix_lab_digests_user_id", "lab_digests", ["user_id"])
    op.create_index("ix_lab_digests_run_at", "lab_digests", ["run_at"])
    op.create_index("ix_lab_digests_user_node_run", "lab_digests", ["user_id", "node_id", "run_at"])


def downgrade() -> None:
    op.drop_table("lab_digests")
    op.drop_column("users", "lab_digest_off")
