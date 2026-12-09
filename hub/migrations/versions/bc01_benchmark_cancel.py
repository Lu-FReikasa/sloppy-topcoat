"""bc01: default action node.benchmark_cancel for nodes that benchmark (#831, D14)

Revision ID: bc01_benchmark_cancel
Revises: fr01_folder_releases
Create Date: 2026-12-08

Data only: nodes that may run ``node.benchmark`` get ``node.benchmark_cancel`` too, with a
``config_changed`` event, so an admin can stop a benchmark that runs too long. Tool nodes (no
``node.benchmark``) are left alone. The downgrade keeps the action: a node that lists an action its
hub does not send is harmless.
"""

from collections.abc import Sequence

from alembic import op

from topcoat_hub.configmigrate import add_default_actions

revision: str = "bc01_benchmark_cancel"
down_revision: str | None = "fr01_folder_releases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    add_default_actions(
        op.get_bind(),
        ["node.benchmark_cancel"],
        source="migration bc01",
        only_with="node.benchmark",
    )


def downgrade() -> None:
    pass
