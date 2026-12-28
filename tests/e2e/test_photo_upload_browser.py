"""A large scan goes over the wire unchanged, after a local warning."""

import hashlib
import re

import pyvips
from axe_playwright_python.sync_playwright import Axe
from conftest import PASSWORD, choose_municipality, run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, expect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.photo import ImageAsset, Photograph, PhotoStatus


def assert_preview_fits_phone(page: Page, selector: str, expected: str) -> None:
    viewport = page.viewport_size
    assert viewport is not None
    page.set_viewport_size({"width": 320, "height": 800})
    block = page.locator(selector)
    expect(block.locator("code")).to_be_visible()
    assert block.inner_text() == expected
    assert block.evaluate("el => el.scrollWidth <= el.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size(viewport)


def assert_sharing_confirmation(page: Page) -> None:
    statement = "I have the right to share this photo on The Old Town."
    explanation = (
        "This lets The Old Town display it and does not change who owns it or its license."
    )
    checkbox = page.get_by_role("checkbox", name=statement, exact=True)
    expect(checkbox).to_have_accessible_description(explanation)
    label = page.get_by_text(statement, exact=True)
    hint = page.get_by_text(explanation, exact=True)
    color = "el => getComputedStyle(el).color"
    font_size = "el => parseFloat(getComputedStyle(el).fontSize)"
    for width in (320, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        line, help_text = label.bounding_box(), hint.bounding_box()
        assert line and help_text
        assert abs(line["x"] - help_text["x"]) < 1
        gap = help_text["y"] - (line["y"] + line["height"])
        assert 0 <= gap <= 2
        assert hint.evaluate(font_size) < label.evaluate(font_size)
        assert help_text["x"] + help_text["width"] <= width
        assert hint.evaluate("el => el.scrollWidth <= el.clientWidth")
        line_height = label.evaluate("el => parseFloat(getComputedStyle(el).lineHeight)")
        assert (line["height"] > line_height + 1) == (width == 320)
        assert hint.evaluate(color) == page.locator("#image-hint").evaluate(color)
        assert hint.evaluate(color) != label.evaluate(color)

    page.get_by_role("button", name="Upload original").click()
    expect(checkbox).to_be_focused()
    assert checkbox.evaluate("el => el.validity.valueMissing")
    label.click()
    expect(checkbox).to_be_checked()


def test_upload(page: Page, live_server: str, admin_user: str, database_url: str) -> None:
    async def add(db: AsyncSession) -> None:
        await add_municipality(db, "pontiac")

    run_db(database_url, add)
    page.goto(live_server + "/photos")
    page.get_by_label("Email").fill(admin_user)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/photos")
    choose_municipality(page, "Pontiac")
    page.get_by_role("link", name="New photo").click()
    file = page.get_by_label("Original image")
    warning = page.locator("#resize-warning")
    scan = pyvips.Image.black(6000, 1000, bands=3)
    for suffix in ("png", "webp", "jpg", "tif"):
        data = scan.write_to_buffer("." + suffix)
        file.set_input_files(
            {"name": "scan." + suffix, "mimeType": "application/octet-stream", "buffer": data}
        )
        expect(warning).to_contain_text(
            "6000\u00d71000 px. It will be resized automatically to 2400 px"
        )
        if suffix != "tif":
            file.set_input_files([])
            expect(warning).to_be_empty()
    message = warning.inner_text()
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    assert_sharing_confirmation(page)
    page.get_by_role("button", name="Upload original").click()
    expect(page.get_by_role("heading", name="Draft photo")).to_be_visible(timeout=20000)
    expect(page.get_by_text(message)).to_be_visible()
    expect(page.get_by_text("Photo saved as a draft.")).to_be_visible()
    expect(page.get_by_role("img", name="Uploaded original")).to_have_js_property(
        "naturalWidth", 2400
    )

    async def check(db: AsyncSession) -> None:
        photo = (await db.scalars(select(Photograph))).one()
        assert photo.status == PhotoStatus.DRAFT
        asset = (await db.scalars(select(ImageAsset))).one()
        assert asset.checksum == hashlib.sha256(data).hexdigest()
        assert (asset.received_width, asset.stored_width) == (6000, 2400)

    run_db(database_url, check)
    url = page.url
    page.get_by_role("link", name="Replace image").click()
    page.get_by_role("button", name="Choose replacement").click()
    jpeg = pyvips.Image.black(1200, 800).jpegsave_buffer()
    page.get_by_label("Original image").set_input_files(
        {"name": "smaller.jpg", "mimeType": "image/jpeg", "buffer": jpeg}
    )
    expect(warning).to_be_empty()
    page.get_by_label("I have the right").check()
    page.get_by_role("button", name="Replace image").click()
    expect(page).to_have_url(url)
    expect(page.get_by_text("Image replaced.")).to_be_visible()
    expect(page.get_by_role("img", name="Uploaded original")).to_have_js_property(
        "naturalWidth", 1200
    )
    expect(page.get_by_role("link", name="Replace image")).to_be_visible()

    page.get_by_role("link", name="Edit photo").click()
    older = page.context.new_page()
    older.goto(page.url)
    older.locator("summary").filter(has_text="Permission").click()
    older.get_by_label("Permission documents").set_input_files(
        {"name": "old.txt", "mimeType": "text/plain", "buffer": b"Older letter"}
    )
    page.get_by_label("Title", exact=True).fill("The old station")
    records = "Old station and depot records from Pontiac, Illinois. " * 3
    word = "Station" * 20
    text = f"\n    {records}\n      {word}\n\nA **steam train** arrives."
    expected_block = f"{records}\n  {word}\n"
    page.get_by_label("Text", exact=True).fill(text)
    page.get_by_text("Live preview").click()
    expect(page.locator("#rendered-text strong")).to_have_text("steam train")
    assert_preview_fits_phone(page, "#rendered-text pre", expected_block)
    page.get_by_role("link", name="Date", exact=True).click()
    page.get_by_label("Date precision").select_option("range")
    page.get_by_label("Date or start").fill("1910")
    page.get_by_label("End of range").fill("1900")
    page.locator("summary").filter(has_text="Date").click()
    page.locator("summary").filter(has_text="Photographer and source").click()
    page.get_by_label("Archival source").select_option("new")
    page.get_by_label("Source name").fill("Station archive")
    page.locator("summary").filter(has_text="Permission").click()
    page.get_by_label("Basis", exact=True).select_option("permission_granted")
    expect(page.get_by_text("The owner said", exact=False)).to_be_visible()
    page.get_by_label("Permission documents").set_input_files(
        {"name": "letter.txt", "mimeType": "text/plain", "buffer": b"Granted"}
    )
    save = page.get_by_role("button", name="Apply document changes")
    save.click()
    expect(page.locator(".error-summary")).to_be_focused()
    expect(page.get_by_label("End of range")).to_be_visible()
    page.locator('.error-summary a[href="#date-end"]').click()
    expect(page.get_by_label("End of range")).to_be_focused()
    expect(page.locator("#date-end-error")).to_contain_text("on or after")
    expect(page.get_by_label("Text", exact=True)).to_have_value(text)
    page.get_by_label("End of range").fill("1920")
    save.click()
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    page.locator("summary").filter(has_text="Permission").click()
    expect(page.get_by_role("link", name="Download letter.txt")).to_be_visible()
    # Keep the old revision, but don't autosave its title before the first tab.
    older.get_by_label("Title", exact=True).fill("Unsaved station title")
    older.get_by_role("button", name="Apply document changes").click()
    expect(older.locator(".error-summary")).to_be_focused()
    expect(older.get_by_label("Title", exact=True)).to_have_value("Unsaved station title")
    expect(older.get_by_role("button", name="Apply document changes")).to_have_count(0)
    older.once("dialog", lambda dialog: dialog.accept())
    older.get_by_role("link", name="Open the latest draft").click()
    expect(older.get_by_label("Title", exact=True)).to_have_value("The old station")
    older.locator("summary").filter(has_text="Permission").click()
    expect(older.get_by_role("link", name="Download letter.txt")).to_be_visible()
    expect(older.get_by_role("link", name="Download old.txt")).to_have_count(0)
    older.close()
    expect(page.locator("#date-end")).to_have_value("1920")
    expect(page.get_by_label("Title", exact=True)).to_have_value("The old station")
    expect(page.get_by_label("Text", exact=True)).to_have_value(text)
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    page.set_viewport_size({"width": 375, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.get_by_role("link", name="Photos", exact=True).click()
    page.get_by_role("link", name="Unlocated drafts").click()
    expect(page.locator(".photo-statuses input:checked")).to_have_value("draft")
    expect(page.get_by_label("Location", exact=True)).to_have_value("no")
    station = page.get_by_role("link", name="The old station Draft")
    expect(station).to_be_visible()
    expect(station.locator("img")).to_have_js_property("naturalWidth", 320)
    date_sort = page.get_by_role("link", name=re.compile("^Date"))
    expect(date_sort).to_be_visible()
    date_sort.click()
    expect(page.locator(".sort-link[aria-current]")).to_contain_text("Date")
    expect(page.get_by_label("Location", exact=True)).to_have_value("no")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    station.click()
    page.get_by_role("link", name="Preview", exact=True).click()
    expect(page.get_by_text("Preview, not public")).to_be_visible()
    expect(page.locator("article strong")).to_have_text("steam train")
    assert_preview_fits_phone(page, "article pre", expected_block)
    expect(page.locator("article img")).to_have_js_property("naturalWidth", 1200)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
