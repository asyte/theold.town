"""The public municipality home on a phone and a wider screen."""

from axe_playwright_python.sync_playwright import Axe
from conftest import run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, expect
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import utc_now
from app.models.municipality import MunicipalityStatus


def test_public_map_shell(page: Page, live_server: str, database_url: str) -> None:
    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "pontiac")
        town.state_or_region = "Michigan"
        town.description = "Explore the history of Pontiac, Michigan."
        town.status = MunicipalityStatus.PUBLISHED
        town.published_at = utc_now()

    run_db(database_url, add)
    site = live_server.replace("admin.localhost", "pontiac.localhost") + "/"
    axe = Axe()
    for width in (320, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        response = page.goto(site)
        assert response and response.status == 200
        expect(page.locator("html")).to_have_attribute("lang", "en")
        expect(page.get_by_role("banner")).to_contain_text("Pontiac")
        expect(page.get_by_role("heading", level=1)).to_have_text("Pontiac")
        expect(page.get_by_text("Explore the history of Pontiac, Michigan.")).to_be_visible()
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
