"""ak05: a confidential Akte reaches Clipper and its reports only as a pointer (D138)

Revision ID: ak05_akte_confidential
Revises: ak04_akte_reports
Create Date: 2026-12-09

Schema: ``projects.confidential`` (the person's per-Akte switch, false by default). Nothing
existing changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ak05_akte_confidential"
down_revision: str | None = "ak04_akte_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("confidential", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("projects", "confidential")
