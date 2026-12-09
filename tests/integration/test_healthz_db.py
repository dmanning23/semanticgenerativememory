import httpx
import pytest

from sgmem.app import create_app
from sgmem.config import Settings

pytestmark = pytest.mark.integration


async def test_healthz_ok_against_real_db(pg_url: str) -> None:
    app = create_app(Settings(_env_file=None, database_url=pg_url))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        r = await client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"
