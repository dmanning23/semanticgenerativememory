import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from sgmem.store.migrations import downgrade, upgrade

pytestmark = pytest.mark.integration


def _has_extension(url: str, name: str) -> bool:
    async def run() -> bool:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                result = await conn.execute(
                    text("SELECT 1 FROM pg_extension WHERE extname = :n"), {"n": name}
                )
                return result.first() is not None
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_upgrade_creates_vector_extension(pg_url: str) -> None:
    upgrade(pg_url)
    assert _has_extension(pg_url, "vector")


def test_upgrade_is_idempotent(pg_url: str) -> None:
    upgrade(pg_url)
    upgrade(pg_url)
    assert _has_extension(pg_url, "vector")


def test_downgrade_removes_vector_extension(pg_url: str) -> None:
    upgrade(pg_url)
    downgrade(pg_url)
    assert not _has_extension(pg_url, "vector")
    upgrade(pg_url)  # leave DB migrated for other tests
