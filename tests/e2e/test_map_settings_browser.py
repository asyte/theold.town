"""Drawing a tile area on a municipality's map settings page, in Chromium (M1.026):
the drawing tools load once the map has, a polygon drawn with the mouse fills the
form and its estimate, and saving stores it. axe checks the page with its tools.

The fixture basemap of Pontiac, Illinois, provides both the overview and the
source for generation. Once the archive is ready, the admin adds a description,
publishes Pontiac, opens its public site and takes it back to draft.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import PASSWORD, assert_centered_label, in_thread, run_db
from geoalchemy2 import WKTElement
from playwright.sync_api import Browser, Page, expect
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import map_settings
from app.config import Settings
from app.models.municipality import Municipality, TilesStatus
from app.storage import get_storage
from app.storage.keys import SITE_NAMESPACE
from app.tiles import municipality as tile_generation
from app.tiles.basemap import OVERVIEW_MANIFEST, PMTILES_TYPE, Build, Overview

DATA = Path(__file__).resolve().parent.parent / "data"
CENTRE = (-88.625, 40.88)  # downtown Pontiac, Illinois

axe = Axe()


@pytest.fixture(scope="module", autouse=True)
def setup(e2e_settings: Settings, database_url: str) -> None:
    """The fixture basemap as the overview map, and Pontiac with a default view but
    no tile areas yet."""

    async def store() -> None:
        site = get_storage(e2e_settings).namespace(SITE_NAMESPACE)
        path = "tiles/overview-test.pmtiles"
        fixture = (DATA / "basemap-pontiac.pmtiles").read_bytes()
        await site.put(path, fixture, content_type=PMTILES_TYPE)
        made = Overview(path, date(2026, 12, 15), 12, datetime.now(UTC))
        await site.put(OVERVIEW_MANIFEST, made.to_json(), content_type="application/json")

    in_thread(asyncio.run, store())

    async def add(db: AsyncSession) -> None:
        db.add(
            Municipality(
                name="Pontiac",
                country="US",
                subdomain="pontiac",
                languages=["en"],
                default_language="en",
                default_center=WKTElement(f"POINT({CENTRE[0]} {CENTRE[1]})", srid=4326),
                default_zoom=14,
            )
        )

    run_db(database_url, add)


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    found: list[tuple[Any, ...]] = []
    monkeypatch.setattr(map_settings, "enqueue", lambda *args, **kwargs: found.append(args))
    return found


@pytest.fixture
def signed_in(page: Page, live_server: str, admin_user: str) -> Iterator[Page]:
    page.goto(live_server + "/sign-in")
    page.get_by_label("Email").fill(admin_user)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/")
    yield page


def pontiac(database_url: str) -> dict[str, Any]:
    found: list[dict[str, Any]] = []

    async def load(db: AsyncSession) -> None:
        municipality = await db.scalar(select(Municipality).filter_by(subdomain="pontiac"))
        assert municipality is not None
        row = (
            await db.execute(
                text(
                    "SELECT id, ST_NumGeometries(tile_areas) AS parts, tiles_status,"
                    " ST_Contains(tile_areas, ST_SetSRID(ST_MakePoint(:x, :y), 4326)) AS"
                    " covers_centre FROM municipality WHERE id = :id"
                ),
                {"id": municipality.id, "x": CENTRE[0], "y": CENTRE[1]},
            )
        ).one()
        found.append(dict(row._mapping))

    run_db(database_url, load)
    return found[0]


def draw_square(page: Page) -> None:
    # A square around the centre of the map, corner by corner, closed on the first.
    draw = page.get_by_role("button", name="Draw an area")
    draw.click()
    expect(draw).to_have_attribute("aria-pressed", "true")
    # The whole map in the window, so focusing it on the first click scrolls nothing.
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.locator("[data-map]").scroll_into_view_if_needed()
    box = page.locator("[data-map] canvas").bounding_box()
    assert box is not None
    middle_x, middle_y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    corners = [(-80, -60), (80, -60), (80, 60), (-80, 60), (-80, -60)]
    for dx, dy in corners:
        # Moved there first, as a hand would: Terra Draw follows the pointer.
        page.mouse.move(middle_x + dx, middle_y + dy, steps=5)
        page.mouse.click(middle_x + dx, middle_y + dy)
        page.wait_for_timeout(300)


@pytest.mark.parametrize("javascript", [False, True], ids=["no-script", "terra-draw-fails"])
def test_map_settings_without_drawing_tools(
    browser: Browser, signed_in: Page, live_server: str, database_url: str, javascript: bool
) -> None:
    with browser.new_context(
        java_script_enabled=javascript,
        storage_state=signed_in.context.storage_state(),
        viewport={"width": 320, "height": 640},
    ) as context:
        page = context.new_page()
        if javascript:
            page.route("**/terra-draw-*/index.js*", lambda route: route.abort())
        page.goto(live_server + map_settings.map_path(pontiac(database_url)["id"]))
        if javascript:
            expect(page.locator("[data-map-settings]")).to_have_attribute(
                "data-draw-error", re.compile(".+"), timeout=30_000
            )
        expect(page.locator("[data-draw-tools]")).to_have_css("display", "none")
        page.get_by_text("The tile areas as GeoJSON").click()
        expect(page.locator("#tile-areas")).to_be_editable()


def test_drawing_after_invalid_geojson(
    signed_in: Page, live_server: str, database_url: str
) -> None:
    page = signed_in
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.goto(live_server + map_settings.map_path(pontiac(database_url)["id"]))
    expect(page.locator("[data-map-settings]")).to_have_attribute(
        "data-draw-ready", "true", timeout=30_000
    )
    page.get_by_text("The tile areas as GeoJSON").click()
    field = page.locator("#tile-areas")
    estimate = page.locator("[data-estimate]")
    malformed = '{"type":"Polygon","coordinates":[[-88,40],[-88,41],[-87,40],[-88,40]]}'
    field.fill(malformed)
    field.blur()
    expect(field).to_have_value(malformed)
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(field).to_have_attribute("aria-errormessage", "tile-areas-estimate")
    expect(estimate).to_contain_text("Correct the GeoJSON")

    draw_square(page)
    expect(field).to_have_value(re.compile(r'^\{"type":"MultiPolygon"'))
    drawn = json.loads(field.input_value())
    assert len(drawn["coordinates"]) == 1 and len(drawn["coordinates"][0][0]) == 5
    assert field.get_attribute("aria-invalid") is None
    expect(estimate).to_contain_text("MB of map tiles")

    # Even a partly readable paste must leave the square available for editing.
    other = json.loads(malformed)["coordinates"]
    for bad_ring in ([], [*other[:2], None, other[-1]], [[-88, "40"], *other[1:]]):
        pasted = json.dumps({"type": "MultiPolygon", "coordinates": [[other], [bad_ring]]})
        field.fill(pasted)
        field.blur()
        expect(field).to_have_value(pasted)
        expect(field).to_have_attribute("aria-invalid", "true")
    page.get_by_role("button", name="Change an area").click()
    page.locator("[data-map] canvas").click()
    page.get_by_role("button", name="Delete the selected area").click()
    expect(field).to_have_value("")
    assert field.get_attribute("aria-invalid") is None

    field.fill("{")
    field.blur()
    expect(field).to_have_attribute("aria-invalid", "true")
    field.fill(json.dumps({"type": "Polygon", "coordinates": [other]}))
    field.blur()
    assert field.get_attribute("aria-invalid") is None
    expect(estimate).to_contain_text("MB of map tiles")
    assert problems == []


def test_drawing_a_tile_area_and_saving_it(
    signed_in: Page,
    live_server: str,
    database_url: str,
    queued: list[tuple[Any, ...]],
    e2e_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    pmtiles: str,
) -> None:
    page = signed_in
    requested: list[str] = []
    problems: list[str] = []
    page.on("request", lambda request: requested.append(request.url))
    page.on("pageerror", lambda error: problems.append(str(error)))

    page.goto(live_server + "/municipalities")
    page.get_by_role("link", name="Pontiac").click()
    page.get_by_role("link", name="Map settings").click()
    expect(page.get_by_role("heading", name="Map settings of Pontiac")).to_be_visible()
    tools = page.locator("[data-map-settings]")
    expect(tools).to_have_attribute("data-draw-ready", "true", timeout=30_000)
    expect(page.locator("[data-draw-tools]")).to_have_css("display", "flex")
    assert page.locator("[data-map]").get_attribute("data-map-error") is None
    assert tools.get_attribute("data-draw-error") is None
    estimate = page.locator("[data-estimate]")
    expect(estimate).to_have_text("Draw a tile area to see how large its map tiles will be.")
    results = axe.run(page)
    assert results.violations_count == 0, results.generate_report()

    draw_square(page)

    field = page.locator("#tile-areas")
    expect(field).to_have_value(re.compile(r'^\{"type":"MultiPolygon"'))
    drawn = json.loads(field.input_value())
    assert len(drawn["coordinates"]) == 1 and len(drawn["coordinates"][0][0]) == 5
    expect(estimate).to_have_text(re.compile(r"^About \d+\.\d MB of map tiles, up to zoom 15\.$"))
    shown_estimate = estimate.inner_text()

    page.get_by_role("button", name="Save map settings").click()
    expect(page.get_by_text("Its map tiles are made again.")).to_be_visible()
    # The page's estimate and the server's agree.
    expect(page.locator("[data-estimate]")).to_have_text(shown_estimate)

    found = pontiac(database_url)
    assert (found["parts"], found["tiles_status"], found["covers_centre"]) == (
        1,
        TilesStatus.PENDING.value,
        True,
    )
    assert len(queued) == 2

    origin = urlsplit(live_server).netloc
    assert [u for u in requested if u.startswith("http") and urlsplit(u).netloc != origin] == []
    assert problems == []

    async def generate(db: AsyncSession) -> None:
        @asynccontextmanager
        async def session() -> AsyncIterator[AsyncSession]:
            yield db

        async def latest(*args: Any) -> Build:
            return Build(date(2026, 12, 15), str(DATA / "basemap-pontiac.pmtiles"))

        monkeypatch.setattr(tile_generation, "job_session", session)
        monkeypatch.setattr(tile_generation, "configured_build", latest)
        await tile_generation.generate_tiles(found["id"], e2e_settings)

    run_db(database_url, generate)
    page.reload()
    expect(page.get_by_text("Map tiles are ready.")).to_be_visible()
    generated_map = page.locator("[data-map]")
    expect(generated_map).to_have_attribute("data-map-ready", "true", timeout=30_000)
    expect(generated_map).to_have_attribute(
        "data-tiles", re.compile(r"/media/pontiac/tiles/basemap-")
    )
    assert any("/media/pontiac/tiles/basemap-" in url for url in requested)
    assert problems == []

    page.get_by_role("link", name="Back to Pontiac").click()
    publish = page.get_by_role("button", name="Publish the municipality")
    expect(publish).to_be_disabled()
    results = axe.run(page)
    assert results.violations_count == 0, results.generate_report()
    page.get_by_role("link", name="Add a description.").click()
    page.get_by_label("Description").fill("A town on Route 66.")
    page.get_by_role("button", name="Save changes").click()
    expect(publish).to_be_enabled()
    page_url = page.url
    publish.click()
    site = live_server.replace("admin.localhost", "pontiac.localhost") + "/"
    page.get_by_role("link", name=site).click()
    expect(page).to_have_url(site)
    expect(page.get_by_role("heading", name="Pontiac", exact=True)).to_be_visible()

    page.goto(page_url)
    page.get_by_role("link", name="Unpublish the municipality").click()
    page.get_by_role("button", name="Unpublish the municipality").click()
    expect(page.get_by_text("Status: Draft", exact=True)).to_be_visible()
    response = page.goto(site)
    assert response is not None and response.status == 404


def test_selecting_an_area_preserves_holes_and_precision(
    signed_in: Page, live_server: str, database_url: str, queued: list[tuple[Any, ...]]
) -> None:
    town_id = uuid4()
    # The map shows six decimals. The saved exterior has more, and excludes the centre.
    areas = (
        "MULTIPOLYGON(((-88.630000123 40.876,-88.62 40.876,-88.62 40.884,"
        "-88.630000123 40.884,-88.630000123 40.876),"
        "(-88.626 40.879,-88.626 40.881,-88.624 40.881,-88.624 40.879,-88.626 40.879)))"
    )

    async def add(db: AsyncSession) -> None:
        db.add(
            Municipality(
                id=town_id,
                name="Lake Town",
                country="US",
                subdomain="lake-town",
                languages=["en"],
                default_language="en",
                default_center=WKTElement(f"POINT({CENTRE[0]} {CENTRE[1]})", srid=4326),
                default_zoom=14,
                tile_areas=WKTElement(areas, srid=4326),
            )
        )

    run_db(database_url, add)
    page = signed_in
    page.goto(live_server + map_settings.map_path(town_id))
    expect(page.locator("[data-map-settings]")).to_have_attribute(
        "data-draw-ready", "true", timeout=30_000
    )
    field = page.locator("#tile-areas")
    original = field.input_value()
    assert len(json.loads(original)["coordinates"][0]) == 2
    page.get_by_role("button", name="Change an area").click()
    delete = page.get_by_role("button", name="Delete the selected area")
    canvas = page.locator("[data-map] canvas")
    box = canvas.bounding_box()
    assert box is not None
    x, y = box["width"] / 2, box["height"] / 2
    canvas.click(position={"x": x + 60, "y": y})
    expect(delete).to_be_enabled()
    assert field.input_value() == original
    canvas.click(position={"x": x + 180, "y": y})
    expect(delete).to_be_disabled()
    assert field.input_value() == original

    page.get_by_role("button", name="Save map settings").click()
    expect(page.get_by_text("Nothing was changed.")).to_be_visible()
    assert queued == []

    async def check_saved(db: AsyncSession) -> None:
        assert await db.scalar(
            text(
                "SELECT ST_OrderingEquals(tile_areas, ST_GeomFromText(:areas, 4326))"
                " FROM municipality WHERE id = :id"
            ),
            {"areas": areas, "id": town_id},
        )

    run_db(database_url, check_saved)

    # Pasted coordinates can also have more digits than the drawing. Only an
    # actual edit (here, deleting the area) should replace that text.
    expect(page.locator("[data-map-settings]")).to_have_attribute(
        "data-draw-ready", "true", timeout=30_000
    )
    page.get_by_text("The tile areas as GeoJSON").click()
    pasted = original.replace("-88.63", "-88.631234567")
    assert pasted != original
    field.fill(pasted)
    field.blur()
    page.get_by_role("button", name="Change an area").click()
    canvas.click(position={"x": x + 60, "y": y})
    expect(delete).to_be_enabled()
    assert field.input_value() == pasted
    delete.click()
    expect(delete).to_be_disabled()
    expect(field).to_have_value("")


def test_button_labels(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities")
    new = page.get_by_role("link", name="New municipality")
    for width in (1280, 320):
        page.set_viewport_size({"width": width, "height": 800})
        assert_centered_label(new)
        assert_centered_label(page.locator(".sign-out-form button"))

    # Simulate a longer translation on a phone.
    new.evaluate("a => a.textContent = 'Create a new municipality in this region'")
    page.evaluate("document.documentElement.dir = 'rtl'")
    assert_centered_label(page.locator("a.button"), lines=2)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.get_by_role("link", name="Pontiac").click()
    page.get_by_role("link", name="Map settings").click()
    expect(page.locator("[data-map-settings]")).to_have_attribute(
        "data-draw-ready", "true", timeout=30_000
    )
    draw = page.get_by_role("button", name="Draw an area")
    delete = page.locator("[data-delete]")
    expect(delete).to_be_disabled()
    assert_centered_label(delete)
    assert_centered_label(draw)
    draw.click()
    expect(draw).to_have_attribute("aria-pressed", "true")
    page.set_viewport_size({"width": 1280, "height": 800})
    for zoom in (1, 2):
        page.evaluate("zoom => document.documentElement.style.zoom = zoom", zoom)
        assert_centered_label(draw)
        assert_centered_label(page.get_by_role("button", name="Save map settings"))


def test_the_map_view_button_fills_in_the_view(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities")
    page.get_by_role("link", name="Pontiac").click()
    page.get_by_role("link", name="Map settings").click()
    expect(page.locator("[data-map-settings]")).to_have_attribute(
        "data-draw-ready", "true", timeout=30_000
    )
    page.get_by_label("Zoom (0 to 15)").fill("3")
    page.get_by_role("button", name="Use the map's view").click()
    expect(page.get_by_label("Zoom (0 to 15)")).to_have_value("14")
    expect(page.get_by_label("Latitude of the centre")).to_have_value("40.880000")
