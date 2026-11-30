"""The migrations form one line: two branches that each added a migration on the same parent leave
two heads, and ``alembic upgrade head`` then refuses to run (2026-11-29: ``wf02`` after #257/#265).
The test needs no database."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

HUB_DIR = Path(__file__).resolve().parents[1]


def test_the_migrations_have_exactly_one_head() -> None:
    cfg = Config(str(HUB_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(HUB_DIR / "migrations"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1, (
        f"the migrations have {len(heads)} heads ({', '.join(sorted(heads))}): set the "
        "down_revision of the newer one to the other head"
    )
