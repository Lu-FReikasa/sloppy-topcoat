"""sheet_scopes.covers, orders.asked_message_id: the wider cases of the scope for sheet changes

Revision ID: sh06_sheet_scope_cases
Revises: sh05_sheet_scopes
Create Date: 2026-12-22

``covers`` 1 is what every scope given so far allows, so none of them grows; the wider cases need a
new click (2). ``asked_message_id`` ties an order to the person's own message; the orders so far
name none, so no change of theirs is saved without a click.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "sh06_sheet_scope_cases"
down_revision: str | None = "sh05_sheet_scopes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sheet_scopes", sa.Column("covers", sa.SmallInteger(), nullable=False, server_default="1")
    )
    op.add_column(
        "orders",
        sa.Column(
            "asked_message_id", sa.BigInteger(), sa.ForeignKey("messages.id", ondelete="SET NULL")
        ),
    )


def downgrade() -> None:
    op.drop_column("orders", "asked_message_id")
    # the hub before this knows only the narrow scope and would read a wider one as that
    op.drop_column("sheet_scopes", "covers")
