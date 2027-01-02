"""Editing draft sections and uploading private permission documents."""

from uuid import UUID, uuid4

import pytest
import pyvips
from conftest import run_db
from dbsupport import add_municipality
from playwright.sync_api import Browser, Dialog, Page, Route, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in
from test_photo import _asset

from app.config import Settings
from app.db import utc_now
from app.models.photo import ImageKind, Photograph, PhotoStatus
from app.storage import get_storage

__all__ = ["signed_in"]


@pytest.fixture
def editor(signed_in: Page, live_server: str, database_url: str, e2e_settings: Settings) -> Page:
    photo_id = uuid4()

    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, f"town-{photo_id.hex[:8]}")
        await add_municipality(db, f"other-{photo_id.hex[:8]}")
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


def saved(page: Page) -> None:
    expect(page.locator(".visually-hidden[data-save-status]")).to_have_text("Saved.")
    expect(page.get_by_text("Changes saved.", exact=True)).to_have_count(0)
    expect(page.get_by_text("Unsaved Changes", exact=True)).to_be_hidden()


def stay(page: Page) -> None:
    def cancel(dialog: Dialog) -> None:
        assert dialog.type == "beforeunload"
        dialog.dismiss()

    with page.expect_event("dialog"):
        page.once("dialog", cancel)
        page.get_by_role("link", name="Back to photo").click(no_wait_after=True)


def test_earlier_license_by_keyboard(editor: Page) -> None:
    rights = editor.locator("summary").filter(has_text="Rights and credit")
    rights.press("Enter")
    status = editor.get_by_label("Rights status", exact=True)
    status.select_option("creative_commons")
    status.press("Tab")
    picker = editor.get_by_role("combobox", name="Creative Commons license")
    expect(picker).to_be_focused()
    expect(picker.locator("option")).to_have_count(32)
    picker.press("Home")
    picker.press("ArrowDown")
    expect(picker).to_have_value("CC-BY-4.0")
    picker.press("End")
    expect(picker.locator("option:checked")).to_have_text("CC BY-NC-ND 1.0")
    picker.press("ArrowUp")
    expect(picker).to_have_value("CC-BY-NC-SA-1.0")
    saved(editor)
    editor.reload()
    rights.press("Enter")
    expect(picker).to_have_value("CC-BY-NC-SA-1.0")


def test_project_license_choices(editor: Page) -> None:
    editor.locator("summary").filter(has_text="Rights and credit").press("Enter")
    editor.get_by_label("Rights status", exact=True).select_option("creative_commons")
    editor.get_by_label("Creative Commons license").select_option("CC-BY-SA-2.0")
    editor.locator("summary").filter(has_text="Permission").press("Enter")
    editor.get_by_label("Basis", exact=True).select_option("open_license")
    saved(editor)
    editor.get_by_role("link", name="Back to photo").click()
    editor.get_by_role("link", name="Add colorization").click()
    project = editor.get_by_role("checkbox", name="Made by the project")
    project.press("Space")
    picker = editor.get_by_role("combobox", name="Creative Commons license")
    expect(picker).to_have_value("CC-BY-SA-2.0")
    expect(picker.locator("option")).to_have_text(
        ["CC BY-SA 4.0", "CC BY-SA 3.0", "CC BY-SA 2.5", "CC BY-SA 2.0"]
    )
    expect(picker).to_have_accessible_description(
        "Only licenses compatible with the original photo\u2019s CC BY-SA 2.0 license "
        "are available for project versions."
    )
    project.uncheck()
    editor.get_by_label("Rights status", exact=True).select_option("creative_commons")
    expect(picker.locator("option")).to_have_count(32)
    expect(picker).to_have_accessible_description("")


def test_subject_status_by_keyboard(editor: Page) -> None:
    status = editor.get_by_role("combobox", name="Subject status today")
    editor.get_by_label("Alt text", exact=True).press("Tab")
    expect(status).to_be_focused()
    expect(status).to_have_value("unknown")
    for value in ("standing", "altered", "gone"):
        editor.keyboard.press("ArrowDown")
        expect(status).to_have_value(value)
    saved(editor)
    editor.reload()
    expect(status).to_have_value("gone")


