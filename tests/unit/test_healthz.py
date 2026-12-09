import asyncio
import logging
import time

import httpx
import pytest
from fastapi import FastAPI

from sgmem.app import create_app
from sgmem.config import Settings


async def _get_healthz(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        return await client.get("/healthz")


async def test_healthz_ok() -> None:
    async def check() -> None:
        return None

    app = create_app(Settings(_env_file=None), db_check=check)
    r = await _get_healthz(app)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok"}


async def test_healthz_db_error() -> None:
    async def check() -> None:
        raise OSError("boom")

    app = create_app(Settings(_env_file=None), db_check=check)
    r = await _get_healthz(app)
    assert r.status_code == 503
    assert r.json() == {"status": "degraded", "database": "error"}


async def test_healthz_db_timeout() -> None:
    async def check() -> None:
        await asyncio.sleep(1)

    app = create_app(Settings(_env_file=None, healthz_db_timeout_s=0.05), db_check=check)
    start = time.monotonic()
    r = await _get_healthz(app)
    elapsed = time.monotonic() - start
    assert r.status_code == 503
    assert elapsed < 0.5


async def test_healthz_failure_does_not_leak_secrets(caplog: pytest.LogCaptureFixture) -> None:
    settings = Settings(_env_file=None, database_url="postgresql+asyncpg://u:s3cret@db:5432/x")

    async def check() -> None:
        raise OSError(settings.database_url)

    app = create_app(settings, db_check=check)
    with caplog.at_level(logging.WARNING):
        r = await _get_healthz(app)
    assert "s3cret" not in r.text
    assert "s3cret" not in caplog.text
    assert "OSError" in caplog.text
