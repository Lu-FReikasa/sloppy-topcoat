"""Migration ho01: an open inbox item that names the Akte of a hand-over hands the name on."""

import json
import uuid

from alembic import command
from sqlalchemy import create_engine, text

from tests.conftest import TEST_DB_URL, alembic_config
from topcoat_hub.models import DEV_ADMIN_ID


def test_the_named_akte_moves_to_the_hand_over(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    named, unnamed, gone = uuid.uuid4(), uuid.uuid4(), str(uuid.uuid4())
    ids = {"i": [named, unnamed]}
    command.downgrade(cfg, "dw01_dev_worktrees")
    try:
        with engine.begin() as conn:
            for h, ref in (
                (named, {"akte": {"id": gone, "title": "Pump"}, "filed": 7}),
                (unnamed, {}),
            ):
                conn.execute(
                    text(
                        "INSERT INTO handovers (id, user_id, from_application, to_application,"
                        " dossier, dossier_hash, status) VALUES (:i, :u, 'chat', 'admin', '{}', '',"
                        " 'done')"
                    ),
                    {"i": h, "u": DEV_ADMIN_ID},
                )
                conn.execute(
                    text(
                        "INSERT INTO inbox_items (id, user_id, application, kind, source_type,"
                        " source_ref, title, summary, urgent, ref) VALUES (:i, :u, 'admin',"
                        " 'handover_result', 'handover', :s, '', '', false, CAST(:r AS jsonb))"
                    ),
                    {"i": h, "u": DEV_ADMIN_ID, "s": str(h), "r": json.dumps(ref)},
                )
        command.upgrade(cfg, "ho01_handover_akten")
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT id, akten FROM handovers WHERE id = ANY(:i)"), ids)
            got = {r.id: r.akten for r in rows}
        # an Akte that is gone may have been confidential
        entry = {"message": 7, "project": gone, "confidential": True}
        assert got == {named: [entry], unnamed: None}
        command.downgrade(cfg, "dw01_dev_worktrees")
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM inbox_items WHERE id = ANY(:i)"), ids)
            conn.execute(text("DELETE FROM handovers WHERE id = ANY(:i)"), ids)
        command.upgrade(cfg, "head")
        engine.dispose()
