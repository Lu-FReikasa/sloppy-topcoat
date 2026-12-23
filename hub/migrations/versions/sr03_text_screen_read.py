"""a sheet's version and a knowledge base page's version carry the screen-read mark (D131)

Revision ID: sr03_text_screen_read
Revises: rp10_reports_asked
Create Date: 2026-12-23

Adds ``sheet_versions.screen_read`` and ``kb_page_versions.screen_read``: a version written by a
marked run, or made from such a version, says so, and a run that reads it is marked. Additive, the
default is unmarked; the rows belong to their person already (D20). The downgrade drops both
columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "sr03_text_screen_read"
down_revision: str | None = "rp10_reports_asked"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("sheet_versions", "kb_page_versions")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("screen_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_column(table, "screen_read")
