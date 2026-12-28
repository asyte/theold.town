"""Place a draft on the Pontiac fixture map and reopen the editor."""

import re
from math import dist, radians, sin
from urllib.parse import parse_qs
from uuid import UUID

import pytest
import pyvips
from axe_playwright_python.sync_playwright import Axe
from conftest import choose_municipality, run_db
from playwright.sync_api import Browser, Dialog, Locator, Page, Route, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import setup, signed_in

from app.models.photo import GeographicLocation

__all__ = ["setup", "signed_in"]


def centre(element: Locator) -> tuple[float, float]:
    box = element.bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def editing_view(page: Page) -> tuple[float, float]:
    expect(page.locator("[data-tools]")).to_be_visible(timeout=30_000)
    page.evaluate("() => { placementMap.setZoom(16); }")
    canvas = page.locator("[data-map] canvas")
    canvas.scroll_into_view_if_needed()
    return centre(canvas)


def saved(page: Page) -> None:
    expect(page.locator("[data-save-status]")).to_have_text("Placement saved.")


def toggle_advanced(page: Page) -> None:
    page.locator("#placement summary", has_text="Advanced").press("Enter")


def check_angle_controls(page: Page) -> None:
    expect(page.locator("[data-angles]")).to_have_count(0)
    expect(page.locator(".placement-overview")).not_to_contain_text(
        re.compile(r"bearing|field of view|°", re.I)
    )


def coordinates(page: Page, point: str) -> tuple[float, float]:
    return (
        float(page.locator(f"#{point}-lat").input_value()),
        float(page.locator(f"#{point}-lng").input_value()),
    )


def open_placement(page: Page, live_server: str) -> None:
    page.add_init_script(
        "document.addEventListener('map:ready', e => window.placementMap = e.detail.map, true)"
    )
    page.goto(live_server + "/photos")
    choose_municipality(page, "Pontiac")
    page.get_by_role("link", name="New photo").click()
    page.get_by_label("Original image").set_input_files(
        {
            "name": "station.jpg",
            "mimeType": "image/jpeg",
            "buffer": pyvips.Image.black(800, 400).jpegsave_buffer(),
        }
    )
    page.get_by_label("I have the right").check()
    page.get_by_role("button", name="Upload original").click()
    page.get_by_role("link", name="Place photo").click()
    expect(page.get_by_role("heading", name="Place photo in Pontiac")).to_be_visible()


def test_stale_placement(signed_in: Page, live_server: str) -> None:
    page = signed_in
    open_placement(page, live_server)
    older = page.context.new_page()
    older.goto(page.url)
    page.get_by_label("Subject latitude").fill("40.88")
    page.get_by_label("Subject longitude").fill("-88.625")
    page.get_by_role("button", name="Save placement").first.click()
    expect(page.get_by_text("Placement saved.")).to_be_visible()

    older.get_by_label("Location accuracy").fill("20")
    older.get_by_role("button", name="Save placement").last.click()
    expect(older.locator(".error-summary")).to_be_focused()
    expect(older.get_by_label("Location accuracy")).to_have_value("20")
    expect(older.get_by_role("button", name="Save placement")).to_have_count(0)
    older.get_by_role("link", name="Open the latest placement").click()
    expect(older.get_by_label("Subject latitude")).to_have_value("40.88")
    expect(older.get_by_label("Subject longitude")).to_have_value("-88.625")
    expect(older.get_by_label("Location accuracy")).to_be_empty()
    older.get_by_role("button", name="Clear subject").click()
    older.get_by_role("button", name="Save placement").first.click()
    expect(older.get_by_text("Placement saved.")).to_be_visible()
    older.close()
    page.reload()
    expect(page.get_by_label("Subject latitude")).to_be_empty()
    expect(page.get_by_label("Subject longitude")).to_be_empty()


