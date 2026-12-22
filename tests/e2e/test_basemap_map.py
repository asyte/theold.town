"""The dashboard fits the selected municipality. Map settings draws the overview
until the municipality has tiles. Chromium checks the requests, Content Security
Policy and attribution, and axe checks accessibility.

The overview is the small test archive (tests/data/basemap-pontiac.pmtiles), whose
low zoom levels cover the whole world, stored as `refresh_overview` would.
"""

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import PASSWORD, in_thread, run_db
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from playwright.sync_api import ConsoleMessage, Page, Request, expect
from sqlalchemy import func, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.map_settings import map_path
from app.config import Settings
from app.models.municipality import BoundarySource
from app.storage import get_storage
from app.storage.base import IMMUTABLE
from app.storage.keys import SITE_NAMESPACE
from app.tiles.basemap import OVERVIEW_MANIFEST, PMTILES_TYPE, Overview

FIXTURE = Path(__file__).resolve().parent.parent / "data" / "basemap-pontiac.pmtiles"
EMPTY = uuid4()
PONTIAC = [
    [[[-88.66, 40.85], [-88.62, 40.85], [-88.62, 40.89], [-88.66, 40.85]]],
    [[[-88.60, 40.90], [-88.59, 40.90], [-88.59, 40.91], [-88.60, 40.90]]],
]
DWIGHT = [[[[-88.45, 41.08], [-88.41, 41.08], [-88.41, 41.09], [-88.45, 41.08]]]]
ISLANDS = [
    [[[179.90, 52.0], [179.94, 52.0], [179.94, 52.02], [179.90, 52.0]]],
    [[[-179.97, 52.0], [-179.92, 52.0], [-179.92, 52.02], [-179.97, 52.0]]],
]

axe = Axe()


@pytest.fixture(scope="module", autouse=True)
def municipalities(database_url: str, e2e_settings: Settings) -> None:
    async def add(db: AsyncSession) -> None:
        pontiac = await add_municipality(db, "pontiac")
        pontiac.boundary = func.ST_GeomFromGeoJSON(
            json.dumps({"type": "MultiPolygon", "coordinates": PONTIAC})
        )
        pontiac.boundary_source = BoundarySource.TIGERWEB
        pontiac.tile_areas = WKTElement("MULTIPOLYGON(((-89 40,-88 40,-88 42,-89 40)))", srid=4326)
        pontiac.tiles_path = "tiles/local.pmtiles"
        pontiac.default_center = WKTElement("POINT(-88.625 40.88)", srid=4326)
        pontiac.default_zoom = 14
        dwight = await add_municipality(db, "dwight")
        dwight.tile_areas = func.ST_GeomFromGeoJSON(
            json.dumps({"type": "MultiPolygon", "coordinates": DWIGHT})
        )
        islands = await add_municipality(db, "islands")
        islands.boundary = func.ST_GeomFromGeoJSON(
            json.dumps({"type": "MultiPolygon", "coordinates": ISLANDS})
        )
        islands.boundary_source = BoundarySource.TIGERWEB
        await add_municipality(db, "empty", EMPTY)

    run_db(database_url, add)

    async def store() -> None:
        local = get_storage(e2e_settings).namespace("pontiac")
        await local.put("tiles/local.pmtiles", FIXTURE.read_bytes(), content_type=PMTILES_TYPE)

    in_thread(asyncio.run, store())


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


def switch(page: Page, name: str) -> None:
    page.locator("#municipality-switcher").select_option(label=name)
    page.get_by_role("button", name="Switch", exact=True).click()


def assert_dashboard_heading(page: Page, name: str) -> None:
    expect(page.locator("h1")).to_have_text([name])
    main = page.get_by_role("main")
    expect(main).not_to_contain_text("Welcome,")
    expect(main).not_to_contain_text("A summary of photos, flags and alerts will appear here.")


def assert_fitted(page: Page, polygons: list[list[list[list[float]]]]) -> None:
    element = page.locator("[data-map]")
    expect(element).to_have_attribute("data-map-ready", "true", timeout=30_000)
    assert element.get_attribute("data-map-error") is None
    assert json.loads(element.get_attribute("data-outline") or "{}")["coordinates"] == polygons
    # Project the actual vertices into the live canvas. The tighter dimension
    # should leave just the requested padding, with both axes centred.
    margins = element.evaluate(
        """(element, polygons) => {
            const map = window.dashboardMap;
            const centre = map.getCenter().lng;
            const points = polygons.flat(2).map(([lng, lat]) => {
                const nearest = lng + 360 * Math.round((centre - lng) / 360);
                return map.project([nearest, lat]);
            });
            const xs = points.map(point => point.x), ys = points.map(point => point.y);
            return [Math.min(...xs), element.clientWidth - Math.max(...xs),
                    Math.min(...ys), element.clientHeight - Math.max(...ys)];
        }""",
        polygons,
    )
    left, right, top, bottom = margins
    assert left == pytest.approx(right, abs=2)
    assert top == pytest.approx(bottom, abs=2)
    assert min(margins) == pytest.approx(32, abs=2)


@pytest.mark.parametrize(("width", "overview"), [(1280, True), (360, False)])
def test_dashboard_fits_each_selection(
    page: Page,
    live_server: str,
    admin_user: str,
    database_url: str,
    e2e_settings: Settings,
    width: int,
    overview: bool,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    set_overview(e2e_settings, present=overview)
    sign_in(page, live_server, admin_user)
    page.add_init_script(
        "document.addEventListener('map:ready', e => window.dashboardMap = e.detail.map, true)"
    )
    switch(page, "Pontiac")
    assert_dashboard_heading(page, "Pontiac")
    assert_fitted(page, PONTIAC)
    expect(page.locator("[data-map]")).to_have_attribute(
        "data-tiles", "/media/pontiac/tiles/local.pmtiles"
    )
    switch(page, "Dwight")
    assert_dashboard_heading(page, "Dwight")
    assert_fitted(page, DWIGHT)
    tiles = page.locator("[data-map]").get_attribute("data-tiles")
    assert tiles == ("/media/_site/tiles/overview-test.pmtiles" if overview else None)
    page.reload()
    assert_dashboard_heading(page, "Dwight")
    assert_fitted(page, DWIGHT)
    switch(page, "Islands")
    assert_fitted(page, ISLANDS)
    assert page.evaluate("Math.abs(window.dashboardMap.getCenter().lng)") > 179
    switch(page, "Empty")
    assert_dashboard_heading(page, "Empty")
    expect(page.locator("[data-map]")).to_have_count(0)

    async def check_defaults(db: AsyncSession) -> None:
        result = await db.execute(
            text(
                "SELECT subdomain, ST_AsText(default_center), default_zoom FROM municipality "
                "WHERE subdomain IN ('pontiac', 'dwight') ORDER BY subdomain"
            )
        )
        assert result.all() == [("dwight", None, None), ("pontiac", "POINT(-88.625 40.88)", 14)]

    run_db(database_url, check_defaults)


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

    page.goto(live_server + map_path(EMPTY))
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
