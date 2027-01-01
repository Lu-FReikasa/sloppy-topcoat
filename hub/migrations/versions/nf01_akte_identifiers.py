"""every Akte gets a short name for its entries (data only)

Revision ID: nf01_akte_identifiers
Revises: ne01_fix_films
"""

import sqlalchemy as sa
from alembic import op

from topcoat_hub.project_ident import suggest

revision = "nf01_akte_identifiers"
down_revision = "ne01_fix_films"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db = op.get_bind()
    rows = db.execute(
        sa.text("SELECT id, user_id, title, identifier FROM projects ORDER BY created_at, id")
    ).all()
    taken: dict[object, set[str]] = {}
    for _, user, _, name in rows:
        if name:
            taken.setdefault(user, set()).add(name)
    for id_, user, title, name in rows:
        # the inbox is called in the person's language, not by a short name
        if name or title in ("Inbox", "Eingang"):
            continue
        new = suggest(title, taken.setdefault(user, set()))
        taken[user].add(new)
        db.execute(
            sa.text("UPDATE projects SET identifier = :n WHERE id = :i"), {"n": new, "i": id_}
        )


def downgrade() -> None:
    pass  # the names are the person's to keep; nothing else depends on them
