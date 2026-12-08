"""fr01: one-off folder releases (D137)

Revision ID: fr01_folder_releases
Revises: sr02_worktree_screen_read
Create Date: 2026-12-07

``folder_releases``: a folder of one node the person released by a click, for one task, read-only,
until it expires (D137). ``tool_calls.folder_release_id``: the release a call read under.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "fr01_folder_releases"
down_revision: str | None = "sr02_worktree_screen_read"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "folder_releases",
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
            sa.ForeignKey("nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_name", sa.String(63), nullable=False),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("proposal_id", postgresql.UUID(as_uuid=True)),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True)),
        sa.Column("task_id", postgresql.UUID(as_uuid=True)),
        sa.Column("max_reads", sa.Integer(), nullable=False),
        sa.Column("max_bytes", sa.BigInteger(), nullable=False),
        sa.Column("uses", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("end_reason", sa.String(20)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_folder_releases_user_id", "folder_releases", ["user_id"])
    op.create_index("ix_folder_releases_node_live", "folder_releases", ["node_id", "ended_at"])
    op.add_column(
        "tool_calls", sa.Column("folder_release_id", postgresql.UUID(as_uuid=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("tool_calls", "folder_release_id")
    op.drop_index("ix_folder_releases_node_live", table_name="folder_releases")
    op.drop_index("ix_folder_releases_user_id", table_name="folder_releases")
    op.drop_table("folder_releases")
