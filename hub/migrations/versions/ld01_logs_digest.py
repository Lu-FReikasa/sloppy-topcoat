"""tool nodes: the read capability logs.digest (D133 stage 1, #577)

Revision ID: ld01_logs_digest
Revises: vo01_message_origin
Create Date: 2026-12-07

Data only. logs.digest (a summary of the node's logs: templates with counts and state events) is
switched on for every tool node that already takes capability calls, like the other log reads. It
is a named-only grant (tools.NAMED_ONLY_PREFIXES): a "*" grant does not cover it, so switching it on
hands it to admins only. A node that does not offer it (an older program) simply does not list it.
"""

from collections.abc import Sequence

from alembic import op

from topcoat_hub.configmigrate import add_default_capabilities

revision: str = "ld01_logs_digest"
down_revision: str | None = "vo01_message_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    add_default_capabilities(op.get_bind(), ["logs.digest"], "ld01_logs_digest", only_role="tools")


def downgrade() -> None:
    # the name stays in the lists: a capability a node does not offer is ignored
    pass
