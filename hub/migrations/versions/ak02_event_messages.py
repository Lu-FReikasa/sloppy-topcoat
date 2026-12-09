"""ak02: project events name their conversation and message (D138 step 2)

Revision ID: ak02_event_messages
Revises: ak01_akten_links
Create Date: 2026-12-09

Schema: ``project_events`` gets ``conversation_id`` and ``message_id`` (nullable, plain ids like
the other ids of a line) and ``hash_version``. Existing lines get version 1 and verify exactly as
before; new lines are written with version 2, whose hash covers the two ids. No line is rewritten.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ak02_event_messages"
down_revision: str | None = "ak01_akten_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("project_events", sa.Column("conversation_id", postgresql.UUID(as_uuid=True)))
    op.add_column("project_events", sa.Column("message_id", sa.BigInteger()))
    op.add_column(
        "project_events",
        sa.Column("hash_version", sa.SmallInteger(), nullable=False, server_default="1"),
    )
    op.create_index(
        "ix_project_events_conversation", "project_events", ["user_id", "conversation_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_project_events_conversation", table_name="project_events")
    op.drop_column("project_events", "hash_version")
    op.drop_column("project_events", "message_id")
    op.drop_column("project_events", "conversation_id")
