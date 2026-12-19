"""An Akten scope of an Ablage is a mandate without a branch (D146)

Revision ID: ak01_akten_scope
Revises: kb01_knowledge_pages
Create Date: 2026-12-19

The branch check of project_mandates allows an empty branch for target 'akten' only; every other
mandate still names a branch below topcoat/.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "ak01_akten_scope"
down_revision: str | None = "kb01_knowledge_pages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_project_mandates_branch", "project_mandates", type_="check")
    op.create_check_constraint(
        "ck_project_mandates_branch",
        "project_mandates",
        "branch LIKE 'topcoat/%' OR (target = 'akten' AND branch = '')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM project_mandates WHERE target = 'akten'")
    op.drop_constraint("ck_project_mandates_branch", "project_mandates", type_="check")
    op.create_check_constraint(
        "ck_project_mandates_branch", "project_mandates", "branch LIKE 'topcoat/%'"
    )
