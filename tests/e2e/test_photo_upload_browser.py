"""A large scan goes over the wire unchanged, after a local warning."""

import hashlib

import pyvips
from axe_playwright_python.sync_playwright import Axe
from conftest import PASSWORD, run_db
from dbsupport import add_municipality
from playwright.sync_api import Page, expect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.photo import ImageAsset, Photograph, PhotoStatus


def test_upload(page: Page, live_server: str, admin_user: str, database_url: str) -> None:
    async def add(db: AsyncSession) -> None:
        await add_municipality(db, "pontiac")

    run_db(database_url, add)
    page.goto(live_server + "/photos")
    page.get_by_label("Email").fill(admin_user)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/photos")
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
    page.get_by_label("I have the right").check()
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
    expect(page.get_by_role("link", name="Replace image")).to_have_count(0)