def test_autosave_across_sections(editor: Page) -> None:
    page = editor
    page.set_viewport_size({"width": 360, "height": 720})
    page.locator("#title").fill("Station")
    page.locator("#text").fill("A **train**")
    page.locator("#alt-text").fill("Two platforms")
    page.get_by_role("link", name="Date", exact=True).click()
    page.locator("#date-mode").select_option("year")
    page.locator("#date-start").fill("1904")
    page.locator("#date-is-estimate").check()
    saved(page)
    page.get_by_role("link", name="Photographer and source").click()
    page.locator("#source").select_option("new")
    page.locator("#source-name").fill("Town library")
    saved(page)
    expect(page.locator("#source-name")).to_be_focused()
    page.locator("#source-identifier").fill("A12")
    page.get_by_role("link", name="Rights and credit").click()
    page.locator("#rights-status").select_option("public_domain")
    page.get_by_role("link", name="Permission", exact=True).click()
    page.locator("#basis").select_option("permission_granted")
    page.locator("#granted-by").fill("Private grantor")
    page.locator("#granted-on").fill("2020-02-13")
    page.locator("#notes").fill("Private letter")
    saved(page)
    page.locator("#alt-text").clear()
    saved(page)
    page.reload()
    expect(page.locator("#title")).to_have_value("Station")
    expect(page.locator("#text")).to_have_value("A **train**")
    expect(page.locator("#alt-text")).to_be_empty()
    expect(page.locator("#date-start")).to_have_value("1904")
    expect(page.locator("#date-is-estimate")).to_be_checked()
    expect(page.locator("#source option:checked")).to_have_text("Town library · A12")
    expect(page.locator("#source option")).to_have_count(3)
    expect(page.locator("#rights-status")).to_have_value("public_domain")
    expect(page.locator("#basis")).to_have_value("permission_granted")
    expect(page.locator("#granted-on")).to_have_value("2020-02-13")
    expect(page.locator("#granted-by")).to_have_value("Private grantor")
    expect(page.locator("#notes")).to_have_value("Private letter")


@pytest.mark.parametrize("width", [1280, 360])
def test_in_flight_edits_and_collapsed_section(editor: Page, width: int) -> None:
    page = editor
    page.set_viewport_size({"width": width, "height": 800})
    # Exclude the browser's smooth focus scroll when measuring either response.
    page.emulate_media(reduced_motion="reduce")
    requests: list[Route] = []
    page.route(page.url + "/autosave", requests.append, times=2)
    title = page.locator("#title")
    status = page.locator("[data-save-status]")
    unsaved = page.get_by_text("Unsaved Changes", exact=True)
    expect(unsaved).to_be_hidden()
    expect(page.locator("#photo-edit button:visible")).to_have_count(0)
    initial_top = title.evaluate("el => el.getBoundingClientRect().top + scrollY")
    with page.expect_request("**/edit/autosave"):
        title.fill("First")
        expect(unsaved).to_be_visible()
    expect(status).to_have_text("Saving changes…")
    expect(unsaved).to_be_visible()
    links = page.locator(".photo-reference nav").bounding_box()
    label = unsaved.bounding_box()
    field = title.bounding_box()
    assert links and label and field
    assert label["y"] >= links["y"] + links["height"]
    assert label["x"] == links["x"]
    if width == 1280:
        assert label["x"] + label["width"] < field["x"]
    assert title.evaluate("el => el.getBoundingClientRect().top + scrollY") == initial_top
    title.fill("Latest")
    description = page.locator(".photo-section > summary").first
    description.click()
    page.locator("summary").filter(has_text="Addresses").click()
    address = page.locator("#current-address")
    address.fill("1 Main")
    scroll = page.evaluate("window.scrollY")
    with page.expect_request("**/edit/autosave"):
        requests[0].continue_()
    expect(status).to_have_text("Saving changes…")
    expect(unsaved).to_be_visible()
    expect(title).to_have_value("Latest")
    requests[1].continue_()
    saved(page)
    expect(title).to_be_hidden()
    expect(address).to_be_focused()
    assert page.evaluate("window.scrollY") == scroll
    page.reload()
    expect(title).to_have_value("Latest")
    expect(address).to_have_value("1 Main")


