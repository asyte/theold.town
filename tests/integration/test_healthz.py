"""/healthz reports the app version and whether the database answers."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.db import dispose_engines
from app.health import app_version
from app.main import create_app


async def _healthz(host: str, database_url: str | None = None) -> tuple[int, dict[str, object]]:
    settings = get_settings()
    if database_url is not None:
        settings = settings.model_copy(update={"database_url": database_url})
    app = create_app(settings)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url=f"http://{host}") as client:
            response = await client.get("/healthz")
    finally:
        await dispose_engines()
    assert response.headers["cache-control"] == "no-store"
    return response.status_code, response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "host", ["theold.town", "admin.theold.town", "pontiac.theold.town", "127.0.0.1:8000"]
)
async def test_healthz_with_database_up(database_url: str, host: str) -> None:
    status, body = await _healthz(host)
    assert status == 200
    assert body == {"status": "ok", "version": app_version(), "database": True}


@pytest.mark.asyncio
async def test_healthz_with_database_down() -> None:
    # Nothing listens on port 1, so the connection is refused at once.
    down = "postgresql+asyncpg://theoldtown:theoldtown@127.0.0.1:1/theoldtown_test"
    status, body = await _healthz("admin.theold.town", down)
    assert status == 503
    assert body == {"status": "unavailable", "version": app_version(), "database": False}
