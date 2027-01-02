"""The public municipality home on a phone and a wider screen."""

from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
import pyvips
from axe_playwright_python.sync_playwright import Axe
from conftest import assert_centered_label, run_db
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from playwright.sync_api import Browser, Page, Route, expect
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import utc_now
from app.models.geocoding import AddressPoint
from app.models.municipality import MunicipalityStatus, TilesStatus
from app.models.photo import (
    DatePrecision,
    GeographicLocation,
    ImageAsset,
    ImageKind,
    Photograph,
    PhotoStatus,
    SubjectStatus,
)
from app.tiles.basemap import PMTILES_TYPE

CDN = "https://cdn.example.org"
ARCHIVE = CDN + "/media/pontiac/tiles/active.pmtiles"
FIXTURE = Path(__file__).resolve().parents[1] / "data" / "basemap-pontiac.pmtiles"
STATION = uuid4()
THUMBNAIL = CDN + "/media/pontiac/web/station.webp"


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
        db.add(
            AddressPoint(
                municipality_id=town.id,
                osm_type="node",
                osm_id=100,
                house_number="100",
                street="N Saginaw St",
                location=WKTElement("POINT(-88.617 40.88)", srid=4326),
            )
        )
        station = Photograph(
            id=STATION,
            title="Station <west>",
            text="View from 100 N Saginaw St",
            slug="station",
            date_start=date(1910, 1, 1),
            date_end=date(1929, 12, 31),
            date_precision=DatePrecision.DECADE,
            date_is_estimate=True,
            subject_status=SubjectStatus.ALTERED,
        )
        for photo, longitude in [
            (station, -88.625),
            (Photograph(), -88.620),
            (Photograph(title="Mill", subject_status=SubjectStatus.STANDING), -88.642),
            (Photograph(title="Mill yard", subject_status=SubjectStatus.GONE), -88.642),
            (Photograph(title="Mill gate"), -88.642),
        ]:
            photo.municipality_id = town.id
            photo.status = PhotoStatus.PUBLISHED
            photo.published_at = utc_now()
            db.add(photo)
            await db.flush()
            location = GeographicLocation(
                photograph_id=photo.id, subject=WKTElement(f"POINT({longitude} 40.88)", srid=4326)
            )
            if photo is station:
                location.camera = WKTElement("POINT(-88.624 40.881)", srid=4326)
                location.bearing = 0
            db.add(location)
        # Seed an already generated public copy without queueing the image job.
        await db.execute(
            insert(ImageAsset).values(
                photograph_id=STATION,
                kind=ImageKind.ORIGINAL,
                storage_key="originals/station.webp",
                checksum="a" * 64,
                received_width=320,
                received_height=200,
                stored_width=320,
                stored_height=200,
                file_size=512,
                mime_type="image/webp",
                derivative_keys={"thumb": "web/station.webp"},
            )
        )

    run_db(database_url, add)
    return live_server.replace("admin.localhost", "pontiac.localhost") + "/"


@pytest.fixture
def map_page(page: Page) -> Page:
    archive = FIXTURE.read_bytes()
    thumbnail = pyvips.Image.black(320, 200).webpsave_buffer()
    page.route(THUMBNAIL, lambda route: route.fulfill(content_type="image/webp", body=thumbnail))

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
    page.emulate_media(reduced_motion="reduce")
    page.add_init_script(
        "document.addEventListener('map:ready', e => window.townMap = e.detail.map, true)"
    )
    return page


