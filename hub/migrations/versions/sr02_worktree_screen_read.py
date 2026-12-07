"""the workshop's scratch copy of a repository carries the screen-read mark (D131, #477)

Revision ID: sr02_worktree_screen_read
Revises: sr01_template_screen_read
Create Date: 2026-12-07

Adds ``dev_repos.screen_read_worktree`` (JSONB, null = clean): a run that read the screen changed
the repository's shared scratch copy, so tests of agents and programs with a network are refused
on it until a reset or a new work branch leaves it clean. Additive; the downgrade drops it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "sr02_worktree_screen_read"
down_revision: str | None = "sr01_template_screen_read"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "dev_repos",
        sa.Column("screen_read_worktree", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("dev_repos", "screen_read_worktree")
