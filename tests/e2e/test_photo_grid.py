"""Browse and filter photographs of every publication status in one grid."""

import pyvips
from axe_playwright_python.sync_playwright import Axe
from conftest import choose_municipality, run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, expect
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in
from test_photo import _asset

from app.config import Settings
from app.db import utc_now
from app.models.photo import ImageKind, Photograph, PhotoStatus
from app.storage import get_storage

__all__ = ["signed_in"]


def test_photo_grid(
    signed_in: Page, live_server: str, database_url: str, e2e_settings: Settings
) -> None:
    examples = {
        PhotoStatus.DRAFT: ("Station", "Draft"),
        PhotoStatus.PUBLISHED: ("Market", "Published"),
        PhotoStatus.UNPUBLISHED: ("Depot", "Unpublished"),
        PhotoStatus.ARCHIVED: ("Mill", "Archived"),
        PhotoStatus.HIDDEN_BY_CLAIM: ("Bridge", "Hidden by a copyright claim"),
    }

    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "pontiac")
        files = get_storage(e2e_settings).namespace(town.storage_key)
        for status, (title, _) in examples.items():
            photo = Photograph(municipality_id=town.id, title=title, status=status)
            if status == PhotoStatus.PUBLISHED:
                photo.published_at = utc_now()
            db.add(photo)
            await db.flush()
            asset = _asset(photo, ImageKind.ORIGINAL)
            db.add(asset)
            image = pyvips.Image.black(320, 200)
            if status == PhotoStatus.UNPUBLISHED:
                image = image.invert()
            data = image.webpsave_buffer()
            await files.put(asset.thumbnail_key, data, content_type="image/webp")
            await files.put(asset.storage_key, data, content_type="image/webp")
        db.add(Photograph(municipality_id=town.id))

    run_db(database_url, add)
    page = signed_in
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(live_server + "/photos")
    choose_municipality(page, "Pontiac")
    grid = page.locator(".photo-grid")
    links = grid.get_by_role("link")
    expect(links).to_have_count(3)
    expect(grid.locator('[data-status="archived"], [data-status="hidden_by_claim"]')).to_have_count(
        0
    )
    trigger = page.get_by_role("button", name="Filter", exact=True)
    panel = page.get_by_role("dialog", name="Filter photos")
    all_statuses = panel.get_by_role("checkbox", name="All")
    apply = panel.get_by_role("button", name="Apply Filters")
    trigger.click()
    for status, (_, label) in examples.items():
        enabled = status not in (PhotoStatus.ARCHIVED, PhotoStatus.HIDDEN_BY_CLAIM)
        expect(panel.get_by_role("checkbox", name=label, exact=True)).to_be_checked(checked=enabled)
    all_statuses.check()
    apply.click()
    expect(links).to_have_count(len(PhotoStatus))
    assert not grid.inner_text().strip()
    colors = {}
    for status, (title, label) in examples.items():
        tile = grid.get_by_role("link", name=f"{title} {label}", exact=True)
        expect(tile.locator("img")).to_have_js_property("naturalWidth", 320)
        expect(tile).to_have_css("border-style", "solid")
        colors[status] = tile.evaluate("el => getComputedStyle(el).borderColor")
        tile.hover()
        caption = tile.locator(".photo-tile__label")
        expect(caption).to_be_visible()
        expect(caption).to_contain_text(label)
    assert len(set(colors.values())) == len(PhotoStatus)
    missing = grid.get_by_role("img", name="Untitled photo Draft")
    expect(missing).to_be_visible()
    expect(missing.locator("img")).to_have_count(0)
    assert "missing-photo.svg" in missing.evaluate("el => getComputedStyle(el).backgroundImage")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()

    def columns() -> int:
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        return grid.evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length")

    assert columns() >= 4
    count = page.locator('p[role="status"]')
    sort = page.get_by_role("navigation", name="Sort photos")

    assert sort.bounding_box()["x"] > trigger.bounding_box()["x"]
    for link in sort.get_by_role("link").all():
        assert abs(link.bounding_box()["y"] - trigger.bounding_box()["y"]) < 2
    assert count.bounding_box()["y"] >= sort.bounding_box()["y"] + sort.bounding_box()["height"]
    page.set_viewport_size({"width": 320, "height": 640})
    assert columns() == 2
    assert count.bounding_box()["y"] >= sort.bounding_box()["y"] + sort.bounding_box()["height"]
    trigger.click()
    expect(all_statuses).to_be_checked()
    all_statuses.uncheck()
    apply.click()
    expect(count).to_have_text("4 photos")
    expect(links).to_have_count(3)
    trigger.click()
    all_statuses.check()
    all_statuses.uncheck()
    for status, (title, label) in examples.items():
        checkbox = panel.get_by_role("checkbox", name=label, exact=True)
        checkbox.check()
        apply.click()
        expect(links).to_have_accessible_name(f"{title} {label}")
        expect(count).to_have_text("2 photos" if status == PhotoStatus.DRAFT else "1 photo")
        assert columns() == 2
        trigger.click()
        checkbox.uncheck()
    all_statuses.check()
    apply.click()
    expect(links).to_have_count(len(PhotoStatus))

    async def unpublish(db: AsyncSession) -> None:
        await db.execute(
            update(Photograph)
            .where(Photograph.title == "Market")
            .values(status=PhotoStatus.UNPUBLISHED)
        )

    run_db(database_url, unpublish)
    # A failed thumbnail still has a working link to the photo.
    bridge = grid.get_by_role("link", name="Bridge Hidden by a copyright claim")
    path = bridge.get_attribute("href")
    assert path
    page.route(live_server + path + "/thumbnail", lambda route: route.abort())
    page.reload()
    market = grid.get_by_role("link", name="Market Unpublished")
    expect(market).to_have_css("border-color", colors[PhotoStatus.UNPUBLISHED])
    missing.focus()
    expect(missing.locator(".photo-tile__label")).to_be_visible()
    page.get_by_role("link", name="Title").click()
    page.get_by_role("link", name="AR-ready").press("Tab")
    expect(bridge).to_be_focused()
    expect(bridge.locator("img")).to_have_js_property("complete", True)
    expect(bridge.locator("img")).to_have_js_property("naturalWidth", 0)
    assert "missing-photo.svg" in bridge.evaluate("el => getComputedStyle(el).backgroundImage")
    expect(bridge.locator(".photo-tile__label")).to_be_visible()
    expect(bridge).to_have_css("outline-style", "solid")
    page.keyboard.press("Enter")
    expect(page).to_have_url(live_server + path)
    expect(page.get_by_role("heading", name="Bridge")).to_be_visible()
