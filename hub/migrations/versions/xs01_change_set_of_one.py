"""a single change is a change set of one call (X4)

Revision ID: xs01_change_set_of_one
Revises: cn01_card_nonces
Create Date: 2026-11-30

``project_change_sets.project_id`` may be empty (a call outside a project, ``project.create``).
The single changes of ``project_changes`` that still wait, or were decided in the last 30 days, are
copied into ``project_change_sets`` as sets of one ``call`` operation, with the same id (a card that
names a change keeps working), owner, task, state, result and times; their hash is the hash of a
set. Older rows are history nobody opens. ``project_changes`` itself stays, unwritten, until the
release after (so a roll-back keeps its rows); the downgrade deletes the copies and makes the
column required again (a set without a project is deleted with them).
"""

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "xs01_change_set_of_one"
down_revision: str | None = "cn01_card_nonces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEEP_DAYS = 30


def _hash(project_id: str, operations: list[dict[str, Any]]) -> str:
    # project_changesets.content_hash, frozen here: a migration does not import the app
    body = json.dumps({"project": project_id, "operations": operations}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def upgrade() -> None:
    op.alter_column("project_change_sets", "project_id", nullable=True)
    conn = op.get_bind()
    since = datetime.now(UTC) - timedelta(days=KEEP_DAYS)
    rows = conn.execute(
        sa.text(
            "SELECT id, user_id, task_id, capability, input, preview, status, result, "
            "created_at, decided_at FROM project_changes "
            "WHERE status IN ('pending', 'running') OR created_at >= :since "
            "OR decided_at >= :since"
        ),
        {"since": since},
    ).all()
    for r in rows:
        tool_input = r.input or {}
        project = _uuid(tool_input.get("project_id"))
        if project is None and _uuid(tool_input.get("node_id")) is not None:
            project = conn.execute(
                sa.text("SELECT project_id FROM project_nodes WHERE id = :id AND user_id = :u"),
                {"id": _uuid(tool_input["node_id"]), "u": r.user_id},
            ).scalar()
        if project is not None:
            owned = conn.execute(
                sa.text("SELECT 1 FROM projects WHERE id = :id AND user_id = :u"),
                {"id": project, "u": r.user_id},
            ).scalar()
            project = project if owned else None
        ops = [{"op": "call", "capability": r.capability, "input": tool_input}]
        preview = [{"index": 0, "op": "call", "capability": r.capability, "call": r.preview}]
        conn.execute(
            sa.text(
                "INSERT INTO project_change_sets (id, user_id, application, project_id, task_id, "
                "title, summary, operations, preview, content_hash, status, applied, result, "
                "created_at, decided_at) VALUES (:id, :user_id, 'project', :project_id, "
                ":task_id, '', '', CAST(:ops AS jsonb), CAST(:preview AS jsonb), :hash, "
                ":status, CAST(:applied AS jsonb), CAST(:result AS jsonb), :created_at, "
                ":decided_at) ON CONFLICT (id) DO NOTHING"
            ),
            {
                "id": r.id,
                "user_id": r.user_id,
                "project_id": project,
                "task_id": r.task_id,
                "ops": json.dumps(ops),
                "preview": json.dumps(preview),
                "hash": _hash(str(project), ops),
                "status": r.status,
                "applied": json.dumps([0] if r.status == "applied" else []),
                "result": None if r.result is None else json.dumps(r.result),
                "created_at": r.created_at,
                "decided_at": r.decided_at,
            },
        )


def downgrade() -> None:
    op.execute(
        "DELETE FROM project_change_sets WHERE jsonb_array_length(operations) = 1 "
        "AND operations -> 0 ->> 'op' = 'call'"
    )
    op.alter_column("project_change_sets", "project_id", nullable=False)
