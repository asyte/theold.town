"""axe-core checks of the admin panel shell in Chromium: the sign-in page, the
dashboard with a flash message and the municipality switcher, forms with errors
(the error summary and fields from admin/macros.html), the activity log's filters,
table and pagination, and a confirmation page.

axe finds about a third of accessibility problems; it does not replace trying the
pages with a keyboard and a screen reader.
"""

import secrets
import uuid
from collections.abc import Iterator
from datetime import timedelta
from ipaddress import IPv6Address
from typing import Annotated

import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import run_db
from dbsupport import add_municipality
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from playwright.sync_api import Page, expect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.shell import confirmation_page, flash
from app.db import get_session, utc_now
from app.models.activity import ActivityAction, ActivityEntry
from app.models.session import UserSession
from app.models.user import User

PASSWORD = "copper kettle on the station stove"
LONG_NAME = "Municipality of the District of Chester, Nova Scotia"

axe = Axe()


def assert_accessible(page: Page) -> None:
    results = axe.run(page)
    assert results.violations_count == 0, f"{page.url}\n{results.generate_report()}"


@pytest.fixture(scope="module", autouse=True)
def test_routes(e2e_app: FastAPI) -> None:
    """Routes standing in for features that flash messages and ask to confirm."""
    if any(getattr(route, "path", "") == "/test/flash" for route in e2e_app.routes):
        return

    @e2e_app.get("/test/flash")
    async def flash_and_go(
        request: Request, db: Annotated[AsyncSession, Depends(get_session)]
    ) -> RedirectResponse:
        flash(request, "The photo is saved.")
        await db.commit()
        return RedirectResponse("/", status_code=303)

    @e2e_app.get("/test/confirm")
    async def confirm(request: Request) -> HTMLResponse:
        return confirmation_page(
            request,
            title="Delete this photo?",
            message="The photo and its versions are deleted.",
            details=["Its public page stops working."],
            action="/test/delete",
            confirm_label="Delete the photo",
            cancel_url="/",
            fields={"photo": "1"},
        )


@pytest.fixture(scope="module")
def two_municipalities(database_url: str) -> None:
    async def add(db: AsyncSession) -> None:
        await add_municipality(db, "dwight")
        chester = await add_municipality(db, "chester")
        chester.name = LONG_NAME

    run_db(database_url, add)


@pytest.fixture
def signed_in(page: Page, live_server: str, admin_user: str) -> Iterator[Page]:
    page.goto(live_server + "/")
    expect(page).to_have_url(live_server + "/sign-in")
    assert_accessible(page)
    page.get_by_label("Email").fill(admin_user)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/")
    yield page


