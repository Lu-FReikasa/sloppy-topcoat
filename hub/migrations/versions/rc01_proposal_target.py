"""rc01: a proposal keeps what its target looked like when the card was made (D132 section 6)

Revision ID: rc01_proposal_target
Revises: ak02_event_messages
Create Date: 2026-12-09

Schema: ``agent_proposals`` gets ``target`` (JSONB, nullable): for a container or stack restart the
image, state, start time and compose project with its other containers, read from the node when
the card is made. Existing rows keep NULL (the card shows nothing extra).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "rc01_proposal_target"
down_revision: str | None = "ak02_event_messages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_proposals", sa.Column("target", postgresql.JSONB()))


def downgrade() -> None:
    op.drop_column("agent_proposals", "target")
