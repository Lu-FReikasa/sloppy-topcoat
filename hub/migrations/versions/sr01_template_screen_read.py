"""a template saved from a marked project carries the screen-read mark (D131, #472)

Revision ID: sr01_template_screen_read
Revises: ld02_lab_digests
Create Date: 2026-12-07

Adds ``project_templates.screen_read``: the project the template was saved from held text of a
run that read the screen, so a project created from the template starts marked. Additive (every
existing template is unmarked); the downgrade drops the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "sr01_template_screen_read"
down_revision: str | None = "ld02_lab_digests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "project_templates",
        sa.Column("screen_read", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("project_templates", "screen_read")
