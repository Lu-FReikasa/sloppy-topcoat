"""how a task is run, as a checked column (X2 step 1)

Revision ID: tr01_task_run
Revises: rr01_run_record
Create Date: 2026-11-30

Adds ``project_nodes.run`` (JSONB): the task's application, mode, result form, program, models,
area, files and page, which tasks held as German lines in their body (``Zielanwendung:`` ...). The
upgrade reads the lines of every task once into the column and leaves the bodies as they are: a
line goes out of a body only when the body is written again (task_run.lift), so nothing is lost if
a line was read wrong. The downgrade drops the column; the lines are still in the bodies.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from topcoat_hub.task_run import check, from_lines

revision: str = "tr01_task_run"
down_revision: str | None = "rr01_run_record"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("project_nodes", sa.Column("run", postgresql.JSONB(), nullable=True))
    conn = op.get_bind()
    nodes = sa.table(
        "project_nodes",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("kind", sa.String),
        sa.column("body", sa.Text),
        sa.column("run", postgresql.JSONB()),
    )
    rows = conn.execute(
        sa.select(nodes.c.id, nodes.c.body).where(nodes.c.kind == "task", nodes.c.body.op("~")(":"))
    ).all()
    for row in rows:
        found = from_lines(row.body)
        run = {}
        for key, value in found.items():
            try:
                run.update(check({key: value}) or {})
            except ValueError:
                continue
        if run:
            conn.execute(sa.update(nodes).where(nodes.c.id == row.id).values(run=run))


def downgrade() -> None:
    op.drop_column("project_nodes", "run")
