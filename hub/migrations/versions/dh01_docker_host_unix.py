"""stored tcp:// docker_host values move to the read proxy's unix socket (#388)

Revision ID: dh01_docker_host_unix
Revises: xc01_drop_project_changes
Create Date: 2026-12-04

The node config schema accepts only ``unix://`` for ``tools.docker_host`` from this release on.
The hub checks the whole stored config on every change (the lesson of #310), so a node whose
stored config still holds a ``tcp://`` address could no longer be edited at all. Its value moves
to ``unix:///run/topcoat-docker-read.sock``, the read proxy's socket of INSTALL-NODE section 4,
and the ``config_changed`` event (D14) names the old value. Not the default instead: that is the
Docker daemon's own socket, and a node that read through a proxy must not be moved to the raw
socket silently. A node without that socket answers its docker capabilities with "cannot
connect" until the read proxy runs there.

The downgrade puts the old values back from those events, where the admin has not changed the
value since.
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from topcoat_hub.configmigrate import move_tools_value
from topcoat_hub.protocol import config_hash

revision: str = "dh01_docker_host_unix"
down_revision: str | None = "xc01_drop_project_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCE = "dh01_docker_host_unix"
PROXY_SOCKET = "unix:///run/topcoat-docker-read.sock"


def upgrade() -> None:
    move_tools_value(op.get_bind(), "docker_host", "tcp://", PROXY_SOCKET, SOURCE)


def downgrade() -> None:
    conn = op.get_bind()
    events = conn.execute(
        sa.text(
            "SELECT DISTINCT ON (node_id) node_id, data FROM node_events "
            "WHERE kind = 'config_changed' AND data ->> 'source' = :s ORDER BY node_id, id DESC"
        ),
        {"s": SOURCE},
    ).all()
    for node_id, data in events:
        row = conn.execute(
            sa.text("SELECT config FROM nodes WHERE id = :id"), {"id": node_id}
        ).first()
        if row is None or (row[0].get("tools") or {}).get("docker_host") != data["to"]:
            continue  # changed by hand since: keep what the admin set
        config = row[0]
        config["tools"]["docker_host"] = data["from"]
        conn.execute(
            sa.text("UPDATE nodes SET config = CAST(:c AS jsonb), config_hash = :h WHERE id = :id"),
            {"c": json.dumps(config), "h": config_hash(config), "id": node_id},
        )
    conn.execute(
        sa.text("DELETE FROM node_events WHERE kind = 'config_changed' AND data ->> 'source' = :s"),
        {"s": SOURCE},
    )
