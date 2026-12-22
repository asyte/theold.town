"""Choosing a municipality for the photo list and transferring a draft between towns."""

import uuid

import pytest
import pyvips
from conftest import run_db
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
    switch = nav.get_by_role("button", name="Switch")
    photos = nav.get_by_role("link", name="Photos", exact=True)
    expect(photos).to_have_count(0)
    for width, name, title, other in [
        (1280, "Chester", "Station", "Market"),
        (320, "Lake City", "Market", "Station"),
    ]:
        page.set_viewport_size({"width": width, "height": 800})
        nav.get_by_role("combobox").select_option(label=name)
        switch.click()
        expect(page.locator("h1")).to_have_text(name)
        expect(photos).to_be_in_viewport()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        switch.press("Tab")
        expect(photos).to_be_focused()
        page.keyboard.press("Enter")
        expect(photos).to_have_attribute("aria-current", "page")
        expect(page.locator("h1")).to_have_text(f"Photos in {name}")
        expect(page.get_by_role("main")).to_contain_text(title)
        expect(page.get_by_role("main")).not_to_contain_text(other)
        page.get_by_role("link", name="Unlocated drafts").click()
        expect(page.get_by_label("Status", exact=True)).to_have_value("draft")
        expect(page.get_by_label("Location", exact=True)).to_have_value("no")
        page.get_by_role("link", name="Dashboard").click()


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
    switcher = page.locator("#municipality-switcher")
    expect(switcher.get_by_role("option", name="Dwight", exact=True)).to_have_count(1)
    switcher.select_option(label="Pontiac (pontiac-il)")
    page.get_by_role("button", name="Switch").click()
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
    destination = page.get_by_label("Photo municipality")
    expect(destination).to_have_value(str(michigan))
    destination.select_option(label="Pontiac (pontiac-il)")
    page.get_by_role("button", name="Save draft").last.click()
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    expect(destination).to_have_value(str(illinois))

    page.goto(live_server + "/activity")
    town_filter = page.locator("#filter-municipality")
    expect(town_filter.get_by_role("option")).to_have_text(
        ["All", "Pontiac (pontiac-il)", "Pontiac (pontiac-mi)"]
    )
    town_filter.select_option(label="Pontiac (pontiac-mi)")
    page.get_by_role("button", name="Filter", exact=True).click()
    expect(page.locator("tbody")).not_to_contain_text("Edited")
    expect(page.locator("tbody")).to_contain_text("Uploaded")
    expect(town_filter).to_have_value(str(michigan))
