"""Alembic environment. Uses the hub settings for the database URL."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from topcoat_hub.config import get_settings
from topcoat_hub.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

# Indexes that only a migration creates: Alembic cannot compare an expression index with the
# model (Postgres stores the expression in its own normalised spelling), so `alembic check`
# would report a difference that is none.
MIGRATION_ONLY_INDEXES = {
    "ix_knowledge_chunks_fts",
    # partial HNSW indexes per embedding size on a cast of the untyped column (#608)
    "ix_memory_items_embedding_hnsw_384",
    "ix_memory_items_embedding_hnsw_1024",
}


def include_object(_obj: object, name: str | None, type_: str, *_rest: object) -> bool:
    return not (type_ == "index" and name in MIGRATION_ONLY_INDEXES)


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
