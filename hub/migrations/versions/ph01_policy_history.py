"""setting_changes keeps the node policy's history too: what kind of change, and why

Revision ID: ph01_policy_history
Revises: ds01_memory_subject
Create Date: 2026-12-17

Additive: two nullable columns. ``kind`` names the page or call that changed the value (``house``,
``pools``, ``restore``, ...), ``reason`` says why in words. The node policy (``hub_settings``
``node_policy``) had no history, so a setting could go missing without a trace; its current value
becomes the first row here, so a later change always has a state to go back to.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ph01_policy_history"
down_revision: str | None = "ds01_memory_subject"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("setting_changes", sa.Column("kind", sa.String(40), nullable=True))
    op.add_column("setting_changes", sa.Column("reason", sa.Text(), nullable=True))
    op.execute(
        "INSERT INTO setting_changes (key, old_value, new_value, kind, reason) "
        "SELECT key, NULL, value, 'start', 'history begins: the policy as it stood' "
        "FROM hub_settings WHERE key = 'node_policy'"
    )


def downgrade() -> None:
    op.execute("DELETE FROM setting_changes WHERE key = 'node_policy'")
    op.drop_column("setting_changes", "reason")
    op.drop_column("setting_changes", "kind")
