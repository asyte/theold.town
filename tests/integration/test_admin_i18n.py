"""Admin messages in a pseudo-locale built from the extracted catalog."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from i18nsupport import PSEUDO, pseudo, write_catalogs
from sqlalchemy.ext.asyncio import AsyncSession
from test_account import Browser, browser, post_form, user
from test_photo import _asset, photo

from app.db import get_session
from app.main import create_app
from app.models.photo import ImageKind, Photograph

__all__ = ["browser", "photo", "user"]
pytestmark = pytest.mark.asyncio


@pytest.fixture
def app(db_session: AsyncSession, tmp_path: Path) -> FastAPI:
    app = create_app(catalogs=write_catalogs(tmp_path / "i18n", {PSEUDO: True}))
    app.dependency_overrides[get_session] = lambda: db_session
    return app


async def test_existing_devices_follow_the_page_language(browser: Browser) -> None:
    client = await browser()
    await browser("curl/8.5.0")
    english = (await client.get("/account")).text
    assert "Firefox on Windows" in english
    assert "Unknown browser on unknown system" in english

    page = await client.get("/account", headers={"Accept-Language": PSEUDO})
    device = pseudo("%(browser)s on %(system)s")
    assert device % {"browser": "Firefox", "system": "Windows"} in page.text
    assert (
        device % {"browser": pseudo("Unknown browser"), "system": pseudo("unknown system")}
        in page.text
    )


async def test_version_deleted_message(
    browser: Browser, db_session: AsyncSession, photo: Photograph
) -> None:
    asset = _asset(photo, ImageKind.RESTORED)
    db_session.add_all([_asset(photo, ImageKind.ORIGINAL), asset])
    await db_session.commit()
    client = await browser()
    client.headers["Accept-Language"] = PSEUDO
    response = await post_form(client, f"/photos/{photo.id}/versions/{asset.id}/delete")
    assert response.status_code == 303
    page = await client.get(response.headers["location"])
    assert pseudo("Version deleted.") in page.text
