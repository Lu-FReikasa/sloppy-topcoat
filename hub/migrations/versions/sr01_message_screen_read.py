"""messages.screen_read: the screen-read mark travels with the answer (D131, #440)

Revision ID: sr01_message_screen_read
Revises: dl01_cancel_download
Create Date: 2026-12-04

An answer written by a run that read the person's screen (a ``desktop.*`` call answered) keeps
the mark, so a later turn of the same conversation (and its continuing sections, and a hand-over
from it) starts its run marked: no ``web.*`` / ``github.*`` call. The row already carries
``user_id`` (D20). Existing rows stay unmarked: before this, the rule ended with the run.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "sr01_message_screen_read"
down_revision: str | None = "dl01_cancel_download"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("screen_read", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("messages", "screen_read")
