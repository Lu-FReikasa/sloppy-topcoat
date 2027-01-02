"""The research dossiers by topic (D164): one table, additive.

Revision ID: rt01_report_topics
Revises: su01_system_updates
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "rt01_report_topics"
down_revision = "su01_system_updates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "report_topics",
        sa.Column(
            "report_id", uuid, sa.ForeignKey("reports.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("topic", sa.String(130), nullable=False, server_default=""),
        sa.Column("keywords", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("by_person", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_report_topics_user_id", "report_topics", ["user_id"])


def downgrade() -> None:
    op.drop_table("report_topics")
