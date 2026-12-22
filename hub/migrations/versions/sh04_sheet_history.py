"""sheet_versions and the trash: a sheet's history (program Sheets)

Revision ID: sh04_sheet_history
Revises: ak02_chat_scope_akten
Create Date: 2026-12-22

``sheet_versions`` keeps the whole text of every version of a sheet, with who wrote it, when, why
and from which chat, message and proposal. ``sheets.version`` is the number of the text the sheet
has now, ``sheets.deleted_at`` puts a sheet into the trash instead of deleting its row. Every sheet
that exists gets its present text as version 1 (author ``hub``: who wrote it was never recorded).

The downgrade drops the history; a sheet in the trash is an ordinary sheet again, none is lost.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "sh04_sheet_history"
down_revision: str | None = "ak02_chat_scope_akten"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)

FIRST_VERSIONS = """
INSERT INTO sheet_versions
    (sheet_id, user_id, number, title, artist, key, capo, version_note, chordpro, author, at)
SELECT id, user_id, 1, title, artist, key, capo, version_note, chordpro, 'hub', updated_at
FROM sheets
"""


def upgrade() -> None:
    op.add_column("sheets", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("sheets", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.create_table(
        "sheet_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "sheet_id", _UUID, sa.ForeignKey("sheets.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("artist", sa.String(200), nullable=False, server_default=""),
        sa.Column("key", sa.String(8)),
        sa.Column("capo", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("version_note", sa.String(300), nullable=False, server_default=""),
        sa.Column("chordpro", sa.Text(), nullable=False),
        sa.Column("author", sa.String(10), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("restored_from", sa.Integer()),
        sa.Column("conversation_id", _UUID, sa.ForeignKey("conversations.id", ondelete="SET NULL")),
        sa.Column("message_id", sa.BigInteger(), sa.ForeignKey("messages.id", ondelete="SET NULL")),
        sa.Column("proposal_id", _UUID, sa.ForeignKey("agent_proposals.id", ondelete="SET NULL")),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("sheet_id", "number", name="uq_sheet_versions_number"),
        sa.CheckConstraint(
            "author IN ('person', 'agent', 'research', 'restore', 'hub')",
            name="ck_sheet_versions_author",
        ),
    )
    op.create_index("ix_sheet_versions_user_id", "sheet_versions", ["user_id"])
    op.execute(FIRST_VERSIONS)


def downgrade() -> None:
    op.drop_index("ix_sheet_versions_user_id", table_name="sheet_versions")
    op.drop_table("sheet_versions")
    op.drop_column("sheets", "deleted_at")
    op.drop_column("sheets", "version")
