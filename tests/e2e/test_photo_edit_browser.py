"""A permission document upload must not discard edits made during the save."""

from uuid import uuid4

from conftest import run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, Route, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in

from app.models.photo import Photograph

__all__ = ["signed_in"]


def test_document_upload_locks_draft_and_allows_retry(
    signed_in: Page, live_server: str, database_url: str
) -> None:
    photo_id = uuid4()

    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "pontiac")
        db.add(Photograph(id=photo_id, municipality_id=town.id))

    run_db(database_url, add)
    page = signed_in
    page.goto(f"{live_server}/photos/{photo_id}/edit")
    title = page.get_by_label("Title", exact=True)
    title.fill("Before save")
    page.get_by_label("Permission documents").set_input_files(
        {"name": "letter.txt", "mimeType": "text/plain", "buffer": b"Granted"}
    )
    credit = page.get_by_label("Credit line")
    credit.evaluate("field => field.disabled = true")
    save = page.get_by_role("button", name="Save draft")
    enabled = page.locator(
        "#photo-edit :is(input:not([type=hidden]), textarea, select, button):enabled"
    )
    before = enabled.count()
    during: int | None = None

    def interrupt_upload(route: Route) -> None:
        # Hold the multipart POST while checking the live editor.
        nonlocal during
        during = enabled.count()
        route.abort()

    page.route(page.url, interrupt_upload, times=1)
    save.last.click()
    expect(page.locator("#save-error")).to_contain_text("Could not save the draft")
    assert during == 0
    expect(enabled).to_have_count(before)
    expect(credit).to_be_disabled()
    expect(title).to_have_value("Before save")
    title.fill("Revised station title")
    save.first.click()
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    expect(title).to_have_value("Revised station title")
    expect(page.get_by_role("link", name="Download letter.txt")).to_be_visible()
