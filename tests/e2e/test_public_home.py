"""The public municipality home on a phone and a wider screen."""

from pathlib import Path

import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import run_db
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from playwright.sync_api import Page, Route, expect
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import utc_now
from app.models.municipality import MunicipalityStatus, TilesStatus
from app.tiles.basemap import PMTILES_TYPE

CDN = "https://cdn.example.org"
ARCHIVE = CDN + "/media/pontiac/tiles/active.pmtiles"
FIXTURE = Path(__file__).resolve().parents[1] / "data" / "basemap-pontiac.pmtiles"


@pytest.fixture(scope="module")
def e2e_settings(e2e_settings: Settings) -> Settings:
    return e2e_settings.model_copy(update={"cdn_base_url": CDN + "/media"})


@pytest.fixture(scope="module")
def site(live_server: str, database_url: str) -> str:
    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "pontiac")
        town.state_or_region = "Illinois"
        town.description = "Explore the history of Pontiac, Illinois."
        town.default_center = WKTElement("POINT(-88.625 40.88)", srid=4326)
        town.default_zoom = 12
        town.tile_areas = WKTElement(
            "MULTIPOLYGON(((-88.66 40.85,-88.59 40.85,-88.59 40.91,-88.66 40.85)))", srid=4326
        )
        town.tiles_path = "tiles/active.pmtiles"
        town.tiles_status = TilesStatus.RUNNING  # Keep serving the previous build.
        town.status = MunicipalityStatus.PUBLISHED
        town.published_at = utc_now()

    run_db(database_url, add)
    return live_server.replace("admin.localhost", "pontiac.localhost") + "/"


def test_public_map(page: Page, site: str) -> None:
    archive = FIXTURE.read_bytes()
    requested: list[str] = []

    def serve_range(route: Route) -> None:
        start, end = map(int, route.request.headers["range"].removeprefix("bytes=").split("-"))
        end = min(end, len(archive) - 1)
        route.fulfill(
            status=206,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Content-Range": f"bytes {start}-{end}/{len(archive)}",
            },
            content_type=PMTILES_TYPE,
            body=archive[start : end + 1],
        )

    page.route(ARCHIVE, serve_range)
    page.on("request", lambda request: requested.append(request.url))
    page.emulate_media(reduced_motion="reduce")
    page.add_init_script(
        "document.addEventListener('map:ready', e => window.townMap = e.detail.map, true)"
    )
    axe = Axe()
    for width in (320, 1280):
        requested.clear()
        page.set_viewport_size({"width": width, "height": 800})
        response = page.goto(site)
        assert response and response.status == 200
        policy = response.headers["content-security-policy"].split("; ")
        assert f"connect-src 'self' {CDN}" in policy
        assert "script-src 'self'" in policy and "style-src 'self'" in policy
        element = page.locator("[data-map]")
        expect(element).to_have_attribute("data-tiles", ARCHIVE)
        expect(element).to_have_attribute("data-map-ready", "true", timeout=30_000)
        assert element.get_attribute("data-map-error") is None
        assert page.evaluate(
            "[...townMap.getCenter().toArray(), townMap.getZoom()]"
        ) == pytest.approx([-88.625, 40.88, 12])
        assert page.evaluate("townMap.queryRenderedFeatures().length") > 0
        assert requested.count(ARCHIVE) > 1
        assert all(
            url.startswith(site) or url == ARCHIVE for url in requested if url.startswith("http")
        )
        expect(page.locator(".maplibregl-ctrl-attrib")).to_contain_text("OpenStreetMap")
        expect(page.locator(".map-fallback")).to_be_hidden()
        expect(page.locator("html")).to_have_attribute("lang", "en")
        expect(page.get_by_role("banner")).to_contain_text("Pontiac")
        expect(page.get_by_role("heading", level=1)).to_have_text("Pontiac")
        expect(page.get_by_text("Explore the history of Pontiac, Illinois.")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        area = page.get_by_role("region", name="Photo map").bounding_box()
        panel = page.locator(".photo-panel").bounding_box()
        assert area and panel and area["height"] >= 288
        if width == 320:
            assert area["y"] + area["height"] <= panel["y"]
        else:
            assert area["x"] + area["width"] <= panel["x"]
        results = axe.run(page)
        assert results.violations_count == 0, results.generate_report()
        for name, target in [("Search", "#search"), ("Map", "#map")]:
            page.get_by_role("link", name=name, exact=True).click()
            expect(page.locator(target)).to_be_focused()
        assert not page.context.cookies()

    page.get_by_role("button", name="Zoom in").click()
    assert page.evaluate("townMap.getZoom() === 13 && !townMap.isMoving()")
    page.get_by_role("button", name="Zoom out").click()
    page.locator("canvas").press("ArrowRight")
    assert page.evaluate("townMap.getCenter().lng > -88.625 && !townMap.isMoving()")
    page.evaluate("townMap.jumpTo({center: [0, 0], zoom: 20})")
    assert page.evaluate("[...townMap.getCenter().toArray(), townMap.getZoom()]") == pytest.approx(
        [-88.09, 40.35, 15]
    )
    assert page.evaluate("townMap.setZoom(0).getZoom()") == 9


def test_without_webgl(page: Page, site: str) -> None:
    page.add_init_script("""
        const getContext = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function(type, ...args) {
            return type.includes("webgl") ? null : getContext.call(this, type, ...args);
        };
    """)
    page.goto(site)
    expect(page.locator("[data-map]")).to_be_hidden()
    expect(page.get_by_text("The interactive map is unavailable.")).to_be_visible()
    page.get_by_role("link", name="View the photo list").click()
    expect(page).to_have_url(site + "photos")
    expect(page.get_by_role("heading", name="Photo list")).to_be_visible()
    expect(page.locator('script[src*="map.js"]')).to_have_count(0)
