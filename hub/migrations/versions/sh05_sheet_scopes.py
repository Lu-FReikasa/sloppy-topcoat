"""sheet_scopes: the person's standing scope for sheet changes (D150)

Revision ID: sh05_sheet_scopes
Revises: sh04_sheet_history
Create Date: 2026-12-22

One row per click; at most one per person that is not taken back. The downgrade drops the scopes:
every sheet change waits for its click again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "sh05_sheet_scopes"
down_revision: str | None = "sh04_sheet_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "sheet_scopes",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("proposal_id", _UUID, sa.ForeignKey("agent_proposals.id", ondelete="SET NULL")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("uses", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "uq_sheet_scopes_user",
        "sheet_scopes",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_sheet_scopes_user", table_name="sheet_scopes")
    op.drop_table("sheet_scopes")