def test_public_map(map_page: Page, site: str) -> None:
    page = map_page
    requested: list[str] = []
    page.on("request", lambda request: requested.append(request.url))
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
            url.startswith(site) or url in (ARCHIVE, THUMBNAIL)
            for url in requested
            if url.startswith("http")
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
        assert_centered_label(page.get_by_role("button", name="Search"))
        assert_centered_label(page.get_by_role("button", name="Apply dates"))
        assert_centered_label(page.locator(".decades a").first)
        if width == 320:
            assert_centered_label(page.get_by_role("button", name="Show list"))
            assert area["y"] + area["height"] <= panel["y"]
        else:
            assert area["x"] + area["width"] <= panel["x"]
        results = axe.run(page)
        assert results.violations_count == 0, results.generate_report()
        expect(page.get_by_role("searchbox", name="Address or photo")).to_be_visible()
        page.get_by_role("link", name="Map", exact=True).click()
        expect(page.locator("#map")).to_be_focused()
        assert not page.context.cookies()

    page.get_by_role("button", name="Zoom in", exact=True).click()
    assert page.evaluate("townMap.getZoom() === 13 && !townMap.isMoving()")
    page.get_by_role("button", name="Zoom out").click()
    page.locator("canvas").press("ArrowRight")
    assert page.evaluate("townMap.getCenter().lng > -88.625 && !townMap.isMoving()")
    page.evaluate("townMap.jumpTo({center: [0, 0], zoom: 20})")
    assert page.evaluate("[...townMap.getCenter().toArray(), townMap.getZoom()]") == pytest.approx(
        [-88.09, 40.35, 15]
    )
    assert page.evaluate("townMap.setZoom(0).getZoom()") == 9
    page.evaluate("document.documentElement.style.zoom = 2")
    assert_centered_label(page.get_by_role("button", name="Apply dates"))
    assert_centered_label(page.locator(".decades a").first)


