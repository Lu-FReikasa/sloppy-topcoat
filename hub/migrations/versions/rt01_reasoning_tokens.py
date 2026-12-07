"""job records: the tokens a reasoning model spent thinking

Revision ID: rt01_reasoning_tokens
Revises: ld02_lab_digests
Create Date: 2026-12-07

One nullable column on ``job_records``: ``reasoning_tokens``, the part of the generated tokens a
reasoning model spent thinking. llama-server counts thinking and answer against one
``max_tokens``; with this column a request that ended at the limit with no answer shows why.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "rt01_reasoning_tokens"
down_revision: str | None = "ld02_lab_digests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("job_records", sa.Column("reasoning_tokens", sa.Integer()))


def downgrade() -> None:
    op.drop_column("job_records", "reasoning_tokens")
