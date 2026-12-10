"""ds01: a device fact in memory carries the machine it is about (#945)

Revision ID: ds01_memory_subject
Revises: rc01_proposal_target
Create Date: 2026-12-10

SCHEMA CHANGE: ``memory_items`` gets ``subject`` (text, nullable) and ``subject_node_id`` (uuid,
nullable, references ``nodes.id``, set to NULL when the node is removed; the name stays in
``subject``). Existing rows keep NULL; the care run's one-off pass binds or retires the device facts
among them (#945 part 4). Nothing is rewritten.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ds01_memory_subject"
down_revision: str | None = "rc01_proposal_target"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_items", sa.Column("subject", sa.String(80)))
    op.add_column(
        "memory_items",
        sa.Column(
            "subject_node_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("nodes.id", ondelete="SET NULL", name="fk_memory_items_subject_node"),
        ),
    )


def downgrade() -> None:
    op.drop_constraint("fk_memory_items_subject_node", "memory_items", type_="foreignkey")
    op.drop_column("memory_items", "subject_node_id")
    op.drop_column("memory_items", "subject")
