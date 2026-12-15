"""The world overview map on the dashboard, in Chromium: it draws from the site's
own files only (no request leaves the site), the Content Security Policy blocks
nothing, the attribution is shown, and axe finds no problems.

The overview is the small test archive (tests/data/basemap-pontiac.pmtiles), whose
low zoom levels cover the whole world, stored as `refresh_overview` would.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import PASSWORD, in_thread
from playwright.sync_api import ConsoleMessage, Page, Request, expect

from app.config import Settings
from app.storage import get_storage
from app.storage.base import IMMUTABLE
from app.storage.keys import SITE_NAMESPACE
from app.tiles.basemap import OVERVIEW_MANIFEST, PMTILES_TYPE, Overview

FIXTURE = Path(__file__).resolve().parent.parent / "data" / "basemap-pontiac.pmtiles"

axe = Axe()


@pytest.fixture(scope="module", autouse=True)
def overview(e2e_settings: Settings) -> None:
    async def store() -> None:
        site = get_storage(e2e_settings).namespace(SITE_NAMESPACE)
        path = "tiles/overview-test.pmtiles"
        await site.put(
            path, FIXTURE.read_bytes(), content_type=PMTILES_TYPE, cache_control=IMMUTABLE
        )
        made = Overview(path, date(2026, 12, 15), 12, datetime.now(UTC))
        await site.put(OVERVIEW_MANIFEST, made.to_json(), content_type="application/json")

    in_thread(asyncio.run, store())


@pytest.fixture
def signed_in(page: Page, live_server: str, admin_user: str) -> Iterator[Page]:
    page.goto(live_server + "/sign-in")
    page.get_by_label("Email").fill(admin_user)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/")
    yield page


def test_the_overview_map_uses_only_the_sites_own_files(signed_in: Page, live_server: str) -> None:
    page = signed_in
    requested: list[str] = []
    problems: list[str] = []
    page.on("request", lambda request: requested.append(request_url(request)))
    page.on("console", lambda message: record_problem(message, problems))
    page.on("pageerror", lambda error: problems.append(str(error)))

    page.reload()
    the_map = page.locator("[data-map]")
    expect(the_map).to_have_attribute("data-map-ready", "true", timeout=30_000)
    assert the_map.get_attribute("data-map-error") is None
    page.wait_for_load_state("networkidle")

    origin = urlsplit(live_server).netloc
    elsewhere = [
        url for url in requested if url.startswith("http") and urlsplit(url).netloc != origin
    ]
    assert elsewhere == []
    assert any("/media/_site/tiles/overview-test.pmtiles" in url for url in requested)
    assert any("/static/map/fonts/" in url for url in requested)
    assert problems == []

    attribution = page.locator(".maplibregl-ctrl-attrib")
    expect(attribution).to_contain_text("OpenStreetMap")
    expect(page.get_by_role("button", name="Zoom in")).to_be_visible()

    results = axe.run(page)
    assert results.violations_count == 0, results.generate_report()


def request_url(request: Request) -> str:
    return request.url


def record_problem(message: ConsoleMessage, problems: list[str]) -> None:
    if message.type == "error":
        problems.append(message.text)
