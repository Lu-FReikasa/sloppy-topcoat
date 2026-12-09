"""Migration ak02 (D138 step 2): Verlauf lines written before it get hash version 1 and no ids, and
their chain verifies unchanged; the downgrade drops the three columns and keeps the lines. The
session's database is brought back to head at the end."""

import uuid
from datetime import UTC, datetime

from alembic import command
from sqlalchemy import column, create_engine, inspect, table, text

from tests.conftest import TEST_DB_URL, alembic_config
from topcoat_hub.models import DEV_ADMIN_ID, ProjectEvent
from topcoat_hub.project_events import GENESIS, core_of, event_hash, payload_hash, verify

NEW = {"conversation_id", "message_id", "hash_version"}


def _old_lines(project_id: uuid.UUID) -> list[dict[str, object]]:
    """Two lines as the hub wrote them before ak02: hashed without version and ids."""
    lines: list[dict[str, object]] = []
    prev = GENESIS
    for seq, kind in ((1, "project.created"), (2, "project.updated")):
        line: dict[str, object] = {
            "id": uuid.uuid4(), "user_id": DEV_ADMIN_ID, "application": "project", "seq": seq,
            "at": datetime(2026, 12, 1, 12, seq, tzinfo=UTC), "project_id": project_id,
            "node_id": None, "project_title": "Before ak02", "node_ref": None, "node_title": None,
            "actor_kind": "person", "actor_app": None, "agent_task_id": None, "chain_id": None,
            "change_set_id": None, "group_id": None, "kind": kind, "payload": None, "reason": "",
            "payload_hash": payload_hash(None, ""), "prev_hash": prev,
        }  # fmt: skip
        line["hash"] = event_hash(core_of(ProjectEvent(**line, hash_version=1)), prev)
        prev = str(line["hash"])
        lines.append(line)
    return lines


def test_ak02_keeps_old_lines_verifying(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    project_id = uuid.uuid4()
    command.downgrade(cfg, "ak01_akten_links")
    try:
        assert NEW.isdisjoint(c["name"] for c in inspect(engine).get_columns("project_events"))
        with engine.begin() as conn:
            lines = _old_lines(project_id)
            # the table as ak01 has it: the model's own table would add hash_version
            old_table = table("project_events", *(column(k) for k in lines[0]))
            conn.execute(old_table.insert(), lines)

        command.upgrade(cfg, "ak02_event_messages")
        with engine.connect() as conn:
            rows = (
                conn.execute(
                    text("SELECT * FROM project_events WHERE project_id = :p ORDER BY seq"),
                    {"p": project_id},
                )
                .mappings()
                .all()
            )
        assert [r["hash_version"] for r in rows] == [1, 1]
        assert all(r["conversation_id"] is None and r["message_id"] is None for r in rows)
        assert verify([ProjectEvent(**dict(r)) for r in rows]) == []

        command.downgrade(cfg, "ak01_akten_links")
        assert NEW.isdisjoint(c["name"] for c in inspect(engine).get_columns("project_events"))
        with engine.connect() as conn:
            kept = conn.scalar(
                text("SELECT count(*) FROM project_events WHERE project_id = :p"),
                {"p": project_id},
            )
        assert kept == 2
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(
                text("DELETE FROM project_events WHERE project_id = :p"), {"p": project_id}
            )
        engine.dispose()
