"""The one chat's stored tool choices get the Akten group (2026-12-19)

Revision ID: ak02_chat_scope_akten
Revises: ak01_akten_scope
Create Date: 2026-12-19

Data only. The chat's ceiling gained the group ``project`` (the Akten). A list of groups a person
chose before could not name it, so the ceiling (which keeps only what the choice names) would hide
the Akten from every chat that starts with that choice. The group is added once to each stored list
of the person's last choice and of the free chat's conversations; a later switch-off is kept.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "ak02_chat_scope_akten"
down_revision: str | None = "ak01_akten_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ADD = """
UPDATE {table}
SET tool_scope = jsonb_set(
    tool_scope::jsonb, '{{groups}}', (tool_scope::jsonb -> 'groups') || '"project"'::jsonb
)
WHERE tool_scope IS NOT NULL
  AND jsonb_typeof(tool_scope::jsonb -> 'groups') = 'array'
  AND NOT (tool_scope::jsonb -> 'groups') ? 'project'
  {extra}
"""


def upgrade() -> None:
    op.execute(_ADD.format(table="user_settings", extra=""))
    op.execute(
        _ADD.format(
            table="conversations", extra="AND (application IS NULL OR application = 'chat')"
        )
    )


def downgrade() -> None:
    pass  # a group a person may switch off again; taking it away would also undo their choice
