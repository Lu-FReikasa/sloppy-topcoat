"""ak01: Akte links and the default-Ablagen mark (D138 step 1)

Revision ID: ak01_akten_links
Revises: bc01_benchmark_cancel
Create Date: 2026-12-09

Schema: a new table ``project_links`` (an Akte builds on or refers to another, versioned by
``valid_to``) and ``users.ablagen_seeded_at`` (when the default Ablagen were set up for the person;
NULL = not yet, so existing people get them once on their next visit). No data is moved: projects
that sit deeper than Ablage/Akte stay where they are and are only flagged.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ak01_akten_links"
down_revision: str | None = "bc01_benchmark_cancel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("ablagen_seeded_at", sa.DateTime(timezone=True)))
    op.create_table(
        "project_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "from_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "to_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('builds_on', 'refers_to')", name="ck_project_links_kind"),
        sa.CheckConstraint("from_id <> to_id", name="ck_project_links_self"),
    )
    op.create_index("ix_project_links_user_id", "project_links", ["user_id"])
    op.create_index("ix_project_links_from_id", "project_links", ["from_id"])
    op.create_index("ix_project_links_to_id", "project_links", ["to_id"])
    op.create_index(
        "uq_project_links_open",
        "project_links",
        ["from_id", "to_id", "kind"],
        unique=True,
        postgresql_where=sa.text("valid_to IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("project_links")
    op.drop_column("users", "ablagen_seeded_at")
