"""Saving a municipality profile opened in two Chromium tabs."""

from playwright.sync_api import Page, expect
from test_map_settings_browser import setup, signed_in

__all__ = ["setup", "signed_in"]


def test_stale_municipality_edit(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.goto(live_server + "/municipalities")
    page.get_by_role("link", name="Pontiac", exact=True).click()
    older = page.context.new_page()
    older.goto(page.url)

    page.get_by_label("Description").fill("Saved town history")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text("Your changes to Pontiac are saved.")).to_be_visible()

    older.get_by_label("State or region").fill("Illinois")
    with older.expect_response(lambda response: response.request.method == "POST") as save:
        older.get_by_role("button", name="Save changes").click()
    assert save.value.status == 409
    expect(older.locator(".error-summary")).to_be_focused()
    expect(older.get_by_label("State or region")).to_have_value("Illinois")
    expect(older.get_by_role("button", name="Save changes")).to_have_count(0)
    older.get_by_role("link", name="Open the latest profile").click()
    expect(older.get_by_label("Description")).to_have_value("Saved town history")
    expect(older.get_by_label("State or region")).to_be_empty()
    older.get_by_label("State or region").fill("Illinois")
    older.get_by_role("button", name="Save changes").click()
    expect(older.get_by_text("Your changes to Pontiac are saved.")).to_be_visible()
    page.reload()
    expect(page.get_by_label("Description")).to_have_value("Saved town history")
    expect(page.get_by_label("State or region")).to_have_value("Illinois")
