"""A message has a number of its day (messages.day, messages.day_number)

Revision ID: md01_message_day_numbers
Revises: hb01_handbook_pictures
Create Date: 2026-12-23

"23.12. #14" is a way to point at a message that a person can read, say and write down. The number
counts the person's own messages of one day, over all their chats, and begins again at 1 the next
day. The messages that are there are numbered in their order. Reports of checks get none: they are
shown folded into the answer they belong to.
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from topcoat_hub import clock

revision: str = "md01_message_day_numbers"
down_revision: str | None = "hb01_handbook_pictures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("day", sa.Date(), nullable=True))
    op.add_column("messages", sa.Column("day_number", sa.Integer(), nullable=True))
    zone = str(clock.zone(os.environ.get("TOPCOAT_HUB_TIMEZONE")))
    op.get_bind().execute(
        sa.text(
            "WITH dated AS ("
            "  SELECT m.id, m.user_id,"
            "    (m.created_at AT TIME ZONE coalesce(nullif(u.timezone, ''), :zone))::date AS day"
            "  FROM messages m JOIN users u ON u.id = m.user_id"
            "  WHERE m.kind NOT IN ('report', 'progress')"
            "), counted AS ("
            "  SELECT id, day, row_number() OVER (PARTITION BY user_id, day ORDER BY id) AS n"
            "  FROM dated)"
            " UPDATE messages SET day = counted.day, day_number = counted.n"
            " FROM counted WHERE counted.id = messages.id"
        ),
        {"zone": zone},
    )
    op.create_index("ix_messages_user_day", "messages", ["user_id", "day", "day_number"])


def downgrade() -> None:
    op.drop_index("ix_messages_user_day", table_name="messages")
    op.drop_column("messages", "day_number")
    op.drop_column("messages", "day")
