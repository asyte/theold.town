"""Choosing a municipality for the photo list and transferring a draft between towns."""

import uuid

import pytest
import pyvips
from conftest import choose_municipality, run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in

from app.images.jobs import move_photo
from app.models.photo import Photograph

__all__ = ["signed_in"]


def test_dashboard_photo_navigation(signed_in: Page, database_url: str) -> None:
    async def add(db: AsyncSession) -> None:
        for subdomain, title in [("chester", "Station"), ("lake-city", "Market")]:
            town = await add_municipality(db, subdomain)
            db.add(Photograph(municipality_id=town.id, title=title))

    run_db(database_url, add)
    page = signed_in
    page.reload()
    nav = page.get_by_role("navigation", name="Municipality")
    menu = page.get_by_role("menu", name="Municipality")
    badge = page.locator(".site-brand__tag")
    municipalities = page.get_by_role("link", name="Municipalities", exact=True)
    expect(municipalities).to_be_visible()
    expect(badge).to_have_text("Admin")
    expect(page.locator(".site-header select")).to_have_count(0)
    brand = page.locator(".site-brand")
    brand.press("Tab")
    expect(badge).to_be_focused()
    badge.press("Enter")
    expect(menu).to_be_visible()
    expect(badge).to_be_hidden()
    expect(menu.get_by_role("menuitemradio", checked=True)).to_have_text("Admin")
    page.keyboard.press("ArrowDown")
    expect(menu.get_by_role("menuitemradio", name="Chester")).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(badge).to_be_focused()
    badge.click()
    page.locator("h1").click()
    expect(menu).to_be_hidden()
    expect(badge).to_have_text("Admin")
    photos = nav.get_by_role("link", name="Photos", exact=True)
    expect(photos).to_have_count(0)
    for width, name, title, other in [
        (1280, "Chester", "Station", "Market"),
        (320, "Lake City", "Market", "Station"),
    ]:
        page.set_viewport_size({"width": width, "height": 800})
        if width == 1280:
            badge.press("Space")
            page.keyboard.press("c")
            page.keyboard.press("Enter")
        else:
            choose_municipality(page, name)
        expect(page.locator("h1")).to_have_text(name)
        expect(badge).to_have_text(name)
        expect(municipalities).to_have_count(0)
        if width == 1280:
            logo, tag = brand.bounding_box(), badge.bounding_box()
            assert logo and tag
            assert 0 < tag["x"] - (logo["x"] + logo["width"]) <= 32
            assert logo["y"] <= tag["y"] < logo["y"] + logo["height"]
        expect(photos).to_be_in_viewport()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        badge.press("Enter")
        expect(menu.get_by_role("menuitemradio", checked=True)).to_be_focused()
        page.keyboard.press("Tab")
        expect(menu).to_be_hidden()
        expect(photos).to_be_focused()
        page.keyboard.press("Enter")
        expect(photos).to_have_attribute("aria-current", "page")
        expect(page.locator("h1")).to_have_text(f"Photos in {name}")
        expect(municipalities).to_have_count(0)
        expect(page.get_by_role("main")).to_contain_text(title)
        expect(page.get_by_role("main")).not_to_contain_text(other)
        page.get_by_role("link", name="Unlocated drafts").click()
        expect(page.locator(".photo-statuses input:checked")).to_have_value("draft")
        expect(page.get_by_label("Location", exact=True)).to_have_value("no")
        choose_municipality(page, "Admin")
        expect(page.locator("h1")).to_have_text("Dashboard")
        expect(badge).to_have_text("Admin")
        expect(municipalities).to_be_visible()
        expect(photos).to_have_count(0)
        page.reload()
        expect(badge).to_have_text("Admin")


def test_same_named_towns(
    signed_in: Page, live_server: str, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    illinois, michigan = uuid.uuid4(), uuid.uuid4()

    async def add(db: AsyncSession) -> None:
        for town_id, subdomain in [(illinois, "pontiac-il"), (michigan, "pontiac-mi")]:
            town = await add_municipality(db, subdomain, town_id)
            town.name = "Pontiac"
        await add_municipality(db, "dwight")

    run_db(database_url, add)
    monkeypatch.setattr(move_photo, "apply_async", lambda args: None)
    page = signed_in
    page.goto(live_server + "/photos")
    page.locator(".site-brand__tag").click()
    expect(page.get_by_role("menuitemradio", name="Dwight", exact=True)).to_have_count(1)
    page.get_by_role("menuitemradio", name="Pontiac (pontiac-il)").click()
    expect(page.locator(".site-brand__tag")).to_have_text("Pontiac (pontiac-il)")
    expect(page.get_by_role("heading", name="Photos in Pontiac (pontiac-il)")).to_be_visible()
    page.get_by_role("link", name="New photo").click()
    upload = page.get_by_label("Municipality for this photo")
    expect(upload).to_have_value(str(illinois))
    upload.select_option(label="Pontiac (pontiac-mi)")
    page.get_by_label("Original image").set_input_files(
        {
            "name": "station.jpg",
            "mimeType": "image/jpeg",
            "buffer": pyvips.Image.black(800, 400).jpegsave_buffer(),
        }
    )
    page.get_by_label("I have the right").check()
    page.get_by_role("button", name="Upload original").click()
    page.get_by_role("link", name="Edit photo").click()
    page.locator("summary").filter(has_text="Municipality").click()
    destination = page.get_by_label("Photo municipality")
    expect(destination).to_have_value(str(michigan))
    destination.select_option(label="Pontiac (pontiac-il)")
    page.get_by_role("button", name="Save draft").last.click()
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    expect(destination).to_have_value(str(illinois))

    page.goto(live_server + "/activity")
    town_filter = page.locator("#filter-municipality")
    expect(town_filter).to_have_count(0)
    expect(page.locator("tbody")).to_contain_text("Edited")
    expect(page.locator("tbody")).not_to_contain_text("Uploaded")
    page.locator("tbody a").first.click()
    expect(page.get_by_role("heading", name="Changes")).to_be_visible()
    choose_municipality(page, "Pontiac (pontiac-mi)")
    expect(page).to_have_url(live_server + "/activity")
    expect(page.locator("tbody")).not_to_contain_text("Edited")
    expect(page.locator("tbody")).to_contain_text("Uploaded")
    choose_municipality(page, "Dwight")
    expect(page.get_by_text("No entries match these filters.")).to_be_visible()
    choose_municipality(page, "Admin")
    page.get_by_role("link", name="Activity log").click()
    expect(page.locator("tbody")).to_contain_text("Edited")
    expect(page.locator("tbody")).to_contain_text("Uploaded")
    expect(town_filter.get_by_role("option")).to_have_text(
        ["All", "Pontiac (pontiac-il)", "Pontiac (pontiac-mi)"]
    )
    town_filter.select_option(label="Pontiac (pontiac-mi)")
    page.get_by_role("button", name="Filter", exact=True).click()
    expect(page.locator("tbody")).not_to_contain_text("Edited")
    expect(page.locator("tbody")).to_contain_text("Uploaded")
    expect(town_filter).to_have_value(str(michigan))