@pytest.mark.usefixtures("two_municipalities")
def test_the_dashboard_with_a_flash_and_the_switcher(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.goto(live_server + "/test/flash")
    expect(page.get_by_role("heading", name="Dashboard", level=1)).to_be_visible()
    expect(page.get_by_role("status").first).to_have_text("The photo is saved.")
    expect(page.get_by_role("button", name="Admin", exact=True)).to_be_visible()
    nav = page.get_by_role("navigation", name="Main")
    expect(nav.get_by_role("link", name="Dashboard")).to_have_attribute("aria-current", "page")
    assert_accessible(page)

    # The first Tab reaches the skip link.
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to main content")).to_be_focused()


@pytest.mark.usefixtures("two_municipalities")
def test_the_switcher_fits_a_phone_with_a_long_option(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto(live_server + "/account")
    badge = page.locator(".site-brand__tag")
    menu = page.get_by_role("menu", name="Municipality")
    for name in ("Dwight", LONG_NAME):
        before = badge.bounding_box()
        badge.click()
        expect(badge).to_be_hidden()
        opened = menu.bounding_box()
        assert before and opened
        assert (before["x"], before["y"]) == (opened["x"], opened["y"])
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert_accessible(page)
        menu.get_by_role("menuitemradio", name=name, exact=True).click()
        expect(badge).to_have_text(name)
        expect(menu).to_be_hidden()
        expect(page).to_have_url(live_server + "/account")
        expect(page.get_by_role("link", name="Photos", exact=True)).to_be_in_viewport()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_stacked_tables_keep_their_labels(
    signed_in: Page, live_server: str, database_url: str, admin_user: str
) -> None:
    entry_id = uuid.uuid4()
    address = IPv6Address("fd00:1700:5d10:8c90:a1b2:c3d4:e5f6:1234")

    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "pontiac")
        db.add(
            ActivityEntry(
                id=entry_id,
                action=ActivityAction.UPDATED,
                entity_type="municipality",
                entity_id=town.id,
                municipality_id=town.id,
                before={"name": "Old name"},
                after={"name": town.name},
            )
        )
        now = utc_now()
        db.add(
            UserSession(
                user_id=await db.scalar(select(User.id).where(User.email == admin_user)),
                token_hash=secrets.token_bytes(32),
                ip=address,
                created_at=now - timedelta(hours=3),
                last_seen_at=now - timedelta(minutes=10),
                expires_at=now + timedelta(hours=1),
            )
        )

    run_db(database_url, add)
    page = signed_in
    for path, labels in [
        ("/account", ["Device", "Address", "Signed in", "Last active", "Action"]),
        ("/activity", ["When", "Who", "Action", "Item", "Fields"]),
        (f"/activity/{entry_id}", ["Field", "Before", "After"]),
        ("/municipalities", ["Name", "Subdomain", "Status", "Photos", "Plan"]),
    ]:
        page.goto(live_server + path)
        table = page.get_by_role("table")
        row = table.locator("tbody tr").last
        for width in (800, 375, 320):
            page.set_viewport_size({"width": width, "height": 800})
            expect(table.get_by_role("columnheader")).to_have_text(labels)
            expect(row.get_by_role("rowheader")).to_have_count(1)
            expect(row.get_by_role("cell")).to_have_count(len(labels) - 1)
            if width <= 375:
                expect(row.locator(".mobile-label:visible")).to_have_text(labels)
                # Screen readers get the real headings, without a second copy in each cell.
                expect(row.locator(".mobile-label[aria-hidden=true]")).to_have_count(len(labels))
                assert_accessible(page)
            else:
                expect(table.locator("thead")).to_have_css("clip-path", "none")
                expect(row.locator(".mobile-label:visible")).to_have_count(0)
            if path == "/account":
                expect(row).to_contain_text(str(address))
                assert page.evaluate("document.documentElement.scrollWidth") <= width
                expect(row.locator("time")).to_have_text(["3 hours ago", "10 minutes ago"])
            elif path.startswith("/activity/"):
                expect(row.locator("del")).to_have_text("Old name")
                expect(row.locator("ins")).to_have_text("Pontiac")


def test_activity_filters_fit_a_phone_with_long_options(
    signed_in: Page, live_server: str, database_url: str, admin_user: str
) -> None:
    town_name = "M" * 100
    actor_name = "A" * 100

    async def add(db: AsyncSession) -> None:
        town = await add_municipality(db, "long-name")
        town.name = town_name
        actor = (await db.scalars(select(User).where(User.email == admin_user))).one()
        actor.display_name = actor_name
        db.add(
            ActivityEntry(
                actor_id=actor.id,
                action=ActivityAction.CREATED,
                entity_type="municipality",
                entity_id=town.id,
                municipality_id=town.id,
            )
        )

    run_db(database_url, add)
    page = signed_in
    page.goto(live_server + "/activity")
    filters = page.get_by_role("form", name="Filter the activity log")
    for width in (320, 375):
        page.set_viewport_size({"width": width, "height": 800})
        for town, actor in [("All", "Anyone"), (town_name, actor_name)]:
            filters.get_by_label("Municipality").select_option(label=town)
            filters.get_by_label("Who").select_option(label=actor)
            assert page.evaluate("document.documentElement.scrollWidth") <= width


def test_the_activity_log_with_a_filter_error(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.goto(live_server + "/activity?from=yesterday")
    summary = page.get_by_role("alert")
    expect(summary).to_contain_text("Some filters were not applied")
    expect(summary).to_be_focused()  # static/js/admin.js
    field = page.get_by_label("From")
    expect(field).to_have_attribute("aria-invalid", "true")
    assert_accessible(page)

    summary.get_by_role("link").first.click()
    expect(field).to_be_focused()


def test_the_account_page_with_errors(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.goto(live_server + "/account")
    assert_accessible(page)
    page.get_by_label("Name", exact=True).fill(" ")
    page.get_by_role("button", name="Save name and email").click()
    expect(page.get_by_role("alert")).to_contain_text("Enter your name.")
    assert_accessible(page)


def test_a_confirmation_page(signed_in: Page, live_server: str) -> None:
    page = signed_in
    page.goto(live_server + "/test/confirm")
    expect(page.get_by_role("button", name="Delete the photo")).to_be_visible()
    assert_accessible(page)