def test_placement_zoom(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.set_viewport_size({"width": 1280, "height": 1000})
    open_placement(page, live_server)
    expect(page.locator("[data-tools]")).to_be_visible(timeout=30_000)
    page.locator("#same-as-camera").uncheck()
    toggle_advanced(page)
    # The bearing handle lands on the Subject at zoom 16.
    values = {
        "subject-lat": "40.88",
        "subject-lng": "-88.62371",
        "camera-lat": "40.88",
        "camera-lng": "-88.625",
        "viewing-spot-lat": "40.8805",
        "viewing-spot-lng": "-88.62575",
        "bearing": "90",
        "field-of-view": "60",
        "tilt": "5",
    }
    for name, value in values.items():
        page.locator("#" + name).fill(value)
    page.locator("[data-map] canvas").scroll_into_view_if_needed()
    subject = page.locator('[data-pin="subject"]')

    def zoom(level: float, visible_pins: int) -> None:
        page.evaluate("level => { placementMap.setZoom(level); }", level)
        for name, value in values.items():
            expect(page.locator("#" + name)).to_have_value(value)
        expect(subject).to_be_visible()
        pins = page.locator("[data-pin]:visible")
        expect(pins).to_have_count(visible_pins)
        sizes = pins.evaluate_all("pins => pins.map(pin => [pin.offsetWidth, pin.offsetHeight])")
        assert sizes == [[13, 13]] * visible_pins
        x, y = page.evaluate("""() => {
            const p = placementMap.project([
                document.getElementById('subject-lng').valueAsNumber,
                document.getElementById('subject-lat').valueAsNumber
            ]);
            const box = placementMap.getCanvas().getBoundingClientRect();
            return [box.left + p.x, box.top + p.y];
        }""")
        assert centre(subject) == pytest.approx((x, y), abs=1)
        # The center and the larger drag target outside the icon both belong to the Subject.
        for offset in (0, 10):
            assert subject.evaluate(
                "(pin, [x, y]) => document.elementFromPoint(x, y) === pin", [x + offset, y]
            )

    def cone_radius() -> float:
        expect(page.locator("[data-cone-zoom]")).to_be_hidden()
        # Facing east, the wedge's horizontal extent is its radius.
        wedge = page.locator(".view-cone path")
        radius = wedge.evaluate("el => el.getBoundingClientRect().width")
        camera = centre(page.locator('[data-pin="camera"]'))
        for handle, factor in (("width", 1), ("bearing", 1.5)):
            position = centre(page.locator(f'[data-pin="{handle}"]'))
            assert dist(camera, position) == pytest.approx(radius * factor, abs=1)
        return radius

    zoom(16, 5)
    original = cone_radius()
    zoom(17, 5)
    assert cone_radius() == pytest.approx(original * 2)
    zoom(15.7, 5)
    assert 0 < cone_radius() < original
    for level in (15.69, 10):
        zoom(level, 1)
        expect(page.locator(".view-cone")).to_be_hidden()
        expect(page.locator("[data-cone-zoom]")).to_be_visible()
    zoom(16, 5)
    assert cone_radius() == pytest.approx(original)


def test_two_taps(signed_in: Page, live_server: str, browser: Browser) -> None:
    open_placement(signed_in, live_server)
    page = browser.new_page(
        has_touch=True,
        viewport={"width": 390, "height": 844},
        storage_state=signed_in.context.storage_state(),
    )
    try:
        page.goto(signed_in.url)
        expect(page.locator("[data-tools]")).to_be_visible(timeout=30_000)
        canvas = page.locator("[data-map] canvas")
        canvas.scroll_into_view_if_needed()
        x, y = centre(canvas)
        page.touchscreen.tap(x - 65, y)
        expect(page.locator("[data-prompt]")).to_contain_text("place the camera")
        page.touchscreen.tap(x + 65, y)
        expect(page.locator("[data-prompt]")).to_contain_text("Drag a marker")
        saved(page)
        page.reload()
        assert coordinates(page, "subject")[1] < coordinates(page, "camera")[1]
        assert coordinates(page, "camera") == coordinates(page, "viewing-spot")
    finally:
        page.close()


def test_partial_placement(signed_in: Page, live_server: str, database_url: str) -> None:
    page = signed_in
    page.set_viewport_size({"width": 1280, "height": 1000})
    open_placement(page, live_server)
    location_estimate = page.get_by_label("Location is estimated")
    direction_estimate = page.get_by_label("Direction is estimated")
    expect(location_estimate).to_be_checked()
    expect(direction_estimate).to_be_checked()
    x, y = editing_view(page)
    prompt = page.locator("[data-prompt]")
    expect(prompt).to_contain_text("place the subject")
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 40, y, steps=6)
    page.mouse.up()
    expect(page.locator("#subject-lat")).to_be_empty()
    page.mouse.move(x + 100, y)
    page.mouse.click(x + 100, y)
    saved(page)
    subject = coordinates(page, "subject")
    page.reload()
    x, y = editing_view(page)
    expect(prompt).to_contain_text("place the camera")
    expect(page.locator("#camera-lat")).to_be_empty()
    expect(page.locator("#bearing")).to_be_empty()
    expect(direction_estimate).to_be_checked()
    page.mouse.move(x - 100, y)
    page.mouse.click(x - 100, y)
    camera = coordinates(page, "camera")
    assert camera != subject
    saved(page)
    location_estimate.uncheck()
    saved(page)
    page.reload()
    expect(location_estimate).not_to_be_checked()
    expect(direction_estimate).to_be_checked()
    assert coordinates(page, "subject") == subject
    assert coordinates(page, "camera") == coordinates(page, "viewing-spot") == camera
    expect(page.locator("#bearing")).to_be_empty()
    expect(page.locator("#bearing")).to_be_hidden()
    expect(page.locator("#placement [role=alert]")).to_be_empty()
    photo_id = UUID(page.url.split("/")[-2])

    async def check_unknown(db: AsyncSession) -> None:
        location = await db.get_one(GeographicLocation, photo_id)
        assert location.direction_is_estimate and not location.ar_ready
        assert location.bearing is location.field_of_view is None

    run_db(database_url, check_unknown)
    toggle_advanced(page)
    page.locator("#bearing").fill("25")
    saved(page)
    page.reload()
    toggle_advanced(page)
    assert float(page.locator("#bearing").input_value()) == 25
    expect(location_estimate).not_to_be_checked()
    expect(direction_estimate).to_be_checked()
    page.locator("#bearing").clear()
    toggle_advanced(page)
    saved(page)
    page.get_by_role("button", name="Save placement").last.click()
    expect(page.get_by_text("Placement saved.")).to_be_visible()
    page.reload()
    toggle_advanced(page)
    expect(page.locator("#bearing")).to_be_empty()
    expect(page.locator("#placement [role=alert]")).to_be_empty()
    run_db(database_url, check_unknown)
    page.get_by_role("button", name="Clear subject").click()
    saved(page)
    page.reload()
    x, y = editing_view(page)
    expect(prompt).to_contain_text("place the subject")
    page.mouse.move(x + 50, y)
    page.mouse.click(x + 50, y)
    saved(page)
    expect(prompt).to_contain_text("Drag a marker")
    assert coordinates(page, "camera") == camera


