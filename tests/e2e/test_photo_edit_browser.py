"""Editing draft sections and uploading private permission documents."""

from uuid import uuid4

import pytest
import pyvips
from conftest import run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, Route, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in
from test_photo import _asset

from app.config import Settings
from app.models.photo import ImageKind, Photograph
from app.storage import get_storage

__all__ = ["signed_in"]


@pytest.fixture
def editor(signed_in: Page, live_server: str, database_url: str, e2e_settings: Settings) -> Page:
    photo_id = uuid4()

    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, f"town-{photo_id.hex[:8]}")
        photo = Photograph(id=photo_id, municipality_id=town.id)
        db.add(photo)
        await db.flush()
        asset = _asset(photo, ImageKind.ORIGINAL)
        db.add(asset)
        files = get_storage(e2e_settings).namespace(town.storage_key)
        data = pyvips.Image.black(320, 200).webpsave_buffer()
        await files.put(asset.storage_key, data, content_type="image/webp")

    run_db(database_url, add)
    signed_in.goto(f"{live_server}/photos/{photo_id}/edit")
    return signed_in


@pytest.mark.parametrize("width", [1280, 320])
def test_sections_keep_edits_preview_and_documents(editor: Page, width: int) -> None:
    page = editor
    page.set_viewport_size({"width": width, "height": 800})
    headings = page.locator(".photo-section > summary")
    expect(headings).to_have_text(
        [
            "Description and alt text",
            "Date",
            "Addresses",
            "Photographer and source",
            "Rights and credit",
            "Permission to show this photo Private",
            "Municipality",
        ]
    )
    expect(page.locator(".photo-section[open] > summary")).to_have_text(
        ["Description and alt text"]
    )
    description = headings.filter(has_text="Description")
    addresses = headings.filter(has_text="Addresses")
    permission = headings.filter(has_text="Permission")
    expect(permission).to_be_visible()
    text = page.get_by_label("Text", exact=True)
    text.fill("A **train** arrives.")
    page.get_by_text("Live preview").press("Enter")
    preview = page.locator("#rendered-text strong")
    expect(preview).to_have_text("train")
    addresses.press("Space")
    address = page.get_by_label("Historical address")
    address.fill("1 Depot Street")
    permission.press("Enter")
    documents = page.get_by_label("Permission documents")
    documents.set_input_files({"name": "grant.txt", "mimeType": "text/plain", "buffer": b"Grant"})
    expect(address).to_be_visible()
    expect(preview).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for heading in (description, addresses, permission):
        heading.press("Space")
    expect(page.locator(".photo-section[open]")).to_have_count(0)
    expect(page.get_by_role("img", name="Uploaded original")).to_have_js_property(
        "naturalWidth", 320
    )
    for heading in (description, addresses, permission):
        heading.press("Enter")
    expect(text).to_have_value("A **train** arrives.")
    expect(preview).to_be_visible()
    expect(preview).to_have_text("train")
    expect(address).to_have_value("1 Depot Street")
    assert documents.evaluate("input => input.files[0].name") == "grant.txt"
    addresses.press("Space")
    permission.press("Space")
    page.get_by_role("button", name="Save draft").last.click()
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    page.get_by_role("link", name="Back to photo").click()
    page.get_by_role("link", name="Edit photo").click()
    expect(text).to_have_value("A **train** arrives.")
    addresses.press("Enter")
    expect(address).to_have_value("1 Depot Street")
    permission.press("Enter")
    expect(page.get_by_role("link", name="Download grant.txt")).to_be_visible()


def test_errors_reveal_closed_sections(editor: Page) -> None:
    page = editor
    save = page.get_by_role("button", name="Save draft").last
    permission = page.locator("summary").filter(has_text="Permission")
    permission.press("Enter")
    documents = page.get_by_label("Permission documents")
    documents.set_input_files({"name": "empty.txt", "mimeType": "text/plain", "buffer": b""})
    permission.press("Enter")
    save.click()
    expect(documents).to_be_focused()
    documents.set_input_files([])

    rights = page.locator("summary").filter(has_text="Rights and credit")
    rights.press("Enter")
    page.get_by_label("Rights status").select_option("creative_commons")
    rights.press("Enter")
    save.click()
    expect(page.locator(".error-summary")).to_be_focused()
    license_field = page.get_by_label("Creative Commons license")
    expect(license_field).to_be_visible()
    rights.press("Enter")
    expect(license_field).to_be_hidden()
    page.get_by_role("link", name="Choose the Creative Commons license.").press("Enter")
    expect(license_field).to_be_focused()


def test_document_upload_locks_draft_and_allows_retry(editor: Page) -> None:
    page = editor
    title = page.get_by_label("Title", exact=True)
    title.fill("Before save")
    page.locator("summary").filter(has_text="Permission").click()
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
    page.get_by_role("link", name="Permission", exact=True).click()
    expect(page.get_by_role("link", name="Download letter.txt")).to_be_visible()
