"""Database engine, session factory and liveness ping."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from sgmem.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Create the async engine. No connection is made until first use."""
    return create_async_engine(settings.database_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def ping(engine: AsyncEngine) -> None:
    """Run SELECT 1; raises on any failure."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
