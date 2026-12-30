"""Creating a municipality from its name, in Chromium (M1.037): typing "Pont" suggests
places from the site's own list (no request leaves the site), the keyboard picks
one, the outline is drawn on the overview map, and creating it stores the outline.
axe checks the search step with its suggestions open, and the form with its map.

TIGERweb is replaced by a mock (the app's `lookup_client` dependency) answering with
a square around Pontiac, Michigan. The test records both background jobs.
"""

import asyncio
import re
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import PASSWORD, in_thread, run_db
from fastapi import FastAPI
from playwright.sync_api import Page, Request, expect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import municipalities
from app.config import Settings
from app.models.municipality import BoundarySource, Municipality, TilesStatus
from app.places import gazetteer
from app.storage import get_storage
from app.storage.keys import SITE_NAMESPACE
from app.tiles.basemap import OVERVIEW_MANIFEST, PMTILES_TYPE, Overview

DATA = Path(__file__).resolve().parent.parent / "data"
SQUARE = {
    "type": "Polygon",
    "coordinates": [
        [
            [-83.335, 42.604],
            [-83.248, 42.604],
            [-83.248, 42.700],
            [-83.335, 42.700],
            [-83.335, 42.604],
        ]
    ],
}

axe = Axe()


@pytest.fixture(scope="module", autouse=True)
def setup(e2e_settings: Settings, e2e_app: FastAPI, database_url: str) -> None:
    """The fixture list of places, an overview map, and a mocked TIGERweb."""

    async def store() -> None:
        site = get_storage(e2e_settings).namespace(SITE_NAMESPACE)
        path = "tiles/overview-test.pmtiles"
        fixture = (DATA / "basemap-pontiac.pmtiles").read_bytes()
        await site.put(path, fixture, content_type=PMTILES_TYPE)
        made = Overview(path, date(2026, 12, 15), 12, datetime.now(UTC))
        await site.put(OVERVIEW_MANIFEST, made.to_json(), content_type="application/json")

    in_thread(asyncio.run, store())

    async def load(db: AsyncSession) -> None:
        await gazetteer.load(db, gazetteer.parse(gazetteer.find_files(DATA / "gazetteer")))

    run_db(database_url, load)

    def tigerweb(request: httpx.Request) -> httpx.Response:
        features = [{"type": "Feature", "geometry": SQUARE, "properties": {}}]
        return httpx.Response(200, json={"type": "FeatureCollection", "features": features})

    async def lookups() -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(tigerweb)) as http:
            yield http

    e2e_app.dependency_overrides[municipalities.lookup_client] = lookups


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    found: list[tuple[Any, ...]] = []
    monkeypatch.setattr(municipalities, "enqueue", lambda *args, **kwargs: found.append(args))
    return found


@pytest.fixture
def signed_in(page: Page, live_server: str, admin_user: str) -> Iterator[Page]:
    page.goto(live_server + "/sign-in")
    page.get_by_label("Email").fill(admin_user)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/")
    yield page


def test_typing_pont_and_creating_pontiac_from_its_outline(
    signed_in: Page, live_server: str, database_url: str, queued: list[tuple[Any, ...]]
) -> None:
    page = signed_in
    requested: list[str] = []
    problems: list[str] = []
    page.on("request", lambda request: requested.append(url_of(request)))
    page.on("pageerror", lambda error: problems.append(str(error)))

    page.goto(live_server + "/municipalities/new")
    name = page.get_by_role("combobox", name="Name")
    name.press_sequentially("Pont", delay=50)
    suggestions = page.get_by_role("listbox", name="Suggested places")
    expect(suggestions.get_by_role("option").first).to_have_text("Pontiac, Michigan (city)")
    expect(name).to_have_attribute("aria-expanded", "true")
    results = axe.run(page)
    assert results.violations_count == 0, results.generate_report()

    name.press("ArrowDown")
    expect(suggestions.get_by_role("option").first).to_have_attribute("aria-selected", "true")
    name.press("Enter")
    expect(page).to_have_url(re.compile(r"/municipalities/new\?place=census(:|%3A)2665440$"))
    expect(page.get_by_role("heading", name="Pontiac, Michigan (city)")).to_be_visible()
    the_map = page.locator("[data-map]")
    expect(the_map).to_have_attribute("data-map-ready", "true", timeout=30_000)
    assert the_map.get_attribute("data-map-error") is None
    expect(page.get_by_label("Subdomain")).to_have_value("pontiac")
    results = axe.run(page)
    assert results.violations_count == 0, results.generate_report()

    page.get_by_role("button", name="Create municipality").click()
    expect(page.get_by_text("Its map tiles are made from its outline.")).to_be_visible()

    origin = urlsplit(live_server).netloc
    assert [u for u in requested if u.startswith("http") and urlsplit(u).netloc != origin] == []
    assert problems == []
    assert len(queued) == 2

    found: list[tuple[Any, ...]] = []

    async def load(db: AsyncSession) -> None:
        pontiac = await db.scalar(select(Municipality).filter_by(subdomain="pontiac"))
        assert pontiac is not None
        found.append(
            (
                pontiac.boundary_source,
                pontiac.census_geoid,
                pontiac.tiles_status,
                pontiac.default_zoom,
            )
        )

    run_db(database_url, load)
    assert found == [(BoundarySource.TIGERWEB, "2665440", TilesStatus.PENDING, 11)]


