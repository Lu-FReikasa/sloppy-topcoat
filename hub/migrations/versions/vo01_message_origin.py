"""vo01: where a message of the person came from: typed, or heard by the live voice (D127)

Revision ID: vo01_message_origin
Revises: vc01_conversation_channel
Create Date: 2026-12-05

A transcript of speech is not what the person wrote: speech recognition hears the room too, so a
URL in it is no URL the person wrote (``chat_tools.person_text``). Empty: typed (every existing
message); ``voice``: written by the live voice.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vo01_message_origin"
down_revision: str | None = "vc01_conversation_channel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("origin", sa.String(8), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "origin")