@pytest.mark.parametrize("width", [320, 1280])
def test_photo_markers(map_page: Page, site: str, width: int) -> None:
    page = map_page
    page.set_viewport_size({"width": width, "height": 720})
    page.goto(site)
    cluster = page.get_by_role("button", name="Zoom in on 2 photos")
    expect(cluster).to_have_text("2", timeout=30_000)
    assert_centered_label(cluster)
    cluster.click()
    station = page.get_by_role("button", name="Station <west> (AR-ready)")
    expect(station).to_be_visible()
    assert page.evaluate("townMap.getZoom()") > 12
    assert station.evaluate("""button => {
        const pin = button.getBoundingClientRect();
        const canvas = townMap.getCanvas().getBoundingClientRect();
        const subject = townMap.project([-88.625, 40.88]);
        return [pin.left + pin.width/2 - canvas.left - subject.x,
                pin.top + pin.height/2 - canvas.top - subject.y];
    }""") == pytest.approx([0, 0], abs=1)
    station.click()
    popup = page.get_by_role("dialog", name="Station <west>")
    link = popup.get_by_role("link", name="Station <west>")
    expect(link).to_have_attribute("href", f"/photos/{STATION}-station")
    expect(popup.get_by_text("About 1910s\u20131920s")).to_be_visible()
    expect(popup.locator("img")).to_have_js_property("naturalWidth", 320)
    expect(popup.get_by_text("Still standing, much altered")).to_be_visible()
    assert_centered_label(popup.get_by_role("button", name="Close photo"))
    expect(popup.locator(".photo-popup__next")).to_be_hidden()
    assert popup.evaluate("""el => {
        const card = el.getBoundingClientRect();
        const map = el.parentElement.getBoundingClientRect();
        return card.left >= map.left && card.right <= map.right
            && card.top >= map.top && card.bottom <= map.bottom;
    }""")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    popup.get_by_role("button", name="Close photo").click()
    expect(station).to_be_focused()

    # Tab from the map canvas to the other marker, in either tile order.
    untitled = page.get_by_role("button", name="Untitled photo")
    page.locator("canvas").focus()
    for _ in range(3):
        page.keyboard.press("Tab")
        if untitled.evaluate("el => el === document.activeElement"):
            break
    expect(untitled).to_be_focused()
    page.keyboard.press("Enter")
    card = page.get_by_role("dialog", name="Untitled photo")
    expect(card.get_by_role("link")).to_be_focused()
    expect(card.get_by_text("Date unknown")).to_be_visible()
    expect(card.get_by_role("link")).to_have_accessible_name("Untitled photo Date unknown")
    expect(card.locator("img")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(card).to_be_hidden()
    expect(untitled).to_be_focused()

    # Switching markers directly should also change the return target.
    station.click()
    untitled.click()
    expect(card.get_by_role("link")).to_be_focused()
    page.keyboard.press("Escape")
    expect(untitled).to_be_focused()
    page.evaluate("townMap.setZoom(12)")
    expect(cluster).to_be_visible()
    expect(station).to_have_count(0)


def test_coincident_markers(map_page: Page, site: str) -> None:
    page = map_page
    page.goto(site)
    page.get_by_role("button", name="Zoom in on 3 photos").press("Space")
    group = page.get_by_role("button", name="Browse 3 photos")
    expect(group).to_be_visible()
    assert page.evaluate("townMap.getZoom()") == 15
    group.press("Enter")
    popup = page.get_by_role("dialog")
    assert_centered_label(popup.get_by_role("button", name="Next photo"))
    labels = {"Mill": "Still standing", "Mill yard": "No longer standing", "Mill gate": ""}
    titles = set()
    for _ in range(3):
        title = popup.locator("#popup-title").inner_text()
        titles.add(title)
        expect(popup.get_by_role("link")).to_have_accessible_name(
            f"{title} Date unknown {labels[title]}".strip()
        )
        popup.get_by_role("button", name="Next photo").click()
    assert titles == set(labels)
    page.keyboard.press("Escape")
    expect(group).to_be_focused()


def test_subject_status_in_both_lists(map_page: Page, site: str) -> None:
    map_page.set_viewport_size({"width": 1280, "height": 800})
    for url in (site, site + "photos"):
        map_page.goto(url)
        listing = map_page.locator(".photo-list")
        for name in (
            "Station <west> About 1910s\u20131920s Still standing, much altered",
            "Mill Date unknown Still standing",
            "Mill yard Date unknown No longer standing",
            "Mill gate Date unknown",
        ):
            expect(listing.get_by_role("link", name=name, exact=True)).to_be_visible(timeout=30_000)


def test_photos_in_view(map_page: Page, site: str) -> None:
    page = map_page
    page.set_viewport_size({"width": 1280, "height": 800})
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(site)
    panel = page.get_by_role("region", name="Photos in view")
    links = panel.get_by_role("link")
    expect(links).to_have_count(5, timeout=30_000)
    assert requests.count(site + "photos.geojson") == 1
    expect(page.get_by_role("link", name="All photos")).to_have_attribute("href", "/photos")
    station = panel.get_by_role("link", name="Station <west> About 1910s\u20131920s")
    expect(station).to_have_attribute("href", f"/photos/{STATION}-station")
    expect(station.locator("img")).to_have_js_property("naturalWidth", 320)
    station.focus()
    page.evaluate("townMap.setZoom(15)")
    expect(links).to_have_count(2)
    expect(station).to_be_focused()
    expect(panel.get_by_role("link", name="Untitled photo Date unknown")).to_be_visible()
    page.evaluate("townMap.panTo([-88.642, 40.88])")
    expect(links).to_have_count(3)
    expect(station).to_have_count(0)
    assert set(panel.locator("strong").all_text_contents()) == {"Mill", "Mill gate", "Mill yard"}
    page.evaluate("townMap.panTo([-88.66, 40.88])")
    expect(links).to_have_count(0)
    expect(panel.get_by_text("No photos in this area.", exact=False)).to_be_visible()
    expect(panel.get_by_role("status")).to_have_text("(0)")


def test_address_search_and_history(map_page: Page, site: str) -> None:
    page = map_page
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(site + "photos")
    field = page.get_by_role("searchbox", name="Address or photo")
    address = "100 N Saginaw St"
    field.fill(address)
    page.get_by_role("button", name="Search").click()
    shared = site + "search?q=100+N+Saginaw+St"
    expect(page).to_have_url(shared)
    results = page.get_by_role("region", name="Search results")
    expect(results.get_by_role("heading")).to_have_text(
        [f"Near {address}", f"Photos mentioning “{address}”"]
    )
    titles = ["Untitled photo", "Station <west>"]
    expect(results.locator("strong")).to_have_text([*titles, titles[1]])
    expect(results.get_by_role("link", name="Station <west>").last).to_have_attribute(
        "href", f"/photos/{STATION}-station"
    )
    panel = page.get_by_role("region", name="Photos in view")
    expect(panel.locator("mark")).to_have_text(titles, timeout=30_000)
    # The centre includes the house east of both subjects, with no third marker.
    assert page.evaluate("townMap.getCenter().lng") == pytest.approx(-88.621, abs=0.00001)
    assert page.evaluate("townMap.getZoom()") > 12
    assert page.evaluate("townMap.getBounds().contains([-88.617, 40.88])")
    expect(page.locator(".maplibregl-marker")).to_have_count(2)
    report = Axe().run(page)
    assert report.violations_count == 0, report.generate_report()

    field.fill("zeppelin")
    field.press("Enter")
    expect(results).to_contain_text("No photos found. Check the spelling")
    page.go_back()
    expect(page).to_have_url(shared)
    expect(field).to_have_value(address)
    expect(panel.locator("mark")).to_have_text(titles, timeout=30_000)
    page.goto(site)
    page.goto(shared)
    expect(field).to_have_value(address)
    expect(results.locator("strong")).to_have_text([*titles, titles[1]])
    expect(panel.locator("mark")).to_have_text(titles, timeout=30_000)
    results.get_by_role("link", name="Clear search").click()
    expect(page).to_have_url(site)
    expect(field).to_have_value("")


def test_phone_title_search(map_page: Page, site: str) -> None:
    page = map_page
    page.set_viewport_size({"width": 320, "height": 720})
    page.goto(site + "policies/privacy")
    field = page.get_by_role("searchbox")
    field.fill("Mill gate")
    field.press("Enter")
    results = page.get_by_role("region", name="Search results")
    expect(results.get_by_role("heading")).to_have_text("Photos mentioning “Mill gate”")
    expect(results.locator("strong").first).to_have_text("Mill gate")
    page.get_by_role("button", name="Show list").click()
    assert page.evaluate("townMap.getCenter().lng") == pytest.approx(-88.642)
    expect(page.locator("#photos-in-view mark").first).to_have_text("Mill gate")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_reversed_years_without_javascript(browser: Browser, site: str) -> None:
    with browser.new_context(java_script_enabled=False) as context:
        page = context.new_page()
        page.route(THUMBNAIL, lambda route: route.abort())
        page.goto(site + "photos")
        start = page.get_by_label("From year")
        end = page.get_by_label("To year")
        undated = page.get_by_role("checkbox", name="Include undated photos")
        apply = page.get_by_role("button", name="Apply dates")
        start.fill("1930")
        end.fill("1920")
        undated.uncheck()
        with page.expect_response(lambda r: r.request.is_navigation_request()) as response:
            apply.click()
        assert response.value.status == 422
        message = "The start year must be the same as or earlier than the end year."
        expect(page.get_by_text(message)).to_be_visible()
        expect(start).to_have_value("1930")
        expect(end).to_have_value("1920")
        expect(end).to_have_accessible_description(message)
        expect(undated).not_to_be_checked()
        start.fill("1910")
        apply.click()
        expect(page.locator(".photo-list strong")).to_have_text("Station <west>")
        expect(page.get_by_text(message)).to_have_count(0)


def test_reversed_year_map_link(map_page: Page, site: str) -> None:
    page = map_page
    response = page.goto(site + "?from=1930&to=1920")
    assert response and response.status == 422
    end = page.get_by_label("To year")
    expect(end).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_role("alert")).to_be_visible()
    end.fill("1930")
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(end).not_to_have_attribute("aria-invalid", "true")
    page.get_by_role("button", name="Apply dates").click()
    expect(page).to_have_url(site + "?from=1930&to=1930")
    expect(page.locator("#photos-in-view [role=status]")).to_have_text("(4)", timeout=30_000)


