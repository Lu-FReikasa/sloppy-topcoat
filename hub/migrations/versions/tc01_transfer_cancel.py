"""tc01: default action models.cancel_transfer for nodes that copy models (E2-07, D51, D14)

Revision ID: tc01_transfer_cancel
Revises: dw01_dev_worktrees
Create Date: 2026-12-24

Data only: nodes that may run ``models.send`` or ``models.receive`` get ``models.cancel_transfer``
too, with a ``config_changed`` event. Tool nodes are left alone. The downgrade keeps the action: a
node that lists an action its hub does not send is harmless.
"""

from collections.abc import Sequence

from alembic import op

from topcoat_hub.configmigrate import add_default_actions

revision: str = "tc01_transfer_cancel"
down_revision: str | None = "dw01_dev_worktrees"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for part in ("models.send", "models.receive"):
        add_default_actions(
            op.get_bind(),
            ["models.cancel_transfer"],
            source="migration tc01",
            only_with=part,
        )


def downgrade() -> None:
    pass
