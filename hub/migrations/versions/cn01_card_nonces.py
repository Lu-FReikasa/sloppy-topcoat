"""one-time nonces of approval cards (D130)

Revision ID: cn01_card_nonces
Revises: si01_sign_in_sessions
Create Date: 2026-11-30

Adds ``card_nonces`` (SHA-256 of the nonce, user, sign-in session, card kind and target, end, use).
Additive; the downgrade drops it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "cn01_card_nonces"
down_revision: str | None = "si01_sign_in_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "card_nonces",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "session_id",
            sa.String(64),
            sa.ForeignKey("sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("target", sa.String(100), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_card_nonces_user_id", "card_nonces", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_card_nonces_user_id", table_name="card_nonces")
    op.drop_table("card_nonces")
