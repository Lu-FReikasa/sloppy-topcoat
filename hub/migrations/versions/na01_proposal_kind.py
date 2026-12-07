"""na01: proposal kind: a capability of a tool node, or a node's own action (D134 S2)

Revision ID: na01_proposal_kind
Revises: vo01_message_origin
Create Date: 2026-12-07

``agent_proposals.kind``: ``capability`` (every existing row: a capability of a tool node, run by
``capability.execute``) or ``node_action`` (one of the node's own whitelisted actions, such as
``models.cancel_download``, run by the hub's dispatch after the admin's click).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "na01_proposal_kind"
down_revision: str | None = "vo01_message_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_proposals",
        sa.Column("kind", sa.String(20), nullable=False, server_default="capability"),
    )


def downgrade() -> None:
    op.drop_column("agent_proposals", "kind")