def test_date_filter_history_and_list(map_page: Page, site: str) -> None:
    page = map_page
    page.goto(site)
    panel = page.get_by_role("region", name="Photos in view")
    rows = panel.get_by_role("link")
    expect(rows).to_have_count(5, timeout=30_000)
    checkbox = page.get_by_role("checkbox", name="Include undated photos (4)")
    expect(checkbox).to_be_checked()
    chip = page.get_by_role("link", name="1920s", exact=True)
    chip.click()
    decade = site + "?from=1920&to=1929"
    expect(page).to_have_url(decade)
    expect(chip).to_have_attribute("aria-current", "true")
    expect(rows).to_have_count(5, timeout=30_000)
    checkbox.uncheck()
    apply = page.get_by_role("button", name="Apply dates")
    apply.click()
    dated = decade + "&undated=0"
    expect(page).to_have_url(dated)
    expect(rows).to_have_count(1, timeout=30_000)
    expect(rows).to_contain_text("Station")
    expect(page.locator(".photo-marker")).to_have_count(1, timeout=30_000)
    expect(page.get_by_role("button", name="Station <west> (AR-ready)")).to_be_visible()
    page.go_back()
    expect(page).to_have_url(decade)
    expect(checkbox).to_be_checked()
    expect(rows).to_have_count(5, timeout=30_000)
    page.go_forward()
    expect(page).to_have_url(dated)
    expect(checkbox).not_to_be_checked()
    expect(rows).to_have_count(1, timeout=30_000)

    page.get_by_role("link", name="All photos").click()
    expect(page).to_have_url(site + "photos?from=1920&to=1929&undated=0")
    expect(page.locator(".photo-list strong")).to_have_text("Station <west>")
    start = page.get_by_label("From year")
    end = page.get_by_label("To year")
    expect(start).to_have_value("1920")
    expect(end).to_have_value("1929")
    start.fill("1930")
    apply.click()
    expect(end).to_be_focused()
    end.fill("")
    apply.click()
    expect(page).to_have_url(site + "photos?from=1930&undated=0")
    expect(page.get_by_text("No photos match these dates.")).to_be_visible()
    page.get_by_role("link", name="Map", exact=True).click()
    expect(page).to_have_url(site + "?from=1930&undated=0#map")
    expect(panel.get_by_role("status")).to_have_text("(0)", timeout=30_000)
    page.get_by_role("link", name="Clear dates").click()
    expect(page).to_have_url(site)
    expect(rows).to_have_count(5, timeout=30_000)