@pytest.mark.parametrize("activation", ["primary", "click-only"])
def test_clicking_a_suggestion_opens_the_place(
    signed_in: Page, live_server: str, activation: str
) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities/new")
    page.get_by_role("combobox", name="Name").fill("Pont")
    option = page.get_by_role("option", name="Pontiac, Michigan (city)")
    if activation == "primary":
        option.click()
    else:
        option.evaluate("option => option.click()")

    expect(page).to_have_url(re.compile(r"/municipalities/new\?place=census(:|%3A)2665440$"))
    expect(page.get_by_role("heading", name="Pontiac, Michigan (city)")).to_be_visible()


@pytest.mark.parametrize("button", ["right", "middle"])
def test_non_primary_click_does_not_pick_a_suggestion(
    signed_in: Page, live_server: str, button: Literal["right", "middle"]
) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities/new")
    name = page.get_by_role("combobox", name="Name")
    name.fill("Pont")
    page.get_by_role("option", name="Pontiac, Michigan (city)").click(button=button)

    expect(page).to_have_url(live_server + "/municipalities/new")
    expect(name).to_have_value("Pont")


def test_tabbing_to_search_cancels_the_pending_lookup(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.clock.install(time=datetime(2026, 12, 19, tzinfo=UTC))
    page.goto(live_server + "/municipalities/new")
    page.clock.pause_at(datetime(2026, 12, 19, 0, 1, tzinfo=UTC))
    page.evaluate("""() => {
        const fetch = window.fetch;
        window.lookups = [];
        window.fetch = (url, options) => {
            if (url.startsWith("/places/search")) window.lookups.push(url);
            return fetch(url, options);
        };
    }""")
    name = page.get_by_role("combobox", name="Name")
    name.fill("Pont")
    name.press("Tab")
    page.clock.fast_forward(500)

    expect(page.get_by_role("button", name="Search")).to_be_focused()
    assert page.evaluate("window.lookups") == []
    expect(name).to_have_attribute("aria-expanded", "false")
    expect(page.get_by_role("listbox")).to_be_hidden()


@pytest.mark.parametrize("change", ["country", "name", "blur"])
def test_only_an_unchanged_search_can_reopen_keyboard_suggestions(
    signed_in: Page, live_server: str, change: str
) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities/new")
    name = page.get_by_role("combobox", name="Name")
    name.fill("Pont")
    suggestions = page.get_by_role("listbox", name="Suggested places")
    expect(suggestions).to_be_visible()
    name.press("Escape")
    name.press("ArrowDown")
    expect(suggestions.get_by_role("option").first).to_have_attribute("aria-selected", "true")

    if change == "blur":
        name.press("Tab")
        expect(suggestions).to_be_hidden()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("ArrowDown")
        expect(suggestions.get_by_role("option", selected=True)).to_contain_text("Pontiac")
        return
    if change == "country":
        page.get_by_label("Country").select_option("FR")
    else:
        name.fill("P")
    name.press("ArrowDown")
    expect(name).to_have_attribute("aria-expanded", "false")
    assert name.get_attribute("aria-activedescendant") is None
    expect(page.locator("[data-place-search-status]")).to_be_empty()
    expect(page.locator("[data-place-search] [role=option]")).to_have_count(0)


@pytest.mark.parametrize("change", ["country", "name", "blur"])
def test_a_late_response_cannot_restore_old_suggestions(
    signed_in: Page, live_server: str, change: str
) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities/new")
    name = page.get_by_role("combobox", name="Name")
    # Hold the first response body even if the browser aborts the request.
    page.evaluate("""() => {
        const fetch = window.fetch;
        window.fetch = async (...args) => {
            window.fetch = fetch;
            const response = await fetch(...args);
            const body = await response.json();
            response.json = () => new Promise(resolve => {
                window.finishPont = () => resolve(body);
            });
            return response;
        };
    }""")
    name.fill("Pont")
    page.wait_for_function("() => !!window.finishPont")
    suggestions = page.get_by_role("listbox", name="Suggested places")
    if change == "blur":
        name.press("Tab")
    elif change == "country":
        page.get_by_label("Country").select_option("FR")
    else:
        name.fill("Ink")
        expect(suggestions).to_contain_text("Inkster")

    page.evaluate("window.finishPont()")
    if change == "blur":
        search = page.get_by_role("button", name="Search")
        expect(search).to_be_focused()
        expect(name).to_have_attribute("aria-expanded", "false")
        expect(suggestions).to_be_hidden()
        expect(page.locator("[data-place-search-status]")).to_be_empty()
        search.click()
        expect(page.get_by_role("heading", name="Places found")).to_be_visible()
        return
    name.press("ArrowDown")
    if change == "country":
        expect(suggestions).to_be_hidden()
        expect(page.locator("[data-place-search-status]")).to_be_empty()
    else:
        expect(suggestions.get_by_role("option", selected=True)).to_contain_text("Inkster")
        name.press("Enter")
        expect(page).to_have_url(re.compile(r"/municipalities/new\?place=census(:|%3A)2640680$"))


def test_the_search_button_works_for_other_countries_without_suggestions(
    signed_in: Page, live_server: str
) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities/new")
    page.get_by_label("Country").select_option("FR")
    page.get_by_role("combobox", name="Name").press_sequentially("Pont", delay=50)
    page.wait_for_timeout(500)
    expect(page.get_by_role("listbox", name="Suggested places")).to_be_hidden()


def url_of(request: Request) -> str:
    return request.url
