"""Fix a blocked publication from its checklist and take the photo back down."""

import pytest
import pyvips
from axe_playwright_python.sync_playwright import Axe
from conftest import assert_centered_label, choose_municipality, run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in

from app.images.jobs import update_web_images

__all__ = ["signed_in"]


def test_publish(
    signed_in: Page, live_server: str, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def add(db: AsyncSession) -> None:
        await add_municipality(db, "pontiac")

    run_db(database_url, add)
    queued: list[str] = []
    monkeypatch.setattr(update_web_images, "apply_async", lambda args: queued.extend(args))
    page = signed_in
    page.goto(live_server + "/photos")
    choose_municipality(page, "Pontiac")
    page.get_by_role("link", name="New photo").click()
    page.get_by_label("Original image").set_input_files(
        {
            "name": "station.jpg",
            "mimeType": "image/jpeg",
            "buffer": pyvips.Image.black(800, 400).jpegsave_buffer(),
        }
    )
    page.get_by_label("I have the right").check()
    page.get_by_role("button", name="Upload original").click()
    publish = page.get_by_role("button", name="Publish photo", exact=True)
    publish.click()
    expect(page.locator(".error-summary")).to_be_focused()
    expect(page.locator(".error-summary li")).to_have_count(5)
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    page.get_by_role("link", name="Choose an archival source.").click()
    expect(page.get_by_label("Archival source")).to_be_focused()
    page.get_by_label("Alt text").fill("Passengers board a train.")
    page.get_by_label("Archival source").select_option("new")
    page.get_by_label("Source name").fill("Town library")
    page.locator("summary").filter(has_text="Rights and credit").click()
    page.get_by_label("Rights status").select_option("public_domain")
    page.locator("summary").filter(has_text="Permission").click()
    page.get_by_label("Basis", exact=True).select_option("public_domain")
    expect(page.locator("[data-unsaved]")).to_be_hidden()
    page.get_by_role("link", name="Place photo").click()
    page.get_by_label("Subject latitude").fill("42.64")
    page.get_by_label("Subject longitude").fill("-83.29")
    page.get_by_role("button", name="Save placement").first.click()
    expect(page.get_by_text("Placement saved.")).to_be_visible()
    page.get_by_role("link", name="Back to photo").click()
    page.set_viewport_size({"width": 375, "height": 800})
    page.get_by_role("link", name="Add colorization").click()
    page.get_by_label("Colorized", exact=True).set_input_files(
        {
            "name": "color.png",
            "mimeType": "image/png",
            "buffer": pyvips.Image.black(800, 400, bands=3).pngsave_buffer(),
        }
    )
    page.get_by_label("Version label").select_option("manual")
    page.get_by_label("Made by the project").check()
    expect(page.get_by_label("Rights status")).to_be_hidden()
    expect(page.get_by_label("Creative Commons license")).to_have_value("CC0")
    page.get_by_label("Tool or artist credit").fill("River & Rail")
    page.get_by_label("I have the right").check()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    page.get_by_role("button", name="Add version").click()
    expect(page.locator(".photo-version")).to_contain_text("River & Rail")
    expect(page.locator(".photo-version img")).to_have_js_property("naturalWidth", 320)
    publish.click()
    page.get_by_role("link", name="A named reviewer").click()
    expect(page.locator(".photo-comparison img")).to_have_count(2)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    page.get_by_role("button", name="Mark checked against original").click()
    expect(page.get_by_text("Version checked against the original.")).to_be_visible()
    publish.click()
    expect(page.get_by_text("Photo published.")).to_be_visible()
    assert len(set(queued)) == 2
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for width in (1280, 375):
        page.set_viewport_size({"width": width, "height": 800})
        assert_centered_label(page.get_by_role("link", name="Unpublish photo"))
        assert_centered_label(page.get_by_role("button", name="Regenerate web copies"))
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    page.get_by_role("link", name="Unpublish photo").click()
    assert_centered_label(page.locator(".button--danger"))
    page.get_by_role("button", name="Unpublish photo").click()
    expect(page.get_by_text("Photo unpublished.")).to_be_visible()
    assert len(queued) == 4 and set(queued[:2]) == set(queued[2:])
    page.get_by_role("link", name="Archive photo").click()
    page.get_by_role("button", name="Archive photo").click()
    expect(page.get_by_text("Photo archived.")).to_be_visible()
    expect(publish).to_have_count(0)
    page.get_by_role("link", name="Delete version").click()
    page.get_by_role("button", name="Delete version").click()
    expect(page.get_by_text("Version deleted.")).to_be_visible()
    expect(page.locator(".photo-version")).to_have_count(0)
