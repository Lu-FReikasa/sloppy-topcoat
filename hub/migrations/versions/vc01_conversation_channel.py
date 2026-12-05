"""vc01: the channel a conversation is held in, text or voice (D127 "One conversation", #438)

Revision ID: vc01_conversation_channel
Revises: sr01_message_screen_read
Create Date: 2026-12-05

A voice conversation is its own kind (V5): the Voice page lists only these, the chat list marks
them with a microphone. Every existing conversation is a text one.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vc01_conversation_channel"
down_revision: str | None = "sr01_message_screen_read"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("channel", sa.String(8), nullable=False, server_default="text"),
    )


def downgrade() -> None:
    op.drop_column("conversations", "channel")
