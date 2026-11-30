"""messages: one more kind, ``handover_dossier`` (finding 03, residual 1)

Revision ID: wf02_dossier_message_kind
Revises: wf01_task_person_text
Create Date: 2026-11-29

Additive: the check constraint on ``messages.kind`` allows ``handover_dossier``, the first message
of a conversation a hand-over opened. It is shown and replayed like one of the person's messages,
but the sending side's model wrote it, so a later check in that chat does not take its URLs as the
person's. Dossiers stored before keep ``say``. The downgrade turns them back into ``say``.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "wf02_dossier_message_kind"
down_revision: str | None = "wf01_task_person_text"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("messages_kind_check", "messages", type_="check")
    op.create_check_constraint(
        "messages_kind_check",
        "messages",
        "kind IN ('say', 'progress', 'report', 'handoff', 'reaction', 'handover_dossier')",
    )


def downgrade() -> None:
    op.execute("UPDATE messages SET kind = 'say' WHERE kind = 'handover_dossier'")
    op.drop_constraint("messages_kind_check", "messages", type_="check")
    op.create_check_constraint(
        "messages_kind_check",
        "messages",
        "kind IN ('say', 'progress', 'report', 'handoff', 'reaction')",
    )
