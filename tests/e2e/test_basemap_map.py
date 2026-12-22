"""The dashboard skips the overview. Map settings draws it from the site's own
files until the municipality has tiles. Chromium checks the requests, Content
Security Policy and attribution, and axe checks accessibility.

The overview is the small test archive (tests/data/basemap-pontiac.pmtiles), whose
low zoom levels cover the whole world, stored as `refresh_overview` would.
"""

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import PASSWORD, in_thread, run_db
from dbsupport import add_municipality
from playwright.sync_api import ConsoleMessage, Page, Request, expect
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.map_settings import map_path
from app.config import Settings
from app.storage import get_storage
from app.storage.base import IMMUTABLE
from app.storage.keys import SITE_NAMESPACE
from app.tiles.basemap import OVERVIEW_MANIFEST, PMTILES_TYPE, Overview

FIXTURE = Path(__file__).resolve().parent.parent / "data" / "basemap-pontiac.pmtiles"
PONTIAC = uuid4()

axe = Axe()


@pytest.fixture(scope="module", autouse=True)
def municipalities(database_url: str) -> None:
    # With two choices the shell leaves the selection empty on sign-in.
    async def add(db: AsyncSession) -> None:
        await add_municipality(db, "pontiac", PONTIAC)
        await add_municipality(db, "dwight")

    run_db(database_url, add)


def set_overview(e2e_settings: Settings, *, present: bool) -> None:
    async def store() -> None:
        site = get_storage(e2e_settings).namespace(SITE_NAMESPACE)
        if not present:
            await site.delete(OVERVIEW_MANIFEST)
            return
        path = "tiles/overview-test.pmtiles"
        await site.put(
            path, FIXTURE.read_bytes(), content_type=PMTILES_TYPE, cache_control=IMMUTABLE
        )
        made = Overview(path, date(2026, 12, 15), 12, datetime.now(UTC))
        await site.put(OVERVIEW_MANIFEST, made.to_json(), content_type="application/json")

    in_thread(asyncio.run, store())


def sign_in(page: Page, live_server: str, admin_user: str) -> None:
    page.goto(live_server + "/sign-in")
    page.get_by_label("Email").fill(admin_user)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/")


@pytest.mark.parametrize("present", [False, True], ids=["no-overview", "overview"])
def test_dashboard_makes_no_map_requests(
    page: Page, live_server: str, admin_user: str, e2e_settings: Settings, present: bool
) -> None:
    set_overview(e2e_settings, present=present)
    requested: list[str] = []
    page.on("request", lambda request: requested.append(request_url(request)))
    sign_in(page, live_server, admin_user)
    page.wait_for_load_state("networkidle")

    expect(page.locator("#municipality-switcher")).to_have_value("")
    expect(page.locator("[data-map]")).to_have_count(0)
    main = page.get_by_role("main")
    expect(main).not_to_contain_text("World map", ignore_case=True)
    expect(main).not_to_contain_text("theoldtown basemap overview")
    map_assets = ("/static/map/", "/js/map.js", "maplibre", "pmtiles", "/tiles/")
    assert [url for url in requested if any(asset in url for asset in map_assets)] == []


def test_the_overview_map_uses_only_the_sites_own_files(
    page: Page, live_server: str, admin_user: str, e2e_settings: Settings
) -> None:
    set_overview(e2e_settings, present=True)
    sign_in(page, live_server, admin_user)
    requested: list[str] = []
    problems: list[str] = []
    page.on("request", lambda request: requested.append(request_url(request)))
    page.on("console", lambda message: record_problem(message, problems))
    page.on("pageerror", lambda error: problems.append(str(error)))

    page.goto(live_server + map_path(PONTIAC))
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
