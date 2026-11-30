"""what the person wrote for an agent run (finding 03, residual 1)

Revision ID: wf01_task_person_text
Revises: so02_order_cards
Create Date: 2026-11-29

Adds ``agent_tasks.person_text``: the text the person wrote themselves for a run (the task box,
their chat messages, a revision note and comments). A run fetches a URL without a search hit only
when it is in this text, no longer when it is anywhere in the prompt. Additive and nullable:
tasks from before have none, so a run resumed from them fetches only its own hits. The downgrade
drops the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "wf01_task_person_text"
down_revision: str | None = "so02_order_cards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_tasks", sa.Column("person_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_tasks", "person_text")
