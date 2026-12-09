"""FastAPI app factory."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from sgmem.config import Settings, get_settings
from sgmem.store.db import create_engine, ping

logger = logging.getLogger(__name__)

DbCheck = Callable[[], Awaitable[None]]


def create_app(settings: Settings | None = None, db_check: DbCheck | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings)
        try:
            yield
        finally:
            await app.state.engine.dispose()

    app = FastAPI(title="SGMem", lifespan=lifespan)
    check: DbCheck = db_check or (lambda: ping(app.state.engine))

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            await asyncio.wait_for(check(), settings.healthz_db_timeout_s)
        except Exception as exc:
            logger.warning("healthz database check failed: %s", type(exc).__name__)
            return JSONResponse(
                status_code=503, content={"status": "degraded", "database": "error"}
            )
        return JSONResponse(content={"status": "ok", "database": "ok"})

    return app
