"""Database engine and session factory."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from topcoat_hub.services import services


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def release(db: AsyncSession) -> None:
    """Give the connection of a session back before calling something that opens a session of its
    own. A request that holds one connection and waits for a second stops the hub as soon as every
    connection of the pool is held like that. The rows read so far stay, and the session takes a
    connection again when it is used. It is a commit: what the session changed so far is saved and
    its locks are gone, so never call it between changes that belong together."""
    await db.commit()


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a session bound to the app's engine."""
    async with services(request).sessionmaker() as session:
        yield session
