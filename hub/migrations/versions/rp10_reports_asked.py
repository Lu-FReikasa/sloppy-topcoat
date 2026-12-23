"""A report knows whether a person asked for it (reports.asked)

Revision ID: rp10_reports_asked
Revises: ui10_seven_areas
Create Date: 2026-12-23

A research started on the Research page runs as a block program, and the Ablage hid the reports of
block programs: the person's own result was not in the list. Reports a program made for itself stay
as they are. Of the ones that are there, a research whose task was a step of a program is taken as
asked for: better one too many in the list than a result nobody finds.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "rp10_reports_asked"
down_revision: str | None = "ui10_seven_areas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reports", sa.Column("asked", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.execute(
        "UPDATE reports SET asked = true FROM agent_tasks t WHERE t.id = reports.task_id"
        " AND t.origin = 'block' AND reports.application = 'research'"
    )


def downgrade() -> None:
    op.drop_column("reports", "asked")