def test_retry_placement(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.set_viewport_size({"width": 1280, "height": 1000})
    open_placement(page, live_server)
    x, y = editing_view(page)
    page.mouse.move(x, y)
    page.mouse.click(x, y)
    saved(page)
    page.route(page.url, lambda route: route.fulfill(status=503), times=1)
    page.mouse.down()
    page.mouse.move(x + 90, y + 50, steps=8)
    page.mouse.up()
    alert = page.locator("#placement [role=alert]")
    expect(alert).to_contain_text("could not be saved")
    moved = coordinates(page, "subject")
    expect(page.locator("#camera-lat")).to_be_empty()
    expect(page.locator('[data-pin="subject"]')).to_be_visible()

    def stay(dialog: Dialog) -> None:
        assert dialog.type == "beforeunload"
        dialog.dismiss()

    with page.expect_event("dialog"):
        page.once("dialog", stay)
        page.get_by_role("link", name="Back to photo").click(no_wait_after=True)
    page.get_by_role("button", name="Retry").click()
    saved(page)
    expect(alert).to_be_empty()
    page.reload()
    assert coordinates(page, "subject") == moved
    toggle_advanced(page)
    page.locator("#field-of-view").fill("130")
    toggle_advanced(page)
    expect(alert.get_by_role("link")).to_have_attribute("href", "#field-of-view")
    expect(page.locator("#field-of-view")).to_be_visible()
    alert.get_by_role("link").press("Enter")
    expect(page.locator("#field-of-view")).to_be_focused()
    page.locator("#field-of-view").fill("70")
    saved(page)
    expect(alert).to_be_empty()


@pytest.mark.parametrize("width", [None, 75.5])
def test_advanced_angles(
    signed_in: Page, live_server: str, database_url: str, width: float | None
) -> None:
    page = signed_in
    page.set_viewport_size({"width": 1280, "height": 1000})
    open_placement(page, live_server)
    photo_id = UUID(page.url.split("/")[-2])
    bearing = page.locator("#bearing")
    fov = page.locator("#field-of-view")
    tilt = page.locator("#tilt")

    async def seed_width(db: AsyncSession) -> None:
        db.add(GeographicLocation(photograph_id=photo_id, field_of_view=width))

    async def check_width(db: AsyncSession) -> None:
        location = await db.get_one(GeographicLocation, photo_id)
        assert location.field_of_view == width

    if width is not None:
        run_db(database_url, seed_width)
        page.reload()
    expect(bearing).to_be_hidden()
    expect(tilt).to_be_hidden()
    expect(fov).to_be_hidden()
    check_angle_controls(page)
    toggle_advanced(page)
    page.keyboard.press("Tab")
    expect(bearing).to_be_focused()
    expect(bearing).to_be_empty()
    page.keyboard.press("Tab")
    expect(fov).to_be_focused()
    expect(fov).to_have_value("" if width is None else str(width))
    page.keyboard.press("Tab")
    expect(tilt).to_be_focused()
    assert float(tilt.input_value()) == 0
    check_angle_controls(page)
    toggle_advanced(page)

    x, y = editing_view(page)
    # Place the Subject just inside the extended cone's 130 px radius.
    for dx in (126, -80):
        page.mouse.move(x + dx, y)
        page.mouse.click(x + dx, y)
    saved(page)
    for pin, dx in (("camera", 0), ("bearing", 195)):
        page.mouse.move(*centre(page.locator(f'[data-pin="{pin}"]')))
        page.mouse.down()
        page.mouse.move(x + dx, y, steps=10)
        page.mouse.up()
        saved(page)
    run_db(database_url, check_width)
    expect(bearing).to_be_hidden()
    check_angle_controls(page)
    camera = centre(page.locator('[data-pin="camera"]'))
    for name, radius in (("bearing", 195), ("width", 130)):
        handle = centre(page.locator(f'[data-pin="{name}"]'))
        assert dist(camera, handle) == pytest.approx(radius, abs=2)
    # Facing east, the rendered wedge should reach the width handle's radius.
    radius, span = page.locator(".view-cone path").evaluate("""path => {
        const rect = path.getBoundingClientRect();
        return [rect.width, rect.height];
    }""")
    assert radius == pytest.approx(130, abs=2)
    assert span == pytest.approx(260 * sin(radians((width or 60) / 2)), abs=3)
    expect(page.locator(".view-cone.is-preview")).to_have_count(int(width is None))
    subject = page.locator('[data-pin="subject"]')
    page.evaluate("""() => {
        placementMap.setCenter([document.getElementById("subject-lng").valueAsNumber,
                                document.getElementById("subject-lat").valueAsNumber]);
    }""")
    for zoom in (16, 16.5, 17, 20, 16):
        page.evaluate("zoom => { placementMap.setZoom(zoom); }", zoom)
        assert page.locator(".view-cone path").evaluate(
            """(path, [x, y]) => path.isPointInFill(
                new DOMPoint(x, y).matrixTransform(path.getScreenCTM().inverse())
            )""",
            centre(subject),
        ), f"Subject outside the cone at zoom {zoom}"
    toggle_advanced(page)
    assert float(bearing.input_value()) == pytest.approx(90, abs=1)
    expect(fov).to_have_value("" if width is None else str(width))
    check_angle_controls(page)
    bearing.fill("20.5")
    tilt.fill("-5.5")
    toggle_advanced(page)
    toggle_advanced(page)
    expect(bearing).to_have_value("20.5")
    expect(tilt).to_have_value("-5.5")
    saved(page)
    page.get_by_role("button", name="Save placement").last.click()
    expect(page.get_by_text("Placement saved.")).to_be_visible()
    run_db(database_url, check_width)
    page.reload()
    editing_view(page)
    expect(bearing).to_be_hidden()
    expect(tilt).to_be_hidden()
    expect(fov).to_be_hidden()
    check_angle_controls(page)
    toggle_advanced(page)
    check_angle_controls(page)
    expect(bearing).to_have_value("20.5")
    expect(tilt).to_have_value("-5.5")

    # Submit without triggering the debounced autosave.
    tilt.evaluate("input => { input.value = '91'; input.form.requestSubmit(); }")
    expect(page.locator("#tilt-error")).to_be_visible()
    expect(tilt).to_be_visible()
    page.locator('.error-summary a[href="#tilt"]').press("Enter")
    expect(tilt).to_be_focused()


def test_placement(signed_in: Page, live_server: str) -> None:
    page = signed_in
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_viewport_size({"width": 1280, "height": 1000})
    open_placement(page, live_server)
    expect(page.get_by_role("img", name="Uploaded original")).to_have_js_property(
        "naturalWidth", 320
    )
    tools = page.locator("[data-tools]")
    x, y = editing_view(page)

    def pin(name: str) -> Locator:
        return page.locator(f'[data-pin="{name}"]')

    def place(dx: float, dy: float) -> None:
        page.mouse.move(x + dx, y + dy, steps=5)
        page.mouse.click(x + dx, y + dy)

    def drag(name: str, dx: float, dy: float) -> None:
        page.mouse.move(*centre(pin(name)), steps=5)
        page.mouse.down()
        page.mouse.move(x + dx, y + dy, steps=12)
        page.mouse.up()

    # Hold the first and last requests. Each drag sends only its final position.
    requests: list[Route] = []

    def delay(route: Route) -> None:
        requests.append(route)
        if len(requests) == 2:
            route.continue_()

    page.route(page.url, delay, times=3)
    prompt = page.locator("[data-prompt]")
    expect(prompt).to_contain_text("place the subject")
    place(160, -40)
    expect(prompt).to_contain_text("place the camera")
    place(-100, 50)
    expect(prompt).to_contain_text("Drag a marker")
    original = coordinates(page, "camera")
    place(-150, -50)
    assert coordinates(page, "camera") == original == coordinates(page, "viewing-spot")
    expect(page.locator("#bearing")).to_be_empty()
    expect(page.locator("#field-of-view")).to_be_empty()
    check_angle_controls(page)
    drag("camera", 0, 0)
    status = page.locator("[data-save-status]")
    expect(status).to_contain_text("Saving")
    assert len(requests) == 1
    assert "camera_lat" not in parse_qs(requests[0].request.post_data or "")
    with page.expect_request(lambda req: len(requests) == 2 and req.url == page.url):
        requests[0].continue_()
    expect(status).to_contain_text("Saving")
    assert len(requests) == 3
    requests[2].continue_()
    saved(page)
    camera = coordinates(page, "camera")
    subject = coordinates(page, "subject")
    page.reload()
    x, y = editing_view(page)
    assert coordinates(page, "camera") == camera != original
    assert coordinates(page, "subject") == subject
    drag("subject", 175, -20)
    saved(page)
    assert coordinates(page, "subject") != subject
    assert abs(float(page.locator("#camera-lat").input_value()) - 40.88) < 0.0001
    assert abs(float(page.locator("#camera-lng").input_value()) + 88.625) < 0.0001
    expect(page.locator("#viewing-spot-lat")).to_have_value(
        page.locator("#camera-lat").input_value()
    )
    drag("bearing", 120, 0)
    check_angle_controls(page)
    saved(page)
    assert abs(float(page.locator("#bearing").input_value()) - 90) <= 1
    drag("width", 57, 57)
    assert abs(float(page.locator("#field-of-view").input_value()) - 90) <= 3
    expect(page.locator(".view-cone")).to_be_visible()
    expect(page.locator(".view-cone.is-preview")).to_have_count(0)
    check_angle_controls(page)
    tools.get_by_role("button", name="Viewing spot").click()
    place(-80, 40)
    expect(page.locator("#same-as-camera")).not_to_be_checked()
    drag("viewing_spot", -100, 60)
    saved(page)
    spot = coordinates(page, "viewing-spot")
    drag("camera", 15, 10)
    saved(page)
    assert coordinates(page, "viewing-spot") == spot
    names = ("subject", "camera", "viewing_spot", "bearing", "width")
    positions = {name: centre(pin(name)) for name in names}
    values = {
        name: float(page.locator("#" + name).input_value())
        for name in (
            "subject-lat",
            "subject-lng",
            "camera-lat",
            "camera-lng",
            "viewing-spot-lat",
            "viewing-spot-lng",
            "bearing",
            "field-of-view",
        )
    }
    results = Axe().run(page)
    assert results.violations_count == 0, results.generate_report()
    page.reload()
    new_x, new_y = editing_view(page)
    for name, value in values.items():
        assert float(page.locator("#" + name).input_value()) == value
    for name, (old_x, old_y) in positions.items():
        px, py = centre(pin(name))
        assert abs(px - new_x - (old_x - x)) <= 2
        assert abs(py - new_y - (old_y - y)) <= 2
    page.get_by_role("button", name="Clear viewing spot").click()
    saved(page)
    page.reload()
    expect(page.locator("#viewing-spot-lat")).to_be_empty()
    editing_view(page)
    expect(pin("camera")).to_be_visible(timeout=30_000)
    expect(pin("viewing_spot")).to_have_count(0)
    page.get_by_label("Same as camera").check()
    expect(page.locator("#viewing-spot-lng")).to_have_value(
        page.locator("#camera-lng").input_value()
    )
    page.get_by_role("button", name="Clear camera").click()
    expect(pin("bearing")).to_have_count(0)
    expect(pin("subject")).to_be_visible()
    expect(pin("viewing_spot")).to_be_visible()
    page.get_by_role("button", name="Clear subject").click()
    expect(pin("subject")).to_have_count(0)
    page.get_by_label("Subject latitude").fill("40.88")
    page.get_by_label("Subject longitude").fill("-88.61")
    expect(pin("subject")).to_be_visible()
    page.get_by_role("button", name="Clear viewing spot").click()
    saved(page)
    page.reload()
    assert coordinates(page, "subject") == (40.88, -88.61)
    expect(page.locator("#camera-lat")).to_be_empty()
    expect(page.get_by_label("Same as camera")).not_to_be_checked()
    page.get_by_label("Camera latitude").fill("40.88")
    page.get_by_label("Camera longitude").fill("-88.625")
    expect(page.get_by_label("Viewing spot latitude")).to_be_empty()
    expect(page.get_by_label("Viewing spot longitude")).to_be_empty()
    page.set_viewport_size({"width": 375, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert errors == []
