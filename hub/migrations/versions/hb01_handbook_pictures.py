"""the pictures of the handbook pages of the GUI (D107)

Revision ID: hb01_handbook_pictures
Revises: sr03_text_screen_read
Create Date: 2026-12-23

A new table, one row per window, picture and language. It holds screenshots of the faked hub with
invented data, so no row belongs to a person. The downgrade drops the table; the pictures are made
again with ``npm run handbook-pictures``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "hb01_handbook_pictures"
down_revision: str | None = "sr03_text_screen_read"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "handbook_pictures",
        sa.Column("view", sa.String(60), primary_key=True),
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("language", sa.String(2), primary_key=True),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column(
            "taken_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("handbook_pictures")
