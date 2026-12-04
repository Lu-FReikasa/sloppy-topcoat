"""drop the table of the old single changes (X4 PR 3)

Revision ID: xc01_drop_project_changes
Revises: xs01_change_set_of_one
Create Date: 2026-12-02

Since X4 a single change is a change set of one ``call`` (``xs01`` copied the rows that still
mattered into ``project_change_sets``); ``project_changes`` stayed unwritten for one release and
goes now with the deprecated ``/api/project/changes`` (#348). The downgrade makes the table again,
empty, as 0076 made it (the rows are not restored: the change sets hold what mattered).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "xc01_drop_project_changes"
down_revision: str | None = "xs01_change_set_of_one"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("project_changes")


def downgrade() -> None:
    op.create_table(
        "project_changes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("capability", sa.String(60), nullable=False),
        sa.Column("input", postgresql.JSONB(), nullable=False),
        sa.Column("preview", postgresql.JSONB(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_project_changes_user_id", "project_changes", ["user_id"])
    op.create_index("ix_project_changes_task_id", "project_changes", ["task_id"])
