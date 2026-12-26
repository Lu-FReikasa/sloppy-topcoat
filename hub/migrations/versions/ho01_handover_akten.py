"""a hand-over keeps where the turns were filed that it was written from (D138)

Revision ID: ho01_handover_akten
Revises: tc01_transfer_cancel
Create Date: 2026-12-24

``handovers.akten`` is written right before a message, its chat or an Akte is deleted
(``handover_akte.py``); until then the filings themselves say it. An open inbox item that names the
Akte of such a filing already hands that name on.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ho01_handover_akten"
down_revision: str | None = "tc01_transfer_cancel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("handovers", sa.Column("akten", postgresql.JSONB(), nullable=True))
    op.execute(
        "UPDATE handovers h SET akten = jsonb_build_array(jsonb_build_object("
        "'message', CAST(i.ref->>'filed' AS bigint), 'project', i.ref->'akte'->>'id', "
        "'confidential', COALESCE((SELECT p.confidential FROM projects p "
        "WHERE CAST(p.id AS text) = i.ref->'akte'->>'id' AND p.user_id = h.user_id), true))) "
        "FROM inbox_items i WHERE i.user_id = h.user_id AND i.source_type = 'handover' "
        "AND i.source_ref = CAST(h.id AS text) AND i.ref->>'filed' IS NOT NULL "
        "AND i.ref->'akte'->>'id' IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("handovers", "akten")
