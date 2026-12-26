"""Place a draft on the Pontiac fixture map and reopen the editor."""

from math import dist

import pytest
import pyvips
from axe_playwright_python.sync_playwright import Axe
from conftest import choose_municipality
from playwright.sync_api import Locator, Page, expect
from test_map_settings_browser import setup, signed_in

__all__ = ["setup", "signed_in"]


def centre(element: Locator) -> tuple[float, float]:
    box = element.bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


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
    zoom(15.7, 5)
    assert 0 < cone_radius() < original
    for level in (15.69, 10):
        zoom(level, 1)
        expect(page.locator(".view-cone")).to_be_hidden()
        expect(page.locator("[data-cone-zoom]")).to_be_visible()
    zoom(16, 5)
    assert cone_radius() == pytest.approx(original)


def test_placement(signed_in: Page, live_server: str) -> None:
    page = signed_in
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_viewport_size({"width": 1280, "height": 1000})
    open_placement(page, live_server)
    expect(page.get_by_role("img", name="Uploaded original")).to_have_js_property(
        "naturalWidth", 320
    )
    canvas = page.locator("[data-map] canvas")
    tools = page.locator("[data-tools]")

    def zoom_for_editing() -> None:
        expect(tools).to_be_visible(timeout=30_000)
        page.evaluate("() => { placementMap.setZoom(16); }")

    zoom_for_editing()
    canvas.scroll_into_view_if_needed()
    x, y = centre(canvas)

    def pin(name: str) -> Locator:
        return page.locator(f'[data-pin="{name}"]')

    def place(name: str, dx: float, dy: float) -> None:
        button = tools.get_by_role("button", name=name)
        if button.get_attribute("aria-pressed") != "true":
            button.click()
        page.mouse.move(x + dx, y + dy, steps=5)
        page.mouse.click(x + dx, y + dy)

    def drag(name: str, dx: float, dy: float) -> None:
        page.mouse.move(*centre(pin(name)), steps=5)
        page.mouse.down()
        page.mouse.move(x + dx, y + dy, steps=12)
        page.mouse.up()

    place("Subject", 160, -40)
    drag("subject", 175, -20)
    place("Camera", -100, 50)
    expect(page.locator("#bearing")).to_be_empty()
    expect(page.locator("#field-of-view")).to_be_empty()
    drag("camera", 0, 0)
    assert abs(float(page.locator("#camera-lat").input_value()) - 40.88) < 0.0001
    assert abs(float(page.locator("#camera-lng").input_value()) + 88.625) < 0.0001
    expect(page.locator("#viewing-spot-lat")).to_have_value(
        page.locator("#camera-lat").input_value()
    )
    drag("bearing", 120, 0)
    assert abs(float(page.locator("#bearing").input_value()) - 90) <= 1
    drag("width", 57, 57)
    assert abs(float(page.locator("#field-of-view").input_value()) - 90) <= 3
    expect(page.locator(".view-cone")).to_be_visible()
    expect(page.locator("[data-preview]")).to_be_hidden()
    place("Viewing spot", -80, 40)
    expect(page.locator("#same-as-camera")).not_to_be_checked()
    drag("viewing_spot", -100, 60)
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
    save = page.get_by_role("button", name="Save placement").first
    save.click()
    expect(page.get_by_text("Placement saved.")).to_be_visible()
    page.reload()
    zoom_for_editing()
    canvas.scroll_into_view_if_needed()
    for name, value in values.items():
        assert float(page.locator("#" + name).input_value()) == value
    new_x, new_y = centre(canvas)
    for name, (old_x, old_y) in positions.items():
        px, py = centre(pin(name))
        assert abs(px - new_x - (old_x - x)) <= 2
        assert abs(py - new_y - (old_y - y)) <= 2
    page.get_by_role("button", name="Clear viewing spot").click()
    save.click()
    expect(page.locator("#viewing-spot-lat")).to_be_empty()
    zoom_for_editing()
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
    save.click()
    expect(page.get_by_text("Placement saved.")).to_be_visible()
    expect(page.get_by_label("Same as camera")).not_to_be_checked()
    page.get_by_label("Camera latitude").fill("40.88")
    page.get_by_label("Camera longitude").fill("-88.625")
    expect(page.get_by_label("Viewing spot latitude")).to_be_empty()
    expect(page.get_by_label("Viewing spot longitude")).to_be_empty()
    page.set_viewport_size({"width": 375, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert errors == []
