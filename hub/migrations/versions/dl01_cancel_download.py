"""dl01: default action models.cancel_download for nodes that download models (#424, D14)

Revision ID: dl01_cancel_download
Revises: sh03_sheet_view_transpose
Create Date: 2026-12-04

Data only: nodes that may run ``models.download`` get ``models.cancel_download`` too, with a
``config_changed`` event. Tool nodes (no ``models.download``) are left alone. The downgrade keeps
the action: a node that lists an action its hub does not send is harmless.
"""

from collections.abc import Sequence

from alembic import op

from topcoat_hub.configmigrate import add_default_actions

revision: str = "dl01_cancel_download"
down_revision: str | None = "sh03_sheet_view_transpose"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    add_default_actions(
        op.get_bind(),
        ["models.cancel_download"],
        source="migration dl01",
        only_with="models.download",
    )


def downgrade() -> None:
    pass
