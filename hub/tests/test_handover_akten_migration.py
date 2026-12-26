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
    # the Akte that is named: deleted for good, open, confidential
    named = {uuid.uuid4(): state for state in (None, False, True)}
    unnamed = uuid.uuid4()
    ids = {"i": [*named, unnamed]}
    command.downgrade(cfg, "tc01_transfer_cancel")
    try:
        with engine.begin() as conn:
            for akte, confidential in named.items():
                if confidential is not None:
                    conn.execute(
                        text(
                            "INSERT INTO projects (id, user_id, application, title, description,"
                            " status, revision, confidential)"
                            " VALUES (:i, :u, 'project', :t, '', 'active', 1, :c)"
                        ),
                        {"i": akte, "u": DEV_ADMIN_ID, "t": str(akte), "c": confidential},
                    )
            refs = {a: {"akte": {"id": str(a), "title": "Pump"}, "filed": 7} for a in named}
            for h, ref in (refs | {unnamed: {}}).items():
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
        assert got == {unnamed: None} | {
            a: [{"message": 7, "project": str(a), "confidential": state is not False}]
            for a, state in named.items()
        }
        command.downgrade(cfg, "tc01_transfer_cancel")
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM inbox_items WHERE id = ANY(:i)"), ids)
            conn.execute(text("DELETE FROM handovers WHERE id = ANY(:i)"), ids)
            conn.execute(text("DELETE FROM projects WHERE id = ANY(:i)"), ids)
        command.upgrade(cfg, "head")
        engine.dispose()
