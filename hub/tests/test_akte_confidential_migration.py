"""Migration ak05 (D138): an Akte made before it is not confidential; the downgrade drops the
column and keeps the rows. The session's database is brought back to head at the end."""

import uuid

from alembic import command
from sqlalchemy import create_engine, inspect, text

from tests.conftest import TEST_DB_URL, alembic_config
from topcoat_hub.models import DEV_ADMIN_ID


def _columns(engine: object, name: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(name)}  # type: ignore[arg-type]


def test_ak05_starts_not_confidential_and_downgrades(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    project_id = uuid.uuid4()
    command.downgrade(cfg, "ak04_akte_reports")
    try:
        assert "confidential" not in _columns(engine, "projects")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO projects (id, user_id, application, title, description, status,"
                    " scope, favorite, revision, created_at, updated_at) VALUES (:id, :u,"
                    " 'project', 'Before ak05', '', 'active', '{}', false, 1, now(), now())"
                ),
                {"id": project_id, "u": DEV_ADMIN_ID},
            )

        command.upgrade(cfg, "ak05_akte_confidential")
        with engine.connect() as conn:
            secret = conn.scalar(
                text("SELECT confidential FROM projects WHERE id = :p"), {"p": project_id}
            )
        assert secret is False

        command.downgrade(cfg, "ak04_akte_reports")
        assert "confidential" not in _columns(engine, "projects")
        with engine.connect() as conn:
            kept = conn.scalar(
                text("SELECT count(*) FROM projects WHERE id = :p"), {"p": project_id}
            )
        assert kept == 1
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM projects WHERE id = :p"), {"p": project_id})
        engine.dispose()
