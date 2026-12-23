"""Migration dw01: the screen-read mark moves from the repository to its copies, one per dev node
and name, and the downgrade puts the marks of all copies together again."""

import json
import uuid

from alembic import command
from sqlalchemy import create_engine, text

from tests.conftest import TEST_DB_URL, alembic_config
from topcoat_hub.models import DEV_ADMIN_ID

STATE = {
    "changed": True,
    "branches": ["topcoat/a"],
    "kept": ["topcoat/c"],
    "current": "topcoat/a",
}


def test_the_mark_moves_to_the_copies_and_back(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    tag = uuid.uuid4().hex[:8]
    nodes = sorted((uuid.uuid4(), uuid.uuid4()))
    command.downgrade(cfg, "md01_message_day_numbers")
    try:
        with engine.begin() as conn:
            for n in nodes:
                conn.execute(
                    text(
                        "INSERT INTO nodes (id, name, os, arch, public_key, state, config,"
                        " config_hash) VALUES (:i, :n, 'linux', 'amd64', :k, 'offline',"
                        " '{\"roles\": [\"dev\"]}', '')"
                    ),
                    {"i": n, "n": f"dw-{n.hex[:8]}", "k": n.hex},
                )
            for name, node, state in (
                (f"ext-{tag}", None, STATE),
                (f"loc-{tag}", nodes[0], STATE),
                (f"clean-{tag}", None, None),
            ):
                conn.execute(
                    text(
                        "INSERT INTO dev_repos (id, user_id, name, full_name, kind, node_id,"
                        " token_enc, default_branch, mode, test_template, screen_read_worktree)"
                        " VALUES (:i, :u, :n, '', :k, :node, '', 'main', 'read', 'none',"
                        " CAST(:s AS jsonb))"
                    ),
                    {
                        "i": uuid.uuid4(),
                        "u": DEV_ADMIN_ID,
                        "n": name,
                        "k": "local" if node else "external",
                        "node": node,
                        "s": json.dumps(state) if state else None,
                    },
                )
        command.upgrade(cfg, "dw01_dev_worktrees")
        with engine.begin() as conn:
            rows = conn.execute(
                text("SELECT name, node_id, screen_read FROM dev_worktrees WHERE name LIKE :n"),
                {"n": f"%-{tag}"},
            ).all()
            got = {(r.name, r.node_id): r.screen_read for r in rows}
            # an external repository may have a copy on any node, a local one is on its own
            # node; which of the two copies is on ``current`` was never kept
            ext = {k: v for k, v in STATE.items() if k != "current"}
            want = {(f"ext-{tag}", n): ext for n in nodes} | {(f"loc-{tag}", nodes[0]): STATE}
            assert {k: v for k, v in got.items() if k[1] in nodes} == want
            assert not [k for k in got if k[0] == f"clean-{tag}"]
            conn.execute(
                text(
                    "UPDATE dev_worktrees SET screen_read = CAST(:s AS jsonb)"
                    " WHERE name = :n AND node_id = :i"
                ),
                {
                    "s": json.dumps(
                        {"changed": False, "branches": ["topcoat/b"], "kept": ["topcoat/d"]}
                    ),
                    "n": f"ext-{tag}",
                    "i": nodes[1],
                },
            )
        command.downgrade(cfg, "md01_message_day_numbers")
        with engine.connect() as conn:
            back = conn.scalar(
                text("SELECT screen_read_worktree FROM dev_repos WHERE name = :n"),
                {"n": f"ext-{tag}"},
            )
            assert back == {
                "changed": True,
                "branches": ["topcoat/a", "topcoat/b"],
                "kept": ["topcoat/c", "topcoat/d"],
            }
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM dev_repos WHERE name LIKE :n"), {"n": f"%-{tag}"})
            conn.execute(text("DELETE FROM nodes WHERE id = ANY(:i)"), {"i": nodes})
        command.upgrade(cfg, "head")
        engine.dispose()
