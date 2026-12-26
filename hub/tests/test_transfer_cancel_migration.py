"""Migration tc01: a node that may copy models may also be told to stop, a tool node stays alone."""

import json
import uuid

from alembic import command
from sqlalchemy import create_engine, text

from tests.conftest import TEST_DB_URL, alembic_config

ACTION = "models.cancel_transfer"


def test_only_nodes_that_copy_models_get_the_action_once(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    before = {
        "both": ["models.send", "models.receive"],
        "target": ["models.list", "models.receive"],
        "tool": ["capability.invoke"],
    }
    ids = {name: uuid.uuid4() for name in before}
    command.downgrade(cfg, "dw01_dev_worktrees")
    try:
        with engine.begin() as conn:
            for name, actions in before.items():
                conn.execute(
                    text(
                        "INSERT INTO nodes (id, name, os, arch, public_key, state, config,"
                        " config_hash) VALUES (:i, :n, 'linux', 'amd64', :k, 'offline',"
                        " CAST(:c AS jsonb), '')"
                    ),
                    {
                        "i": ids[name],
                        "n": f"tc-{ids[name].hex[:8]}",
                        "k": ids[name].hex,
                        "c": json.dumps({"allowed_actions": actions}),
                    },
                )
        command.upgrade(cfg, "tc01_transfer_cancel")
        with engine.begin() as conn:
            got = {
                name: conn.execute(
                    text("SELECT config->'allowed_actions' FROM nodes WHERE id = :i"), {"i": i}
                ).scalar_one()
                for name, i in ids.items()
            }
        assert got["both"] == [*before["both"], ACTION]
        assert got["target"] == [*before["target"], ACTION]
        assert got["tool"] == before["tool"]
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            for i in ids.values():
                conn.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": i})
        engine.dispose()
