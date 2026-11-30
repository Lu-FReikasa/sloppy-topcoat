"""run record: a result names its run, a run names the run it follows (#264)

Revision ID: rr01_run_record
Revises: ta01_ui_assets
Create Date: 2026-11-30

Adds ``project_nodes.run_id`` (the agent run that produced a result) and
``agent_tasks.parent_run_id`` (a retry or an automatic next draft names the run it follows), both
``ON DELETE SET NULL``. Additive; the downgrade drops both columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "rr01_run_record"
down_revision: str | None = "ta01_ui_assets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "project_nodes",
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("agent_tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_project_nodes_run_id", "project_nodes", ["run_id"])
    op.add_column(
        "agent_tasks",
        sa.Column(
            "parent_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("agent_tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_agent_tasks_parent_run_id", "agent_tasks", ["parent_run_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_tasks_parent_run_id", table_name="agent_tasks")
    op.drop_column("agent_tasks", "parent_run_id")
    op.drop_index("ix_project_nodes_run_id", table_name="project_nodes")
    op.drop_column("project_nodes", "run_id")
