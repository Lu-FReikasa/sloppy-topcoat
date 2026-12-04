"""sheets.view_transpose: the transposition a sheet opens with (program Sheets)

Revision ID: sh03_sheet_view_transpose
Revises: xc01_drop_project_changes
Create Date: 2026-12-04

A view choice like ``instrument`` and ``capo_view``: the person's sheet opens moved by this many
semitones in the editor, the stage, setlists and print. The stored chords do not change. The row
already carries ``user_id`` (D20), so the choice is per person.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "sh03_sheet_view_transpose"
down_revision: str | None = "xc01_drop_project_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sheets",
        sa.Column("view_transpose", sa.SmallInteger(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("sheets", "view_transpose")
