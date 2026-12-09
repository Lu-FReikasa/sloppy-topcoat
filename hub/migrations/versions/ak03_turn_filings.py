"""ak03: which Akte a turn of the conversation with Clipper belongs to (D138 step 5)

Revision ID: ak03_turn_filings
Revises: ak02_event_messages
Create Date: 2026-12-09

Schema: new table ``turn_filings``, one row per answer message of the assistant's conversation:
filed into an Akte, suggested for one, a new Akte proposed on a card, or none. Nothing existing
changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ak03_turn_filings"
down_revision: str | None = "ak02_event_messages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    uid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "turn_filings",
        sa.Column("id", uid, primary_key=True),
        sa.Column("user_id", uid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "conversation_id",
            uid,
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.BigInteger(),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("project_id", uid, sa.ForeignKey("projects.id", ondelete="SET NULL")),
        sa.Column("ablage_id", uid, sa.ForeignKey("projects.id", ondelete="SET NULL")),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column(
            "change_set_id", uid, sa.ForeignKey("project_change_sets.id", ondelete="SET NULL")
        ),
        sa.Column("by", sa.String(10), nullable=False, server_default="routing"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('filed', 'suggested', 'proposed', 'none')", name="ck_turn_filings_state"
        ),
        sa.UniqueConstraint("user_id", "message_id", name="uq_turn_filings_message"),
    )
    op.create_index("ix_turn_filings_conversation", "turn_filings", ["user_id", "conversation_id"])
    op.create_index("ix_turn_filings_project", "turn_filings", ["user_id", "project_id"])


def downgrade() -> None:
    op.drop_index("ix_turn_filings_project", table_name="turn_filings")
    op.drop_index("ix_turn_filings_conversation", table_name="turn_filings")
    op.drop_table("turn_filings")
