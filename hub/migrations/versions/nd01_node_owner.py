"""Nodes have an owner and can be shared (D157).

Every node that exists belongs to the seeded admin row: until now the hub had one person.

Revision ID: nd01_node_owner
Revises: aq01_apply_queue
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "nd01_node_owner"
down_revision = "aq01_apply_queue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("nodes", sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_nodes_owner", "nodes", "users", ["owner_id"], ["id"], ondelete="SET NULL"
    )
    op.create_table(
        "node_shares",
        sa.Column(
            "node_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("nodes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.execute(
        "UPDATE nodes SET owner_id = "
        "(SELECT id FROM users WHERE role = 'admin' ORDER BY created_at, id LIMIT 1)"
    )


def downgrade() -> None:
    op.drop_table("node_shares")
    op.drop_constraint("fk_nodes_owner", "nodes", type_="foreignkey")
    op.drop_column("nodes", "owner_id")
