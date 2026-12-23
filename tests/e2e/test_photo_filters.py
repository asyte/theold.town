"""Apply photo filters together, keeping the list unchanged until submission."""

import re
from urllib.parse import parse_qs, parse_qsl, urlsplit

import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import choose_municipality, run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in

from app.admin import photo_list
from app.models.photo import Photograph, PhotoStatus

__all__ = ["signed_in"]


def test_photo_filters(
    signed_in: Page, live_server: str, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "pontiac")
        for title in ["Station A", "Station B", "Station C", "Market"]:
            db.add(Photograph(municipality_id=town.id, title=title))
        db.add(Photograph(municipality_id=town.id, title="Station D", alt_text="A train"))
        db.add(Photograph(municipality_id=town.id, title="Station E", status=PhotoStatus.ARCHIVED))

    run_db(database_url, add)
    monkeypatch.setattr(photo_list, "PAGE_SIZE", 2)
    page = signed_in
    url = live_server + "/photos"
    page.goto(url + "?sort=title&dir=desc&page=2")
    choose_municipality(page, "Pontiac")
    trigger = page.get_by_role("button", name="Filter", exact=True)
    panel = page.get_by_role("dialog", name="Filter photos")
    search = panel.get_by_label("Title or address")
    all_statuses = panel.get_by_role("checkbox", name="All")
    draft = panel.get_by_role("checkbox", name="Draft")
    apply = panel.get_by_role("button", name="Apply Filters")
    titles = page.locator(".photo-tile__label span")
    count = page.locator('p[role="status"]')
    pages = page.get_by_role("navigation", name="Pages")
    expect(panel).to_be_hidden()
    expect(titles).to_have_text(["Station B", "Station A"])
    original = page.url
    trigger.press("Enter")
    expect(search).to_be_focused()
    search.fill("Market")
    search.press("Tab")
    expect(all_statuses).to_be_focused()
    group = panel.get_by_role("group", name="Filter photos by status")
    location = panel.get_by_label("Location")
    right_edge = group.bounding_box()["x"] + group.bounding_box()["width"]
    assert location.bounding_box()["x"] >= right_edge
    assert apply.bounding_box()["x"] >= right_edge
    expect(all_statuses).to_have_js_property("indeterminate", True)
    all_statuses.check()
    search.press("Escape")
    expect(panel).to_be_hidden()
    expect(trigger).to_be_focused()
    expect(page).to_have_url(original)
    expect(count).to_have_text("5 photos")
    expect(titles).to_have_text(["Station B", "Station A"])

    trigger.click()
    expect(search).to_have_value("")
    expect(all_statuses).to_have_js_property("indeterminate", True)
    all_statuses.check()
    all_statuses.uncheck()
    draft.check()
    search.fill("Station")
    choices = {
        "Location": "no",
        "Has colorized version": "no",
        "Missing requirement": "alt_text",
    }
    for label, value in choices.items():
        panel.get_by_label(label).select_option(value)
    apply.click()
    expect(panel).to_be_hidden()
    expect(count).to_have_text("3 photos")
    expect(pages).to_contain_text("Page 1 of 2")
    expect(titles).to_have_text(["Station C", "Station B"])
    expect(page.locator(".sort-link[aria-current]")).to_have_accessible_name(
        re.compile("Title.*descending.*sort ascending")
    )
    filters = {
        "q": "Station",
        "status": "draft",
        "located": "no",
        "colorized": "no",
        "missing": "alt_text",
    }
    assert dict(parse_qsl(urlsplit(page.url).query)) == {**filters, "sort": "title", "dir": "desc"}

    page.set_viewport_size({"width": 320, "height": 480})
    trigger.click()
    expect(search).to_have_value("Station")
    expect(draft).to_be_checked()
    expect(panel.locator("input:checked")).to_have_count(1)
    for label, value in choices.items():
        expect(panel.get_by_label(label)).to_have_value(value)
    assert location.bounding_box()["y"] > group.bounding_box()["y"] + group.bounding_box()["height"]
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    search.fill("Market")
    panel.get_by_role("button", name="Cancel").click()
    expect(trigger).to_be_focused()
    page.get_by_role("link", name="Title").click()
    expect(titles).to_have_text(["Station A", "Station B"])
    pages.get_by_role("link", name="Next").click()
    expect(pages).to_contain_text("Page 2 of 2")
    expect(titles).to_have_text(["Station C"])
    assert dict(parse_qsl(urlsplit(page.url).query)) == {
        **filters,
        "sort": "title",
        "dir": "asc",
        "page": "2",
    }

    trigger.click()
    panel.get_by_role("checkbox", name="Archived").check()
    apply.click()
    expect(count).to_have_text("4 photos")
    expect(pages).to_contain_text("Page 1 of 2")
    expect(titles).to_have_text(["Station A", "Station B"])
    pages.get_by_role("link", name="Next").click()
    expect(titles).to_have_text(["Station C", "Station E"])
    assert parse_qs(urlsplit(page.url).query)["status"] == ["draft", "archived"]
    page.get_by_role("link", name="Title").click()
    expect(titles).to_have_text(["Station E", "Station C"])
    trigger.click()
    expect(draft).to_be_checked()
    expect(panel.get_by_role("checkbox", name="Archived")).to_be_checked()
    draft.uncheck()
    apply.click()
    expect(titles).to_have_text(["Station E"])
    trigger.click()
    all_statuses.check()
    apply.click()
    expect(count).to_have_text("4 photos")

    trigger.click()
    expect(all_statuses).to_be_checked()
    expect(search).to_have_value("Station")
    search.fill("No such place")
    apply.click()
    expect(count).to_have_text("0 photos")
    expect(page.get_by_text("No photos match these filters.")).to_be_visible()
    expect(pages).to_be_hidden()
    page.get_by_role("link", name="Clear filters").click()
    expect(page).to_have_url(url)
    expect(count).to_have_text("5 photos")