def test_correct_and_retry_autosave(editor: Page) -> None:
    page = editor
    page.get_by_role("link", name="Date", exact=True).click()
    page.locator("#date-mode").select_option("day")
    start = page.locator("#date-start")
    start.fill("1900-02-29")
    error = page.locator("#save-error")
    expect(error.get_by_role("link")).to_have_attribute("href", "#date-start")
    expect(start).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_text("Unsaved Changes", exact=True)).to_be_visible()
    stay(page)
    error.get_by_role("link").click()
    expect(start).to_be_focused()
    start.fill("1904-02-29")
    saved(page)
    expect(error).to_be_empty()
    expect(start).not_to_have_attribute("aria-invalid", "true")
    page.route("**/edit/autosave", lambda route: route.abort(), times=1)
    page.locator("#title").fill("Still here")
    expect(error).to_contain_text("Could not save")
    expect(page.get_by_text("Unsaved Changes", exact=True)).to_be_visible()
    stay(page)
    expect(page.locator("#title")).to_have_value("Still here")
    page.get_by_role("button", name="Retry").click()
    saved(page)

    page.get_by_role("link", name="Photographer and source").click()
    page.locator("#source").select_option("new")
    expect(error).to_contain_text("Enter the name")
    # Let Chromium deliver the POST, then lose only the successful response.
    page.evaluate("""() => {
        const send = window.fetch;
        window.fetch = async (...args) => {
            window.fetch = send;
            const response = await send(...args);
            if (response.ok) throw new TypeError("Lost confirmation");
            return response;
        };
    }""")
    page.locator("#source-name").fill("Museum")
    expect(error).to_contain_text("Could not save")
    page.locator("#source-collection").fill("Rail")
    saved(page)
    page.reload()
    expect(page.locator("#title")).to_have_value("Still here")
    expect(start).to_have_value("1904-02-29")
    expect(page.locator("#source option:checked")).to_have_text("Museum · Rail")
    expect(page.locator("#source option")).to_have_count(3)


@pytest.mark.parametrize("status", [PhotoStatus.ARCHIVED, PhotoStatus.PUBLISHED])
@pytest.mark.parametrize("placement", [False, True], ids=["metadata", "placement"])
def test_unavailable_draft(
    editor: Page, database_url: str, status: PhotoStatus, placement: bool
) -> None:
    photo_id = UUID(editor.url.split("/")[-2])
    if placement:
        editor.get_by_role("link", name="Place photo").click()
        expect(editor.locator("#placement")).to_be_visible()

    # Simulate the other tab changing the photo after the editor loaded.
    async def change_status(db: AsyncSession) -> None:
        photo = await db.get_one(Photograph, photo_id)
        photo.status = status
        if status == PhotoStatus.PUBLISHED:
            photo.published_at = utc_now()

    run_db(database_url, change_status)
    endpoint = editor.url if placement else editor.url + "/autosave"
    requests: list[str] = []
    editor.on("request", lambda request: requests.append(request.url))
    field = editor.locator("#subject-lat" if placement else "#title")
    value = "42.64" if placement else "Station"
    with editor.expect_response(endpoint) as response:
        field.fill(value)
    assert response.value.status == 404
    alert = editor.get_by_role("alert")
    expect(alert).to_have_text(
        "This draft is no longer available for editing. Copy any unsaved changes before leaving."
    )
    expect(field).to_have_value(value)
    expect(editor.locator("[data-retry]")).to_be_hidden()
    expect(editor.locator("[data-latest]")).to_be_hidden()
    if placement:
        expect(editor.get_by_role("button", name="Save placement")).to_have_count(0)
        editor.get_by_label("Location is estimated").check()
    else:
        expect(editor.locator("[data-unsaved]")).to_be_visible()
        editor.get_by_label("Subject status today").select_option("standing")
    expect(editor.locator("[data-save-status]")).to_be_empty()
    expect(alert).to_contain_text("Copy any unsaved changes")
    stay(editor)
    expect(field).to_have_value(value)
    assert requests.count(endpoint) == 1


