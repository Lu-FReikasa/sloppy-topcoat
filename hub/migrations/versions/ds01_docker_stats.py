"""tool nodes: the read capability docker.stats (#390)

Revision ID: ds01_docker_stats
Revises: xc01_drop_project_changes
Create Date: 2026-12-04

Data only. docker.stats (CPU and memory per container) is switched on for every tool node that
already takes capability calls, like the other docker.* reads. A node that does not offer it (an
older program) simply does not list it.
"""

from collections.abc import Sequence

from alembic import op

from topcoat_hub.configmigrate import add_default_capabilities

revision: str = "ds01_docker_stats"
down_revision: str | None = "xc01_drop_project_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    add_default_capabilities(
        op.get_bind(), ["docker.stats"], "ds01_docker_stats", only_role="tools"
    )


def downgrade() -> None:
    # the name stays in the lists: a capability a node does not offer is ignored
    pass
