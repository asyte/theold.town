"""Saving map settings opened in two Chromium tabs."""

import re
from typing import Any

from playwright.sync_api import Page, expect
from test_map_settings_browser import pontiac, queued, setup, signed_in

from app.admin.map_settings import map_path

__all__ = ["queued", "setup", "signed_in"]


def test_stale_zoom_cannot_restore_old_areas(
    signed_in: Page, live_server: str, database_url: str, queued: list[tuple[Any, ...]]
) -> None:
    page = signed_in
    page.goto(live_server + map_path(pontiac(database_url)["id"]))
    page.get_by_text("The tile areas as GeoJSON").click()
    field = page.locator("#tile-areas")
    field.fill(
        '{"type":"Polygon","coordinates":[[[-88.64,40.87],[-88.62,40.87],'
        "[-88.62,40.89],[-88.64,40.89],[-88.64,40.87]]]}"
    )
    save = page.get_by_role("button", name="Save map settings")
    save.click()
    expect(page.get_by_text("Its map tiles are made again.")).to_be_visible()
    older = page.context.new_page()
    older.goto(page.url)

    page.get_by_text("The tile areas as GeoJSON").click()
    original = field.input_value()
    field.fill(original.replace("-88.64", "-88.65"))
    save.click()
    expect(field).to_have_value(re.compile(r"-88\.65"))
    assert len(queued) == 2

    zoom = older.get_by_label("Zoom (0 to")
    zoom.fill("13")
    submit = older.get_by_role("button", name="Save map settings")
    with older.expect_response(lambda response: response.request.method == "POST") as result:
        submit.click()
    assert result.value.status == 409
    expect(older.locator(".error-summary")).to_be_focused()
    expect(zoom).to_have_value("13")
    expect(older.locator("#tile-areas")).to_have_value(original)
    expect(submit).to_have_count(0)
    older.get_by_role("link", name="Open the latest map settings").click()
    expect(zoom).to_have_value("14")
    expect(older.locator("#tile-areas")).to_have_value(re.compile(r"-88\.65"))
    zoom.fill("13")
    submit.click()
    expect(older.get_by_text("The map settings of Pontiac are saved.", exact=True)).to_be_visible()
    page.reload()
    expect(page.locator("#zoom")).to_have_value("13")
    expect(field).to_have_value(re.compile(r"-88\.65"))
    assert len(queued) == 2
