"""films of the animations a fix changes (D158)

Revision ID: ne01_fix_films
Revises: nd01_node_owner
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "ne01_fix_films"
down_revision = "nd01_node_owner"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "issue_fix_films",
        sa.Column("fix_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("scenes", postgresql.JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["fix_id"], ["issue_fixes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_issue_fix_films_user_id", "issue_fix_films", ["user_id"])


def downgrade() -> None:
    op.drop_table("issue_fix_films")
