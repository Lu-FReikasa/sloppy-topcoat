"""a click on "apply and test" may wait for the workshop

Revision ID: aq01_apply_queue
Revises: bs01_block_steps
Create Date: 2026-12-28

A second click while a draft was being applied was refused ("another fix is being applied"); it
now waits in the state ``waiting``.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "aq01_apply_queue"
down_revision: str | None = "bs01_block_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = (
    "'draft', 'applying', 'testing', 'passed', 'failed', 'queued', 'live', "
    "'rolled_back', 'refused', 'discarded'"
)


def _check(states: str) -> None:
    op.drop_constraint("ck_issue_fixes_state", "issue_fixes", type_="check")
    op.create_check_constraint("ck_issue_fixes_state", "issue_fixes", f"state IN ({states})")


def upgrade() -> None:
    _check(f"{STATES}, 'waiting'")


def downgrade() -> None:
    op.execute("UPDATE issue_fixes SET state = 'draft' WHERE state = 'waiting'")
    _check(STATES)