def test_phone_photo_toggle(map_page: Page, site: str) -> None:
    page = map_page
    page.set_viewport_size({"width": 320, "height": 720})
    page.goto(site)
    show_list = page.get_by_role("button", name="Show list")
    expect(show_list).to_be_visible(timeout=30_000)
    panel = page.get_by_role("region", name="Photos in view")
    expect(panel).to_be_hidden()
    page.evaluate("townMap.jumpTo({center: [-88.642, 40.88], zoom: 15})")
    show_list.press("Enter")
    expect(page.locator("canvas")).to_be_hidden()
    expect(panel.get_by_role("link")).to_have_count(3)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    page.get_by_role("button", name="Show map").press("Space")
    expect(page.locator("canvas")).to_be_visible()
    expect(panel).to_be_hidden()
    assert page.evaluate("townMap.getCenter().lng") == pytest.approx(-88.642)
    show_list.click()
    page.get_by_role("link", name="Map", exact=True).click()
    expect(page.locator("#map")).to_be_visible()
    expect(page.locator("#map")).to_be_focused()
    expect(page.locator("canvas")).to_be_visible()


def test_without_webgl(map_page: Page, site: str) -> None:
    page = map_page
    page.add_init_script("""
        const getContext = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function(type, ...args) {
            return type.includes("webgl") ? null : getContext.call(this, type, ...args);
        };
    """)
    page.goto(site)
    expect(page.locator("[data-map]")).to_be_hidden()
    expect(page.get_by_text("The interactive map is unavailable.")).to_be_visible()
    expect(page.get_by_role("button", name="Show list")).to_have_count(0)
    page.get_by_role("link", name="View the photo list").click()
    expect(page).to_have_url(site + "photos")
    expect(page.get_by_role("heading", name="Photo list")).to_be_visible()
    expect(page.locator('script[src*="map.js"]')).to_have_count(0)
    photos = page.locator(".photo-list").get_by_role("link")
    expect(photos).to_have_count(5)
    station = page.get_by_role("link", name="Station <west> About 1910s\u20131920s")
    expect(station).to_have_attribute("href", f"/photos/{STATION}-station")
    expect(station.locator("img")).to_have_js_property("naturalWidth", 320)
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
