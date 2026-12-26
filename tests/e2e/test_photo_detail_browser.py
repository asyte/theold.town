"""Draft actions stay centered as they wrap, including beside version thumbnails."""

from itertools import pairwise
from uuid import uuid4

import pyvips
from conftest import run_db
from dbsupport import add_municipality
from playwright.sync_api import Locator, Page, expect
from sqlalchemy.ext.asyncio import AsyncSession
from test_map_settings_browser import signed_in
from test_photo import _asset

from app.config import Settings
from app.models.photo import ImageKind, PermissionBasis, Photograph, UsePermission
from app.storage import get_storage

__all__ = ["signed_in"]


def test_draft_actions(
    signed_in: Page, live_server: str, database_url: str, e2e_settings: Settings
) -> None:
    photo_id = uuid4()

    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "pontiac")
        photo = Photograph(
            id=photo_id,
            municipality_id=town.id,
            use_permission=UsePermission(basis=PermissionBasis.PUBLIC_DOMAIN),
        )
        db.add(photo)
        await db.flush()
        files = get_storage(e2e_settings).namespace(town.storage_key)
        data = pyvips.Image.black(320, 200).webpsave_buffer()
        for order, kind in enumerate(ImageKind):
            asset = _asset(photo, kind, sort_order=order)
            db.add(asset)
            key = asset.storage_key if kind == ImageKind.ORIGINAL else asset.thumbnail_key
            await files.put(key, data, content_type="image/webp")

    run_db(database_url, add)
    page = signed_in
    page.goto(f"{live_server}/photos/{photo_id}")
    # Let the thumbnails take their space before measuring the version rows.
    for image in page.locator(".photo-version img").all():
        expect(image).to_have_js_property("naturalWidth", 320)
    actions = page.locator("main div.page-actions")
    expect(actions).to_have_count(5)
    for width in (1280, 375, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        counts = [assert_centered_rows(group) for group in actions.all()]
        if width == 1280:
            assert min(counts) == 1
        else:
            assert max(counts) > 1

        for link in page.locator("main a.button").all():
            offset = link.evaluate("""link => {
                const text = document.createRange();
                text.selectNodeContents(link);
                const label = text.getBoundingClientRect();
                const button = link.getBoundingClientRect();
                return (label.top + label.bottom - button.top - button.bottom) / 2;
            }""")
            assert abs(offset) < 3


def assert_centered_rows(group: Locator) -> int:
    bounds = group.bounding_box()
    assert bounds
    # Plain links and buttons on the same line have different heights.
    rows = {}
    for control in group.locator("a, button").all():
        expect(control).to_be_visible()
        box = control.bounding_box()
        assert box
        middle = box["y"] + box["height"] / 2
        rows.setdefault(middle, []).append(box)

    assert rows
    bottom = bounds["y"]
    for row in rows.values():
        assert min(box["y"] for box in row) >= bottom
        bottom = max(box["y"] + box["height"] for box in row)
        assert bottom <= bounds["y"] + bounds["height"]
        left = row[0]["x"] - bounds["x"]
        right = bounds["x"] + bounds["width"] - row[-1]["x"] - row[-1]["width"]
        assert min(left, right) >= 0
        assert abs(left - right) < 1
        for prev, curr in pairwise(row):
            assert prev["x"] + prev["width"] < curr["x"]
    return len(rows)
