"""images of themes and personas as hub files (D114, issue #47)

Revision ID: ta01_ui_assets
Revises: wf02_dossier_message_kind
Create Date: 2026-11-29

Adds ``ui_assets``: one checked and re-encoded image per row, owned by exactly one theme or
persona (both foreign keys cascade, so an image goes with its owner). Additive; the downgrade drops
the table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ta01_ui_assets"
down_revision: str | None = "wf02_dossier_message_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ui_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "theme_key",
            sa.String(40),
            sa.ForeignKey("ui_themes.key", ondelete="CASCADE", onupdate="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "persona_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("personas.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("name", sa.String(80), nullable=False, server_default=""),
        sa.Column("content_type", sa.String(20), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("frames", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "(theme_key IS NULL) <> (persona_id IS NULL)", name="ui_assets_one_owner_check"
        ),
    )
    op.create_index("ix_ui_assets_theme", "ui_assets", ["theme_key"])
    op.create_index("ix_ui_assets_persona", "ui_assets", ["persona_id"])
    op.create_index("ix_ui_assets_user", "ui_assets", ["user_id"])


def downgrade() -> None:
    op.drop_table("ui_assets")
