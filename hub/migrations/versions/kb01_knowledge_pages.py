"""The infrastructure knowledge base lives in the hub (D145): pages, their versions, changes

Revision ID: kb01_knowledge_pages
Revises: ph01_policy_history
Create Date: 2026-12-17

Additive: three new tables. A change is like a commit (who, why, kind); a page version is the
whole Markdown text a change wrote; a page row is the current state with its header fields.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "kb01_knowledge_pages"
down_revision: str | None = "ph01_policy_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "kb_changes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("author", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "kb_pages",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("aliases", JSONB(), server_default="[]", nullable=False),
        sa.Column("depends_on", JSONB(), server_default="[]", nullable=False),
        sa.Column("verified_on", sa.String(10), nullable=True),
        sa.Column("verified_how", sa.String(12), server_default="doc", nullable=False),
        sa.Column("scope", sa.String(12), server_default="open", nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("user_id", "name", name="uq_kb_pages_name"),
    )
    op.create_table(
        "kb_page_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "page_id",
            UUID(as_uuid=True),
            sa.ForeignKey("kb_pages.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "change_id",
            sa.Integer(),
            sa.ForeignKey("kb_changes.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.UniqueConstraint("page_id", "number", name="uq_kb_page_versions_number"),
    )


def downgrade() -> None:
    op.drop_table("kb_page_versions")
    op.drop_table("kb_pages")
    op.drop_table("kb_changes")