def test_archive_before_applying_documents(editor: Page) -> None:
    photo_url = editor.url.removesuffix("/edit")
    editor.get_by_role("link", name="Permission", exact=True).click()
    documents = editor.locator("#documents")
    documents.set_input_files({"name": "letter.txt", "mimeType": "text/plain", "buffer": b"note"})
    other = editor.context.new_page()
    other.goto(photo_url)
    other.get_by_role("link", name="Archive photo").click()
    other.get_by_role("button", name="Archive photo").click()
    expect(other.get_by_text("Photo archived.")).to_be_visible()
    other.close()

    apply = editor.get_by_role("button", name="Apply document changes")
    apply.click()
    expect(editor.locator("#save-error")).to_contain_text("no longer available for editing")
    expect(apply).to_be_hidden()
    expect(documents).to_be_enabled()
    assert documents.evaluate("input => input.files[0].name") == "letter.txt"
    stay(editor)


def test_explicit_actions_stay_pending(editor: Page) -> None:
    page = editor
    page.get_by_role("link", name="Permission", exact=True).click()
    documents = page.locator("#documents")
    documents.set_input_files({"name": "letter.txt", "mimeType": "text/plain", "buffer": b"old"})
    page.get_by_role("button", name="Apply document changes").click()
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    page.get_by_role("link", name="Permission", exact=True).click()
    removal = page.locator("[name=remove_document]")
    removal.check()
    unsaved = page.get_by_text("Unsaved Changes", exact=True)
    expect(unsaved).to_be_visible()
    removal.uncheck()
    expect(unsaved).to_be_hidden()
    removal.check()
    documents.set_input_files({"name": "other.txt", "mimeType": "text/plain", "buffer": b"new"})
    page.get_by_role("link", name="Municipality", exact=True).click()
    town = page.locator("#municipality-id")
    original = town.input_value()
    town.select_option(
        page.locator("#municipality-id option:not(:checked)").first.get_attribute("value")
    )
    expect(
        page.get_by_role("button", name="Transfer photo and apply document changes")
    ).to_be_visible()
    revision = page.locator("[name=edit_revision]")
    for title in ("Depot", "The depot"):
        before = revision.input_value()
        page.locator("#title").fill(title)
        page.locator("#title").press("Enter")
        expect(revision).not_to_have_value(before)
        expect(unsaved).to_be_visible()
        expect(page.locator("[data-save-status]")).to_be_empty()
    stay(page)
    page.once("dialog", lambda dialog: dialog.accept())
    page.reload()
    expect(page.locator("#title")).to_have_value("The depot")
    expect(town).to_have_value(original)
    expect(page.locator("[name=remove_document]")).to_have_count(1)
    expect(page.locator("a[href*='/documents/']")).to_have_text("Download letter.txt")


def test_manual_without_javascript(editor: Page, browser: Browser) -> None:
    context = browser.new_context(
        java_script_enabled=False, storage_state=editor.context.storage_state()
    )
    try:
        page = context.new_page()
        page.goto(editor.url)
        page.locator("#title").fill("Hand saved")
        page.get_by_label("Subject status today").select_option("standing")
        page.get_by_role("button", name="Save changes").click()
        expect(page.get_by_text("Draft saved.")).to_be_visible()
        page.reload()
        expect(page.locator("#title")).to_have_value("Hand saved")
        expect(page.get_by_label("Subject status today")).to_have_value("standing")
    finally:
        context.close()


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
    page.get_by_role("button", name="Apply document changes").click()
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
    save = page.get_by_role("button", name="Apply document changes")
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
    requests: list[Route] = []
    page.route("**/edit/autosave", requests.append, times=1)
    with page.expect_request("**/edit/autosave"):
        page.get_by_label("Rights status").select_option("creative_commons")
    rights.press("Enter")
    requests[0].continue_()
    expect(page.locator("#save-error")).to_contain_text("Choose the Creative Commons license.")
    expect(rights).to_be_focused()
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
    save = page.get_by_role("button", name="Apply document changes")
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
    save.click()
    expect(page.locator("#save-error")).to_contain_text("Could not save the draft")
    assert during == 0
    expect(enabled).to_have_count(before)
    expect(credit).to_be_disabled()
    expect(title).to_have_value("Before save")
    title.fill("Revised station title")
    save.click()
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    expect(title).to_have_value("Revised station title")
    page.get_by_role("link", name="Permission", exact=True).click()
    expect(page.get_by_role("link", name="Download letter.txt")).to_be_visible()
