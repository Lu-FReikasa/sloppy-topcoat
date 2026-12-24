"""the screen-read mark belongs to one scratch copy: a repository name on one dev node (D131)

Revision ID: dw01_dev_worktrees
Revises: md01_message_day_numbers
Create Date: 2026-12-23

``dev_worktrees`` takes over from ``dev_repos.screen_read_worktree``. A mark that is there moves to
the node of its repository; an external repository may have a copy on any node, so it moves to
every one. ``current`` (the branch the last ``repo.start`` anywhere left) says nothing about a
single copy when several dev nodes may have one: it stays behind then, and a copy whose branch is
not known counts as marked while a branch is. The downgrade puts the marks of all copies of a
repository together again.
"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "dw01_dev_worktrees"
down_revision: str | None = "md01_message_day_numbers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "dev_worktrees",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "node_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("nodes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("screen_read", postgresql.JSONB(), nullable=True),
    )
    op.execute(
        "INSERT INTO dev_worktrees (user_id, node_id, name, screen_read) "
        "SELECT r.user_id, n.id, r.name, CASE WHEN r.node_id IS NULL AND "
        "(SELECT count(*) FROM nodes d WHERE d.config->'roles' @> '\"dev\"'::jsonb) > 1 "
        "THEN r.screen_read_worktree - 'current' ELSE r.screen_read_worktree END "
        "FROM dev_repos r "
        "JOIN nodes n ON r.node_id IS NULL OR n.id = r.node_id "
        "WHERE jsonb_typeof(r.screen_read_worktree) = 'object'"
    )
    op.drop_column("dev_repos", "screen_read_worktree")


def downgrade() -> None:
    op.add_column("dev_repos", sa.Column("screen_read_worktree", postgresql.JSONB(), nullable=True))
    db = op.get_bind()
    together: dict[tuple[Any, str], dict[str, Any]] = {}
    for user, name, state in db.execute(
        sa.text(
            "SELECT user_id, name, screen_read FROM dev_worktrees "
            "WHERE jsonb_typeof(screen_read) = 'object'"
        )
    ):
        # no ``current``: a copy whose branch is not known counts as marked while a branch is
        out = together.setdefault((user, name), {"changed": False, "branches": []})
        out["changed"] = out["changed"] or bool(state.get("changed"))
        out["branches"] = sorted({*out["branches"], *(state.get("branches") or [])})
        if kept := {*(out.get("kept") or []), *(state.get("kept") or [])}:
            out["kept"] = sorted(kept)
    for (user, name), state in together.items():
        db.execute(
            sa.text(
                "UPDATE dev_repos SET screen_read_worktree = CAST(:s AS jsonb) "
                "WHERE user_id = :u AND name = :n"
            ),
            {"s": json.dumps(state), "u": user, "n": name},
        )
    op.drop_table("dev_worktrees")
