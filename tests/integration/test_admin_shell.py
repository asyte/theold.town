"""The admin panel shell against PostgreSQL (app/admin/shell.py, app/admin/nav.py,
app/templates/admin/base.html): the dashboard, the navigation, flash messages, the
municipality switcher and confirmation pages.

Test-only routes stand in for the features that will flash messages and ask for
confirmation.
"""

import re
import uuid
from collections.abc import AsyncIterator
from html import unescape
from html.parser import HTMLParser
from typing import Annotated
from unittest.mock import patch

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from geoalchemy2 import WKTElement
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo import _asset

from app.admin.shell import (
    MunicipalityChoice,
    confirmation_page,
    current_municipality_id,
    flash,
    municipality_choices,
)
from app.auth import passwords
from app.config import get_settings
from app.db import get_session
from app.main import create_app
from app.models.municipality import Municipality
from app.models.photo import ImageKind, Photograph
from app.models.session import UserSession
from app.models.user import User, UserRole
from app.security_headers import CONTENT_SECURITY_POLICY, map_page_headers
from app.storage import get_storage

pytestmark = pytest.mark.asyncio

PASSWORD = "copper kettle on the station stove"
PONTIAC = MunicipalityChoice(uuid.uuid4(), "Pontiac")
DWIGHT = MunicipalityChoice(uuid.uuid4(), "Dwight")


async def add_user(
    db: AsyncSession, name: str, role: UserRole, municipality_id: uuid.UUID | None = None
) -> User:
    user = User(
        email=f"{name}@example.org",
        display_name=name.title(),
        role=role,
        municipality_id=municipality_id,
        password_hash=passwords.hash_password_sync(PASSWORD),
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def municipalities(db_session: AsyncSession) -> None:
    await add_municipality(db_session, "pontiac", PONTIAC.id)
    await add_municipality(db_session, "dwight", DWIGHT.id)


@pytest_asyncio.fixture
async def admin(db_session: AsyncSession) -> User:
    return await add_user(db_session, "admin", UserRole.ADMIN)


@pytest_asyncio.fixture
async def representative(db_session: AsyncSession, municipalities: None) -> User:
    return await add_user(db_session, "here", UserRole.REPRESENTATIVE, PONTIAC.id)


def app_with_test_routes(db_session: AsyncSession) -> FastAPI:
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session

    @app.get("/test/flash")
    async def flash_and_go(
        request: Request, db: Annotated[AsyncSession, Depends(get_session)], text: str
    ) -> RedirectResponse:
        flash(request, text)
        await db.commit()
        return RedirectResponse("/", status_code=303)

    @app.get("/test/flash-rolled-back")
    async def flash_and_fail(
        request: Request, db: Annotated[AsyncSession, Depends(get_session)]
    ) -> RedirectResponse:
        flash(request, "Never saved")
        await db.rollback()
        return RedirectResponse("/", status_code=303)

    @app.get("/test/current")
    async def current(request: Request) -> PlainTextResponse:
        return PlainTextResponse(str(current_municipality_id(request)))

    @app.get("/test/fragment")
    async def fragment() -> HTMLResponse:
        return HTMLResponse("<p>Fragment</p>")

    @app.get("/test/confirm")
    async def confirm(request: Request) -> HTMLResponse:
        return confirmation_page(
            request,
            title="Delete this photo?",
            message="The photo and its versions are deleted.",
            details=["Its public page stops working."],
            action="/test/delete",
            confirm_label="Delete the photo",
            cancel_url="/photos/1",
            fields={"photo": "1"},
        )

    @app.get("/test/another-save")
    async def another_save(
        request: Request, db: Annotated[AsyncSession, Depends(get_session)]
    ) -> HTMLResponse:
        page = await confirm(request)
        flash(request, "Later save")
        await db.commit()
        return page

    return app


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app_with_test_routes(db_session))
    async with AsyncClient(transport=transport, base_url="https://admin.theold.town") as client:
        yield client


def csrf_token(html: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert found is not None
    return found.group(1)


async def sign_in(client: AsyncClient, user: User) -> None:
    page = await client.get("/sign-in")
    form = {"csrf_token": csrf_token(page.text), "email": user.email, "password": PASSWORD}
    response = await client.post("/sign-in", data=form)
    assert (response.status_code, response.headers["location"]) == (303, "/")


class Nav(HTMLParser):
    """Links in one navigation landmark, with whether each is marked current."""

    def __init__(self, html: str, landmark: str = "Main") -> None:
        super().__init__()
        self.landmark = landmark
        self.inside = False
        self.links: list[tuple[str, bool]] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "nav" and found.get("aria-label") == self.landmark:
            self.inside = True
        elif tag == "a" and self.inside:
            self.links.append((found["href"] or "", found.get("aria-current") == "page"))

    def handle_endtag(self, tag: str) -> None:
        if tag == "nav":
            self.inside = False


async def flashes_on_session(db: AsyncSession) -> list[object]:
    found = await db.scalars(select(UserSession.flashes))
    return [value for value in found if value]


# Dashboard and navigation


async def test_a_signed_in_admin_lands_on_the_dashboard(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    response = await client.get("/")
    assert response.status_code == 200
    assert "<h1>Dashboard</h1>" in response.text
    assert "Welcome, Admin." in response.text
    assert Nav(response.text).links == [
        ("/", True),
        ("/municipalities", False),
        ("/activity", False),
        ("/account", False),
    ]
    assert '<script src="/static/js/admin.js?v=' in response.text


@pytest.mark.usefixtures("municipalities")
async def test_dashboard_skips_maps_without_a_selection_or_extent(
    client: AsyncClient, admin: User, db_session: AsyncSession
) -> None:
    town = await db_session.get(Municipality, PONTIAC.id)
    assert town is not None
    town.tile_areas = WKTElement("MULTIPOLYGON EMPTY", srid=4326)
    town.default_center = WKTElement("POINT(-88 41)", srid=4326)
    town.default_zoom = 12
    await db_session.commit()
    await sign_in(client, admin)
    storage = get_storage()
    with patch.object(storage, "get", wraps=storage.get) as read:
        initial = await client.get("/")
        selected = await client.post(
            "/municipality", data=switch_form(initial.text, PONTIAC), follow_redirects=True
        )
    read.assert_not_called()
    assert "<h1>Dashboard</h1>" in initial.text
    assert "Welcome, Admin." in initial.text
    assert "A summary of photos, flags and alerts will appear here." in initial.text
    assert "<h1>Pontiac</h1>" in selected.text
    for response in (initial, selected):
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
        assert "data-map" not in response.text
        assert "maplibre" not in response.text
        assert "World map" not in response.text
        assert "theoldtown basemap overview" not in response.text


async def test_dashboard_ignores_an_inaccessible_session_choice(
    client: AsyncClient, representative: User, db_session: AsyncSession
) -> None:
    await sign_in(client, representative)
    await db_session.execute(update(UserSession).values(municipality_id=DWIGHT.id))
    await db_session.execute(
        update(Municipality).values(
            tile_areas=WKTElement("MULTIPOLYGON(((-89 40,-88 40,-88 42,-89 40)))", srid=4326),
            tiles_path="tiles/local.pmtiles",
        )
    )
    await db_session.commit()
    response = await client.get("/")
    assert response.status_code == 200
    assert 'data-tiles="/media/pontiac/tiles/local.pmtiles"' in response.text
    assert "dwight" not in response.text.lower()
    assert (
        response.headers["content-security-policy"]
        == map_page_headers(get_settings())["Content-Security-Policy"]
    )


async def test_the_navigation_works(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    for path in ("/municipalities", "/activity", "/account"):
        response = await client.get(path)
        assert response.status_code == 200
        assert [href for href, current in Nav(response.text).links if current] == [path]


async def test_representatives_see_only_their_items(
    client: AsyncClient, representative: User
) -> None:
    await sign_in(client, representative)
    response = await client.get("/")
    assert [href for href, _ in Nav(response.text).links] == [
        "/",
        "/account",
    ]
    assert Nav(response.text, "Municipality").links == [("/photos", False)]
    assert '<span class="site-brand__tag">Pontiac</span>' in response.text
    assert "Dwight" not in response.text
    for path in ("/photos", "/photos/new"):
        page = await client.get(path)
        assert page.status_code == 200
        assert Nav(page.text, "Municipality").links == [("/photos", True)]


async def test_no_navigation_before_signing_in(client: AsyncClient) -> None:
    response = await client.get("/sign-in")
    assert Nav(response.text).links == []
    assert Nav(response.text, "Municipality").links == []
    assert "municipality-switcher" not in response.text


# Flash messages


async def test_a_flash_is_shown_once_on_the_next_page(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    await sign_in(client, admin)
    response = await client.get("/test/flash", params={"text": "Photo <b>saved</b>."})
    assert response.status_code == 303
    assert await flashes_on_session(db_session) == [
        [{"kind": "success", "text": "Photo <b>saved</b>."}]
    ]

    page = (await client.get("/")).text
    assert '<div class="flash-messages" role="status" data-announce>' in page
    assert '<p class="flash flash--success">Photo &lt;b&gt;saved&lt;/b&gt;.</p>' in page
    assert await flashes_on_session(db_session) == []
    assert "flash--success" not in (await client.get("/")).text


async def test_only_the_status_region_takes_queued_messages(
    client: AsyncClient, admin: User
) -> None:
    await sign_in(client, admin)
    for text in ("First save", "Second save"):
        assert (await client.get("/test/flash", params={"text": text})).status_code == 303
    assert (await client.get("/test/fragment")).text == "<p>Fragment</p>"

    page = (await client.get("/test/another-save")).text
    assert page.count("First save") == page.count("Second save") == 1
    assert page.index("First save") < page.index("Second save")
    assert "Later save" not in page
    later = (await client.get("/")).text
    assert later.count("flash--success") == 1 and "Later save" in later
    assert "flash--success" not in (await client.get("/")).text


async def test_a_refused_form_post_keeps_the_flash_for_the_next_page(
    client: AsyncClient, admin: User
) -> None:
    await sign_in(client, admin)
    page = (await client.get("/account")).text
    await client.get("/test/flash", params={"text": "Kept for later"})
    refused = await client.post(
        "/account/profile", data={"csrf_token": csrf_token(page), "name": "", "email": ""}
    )
    assert refused.status_code == 400
    assert "Kept for later" not in refused.text
    assert "Kept for later" in (await client.get("/")).text


async def test_a_flash_rolled_back_with_its_change_is_never_shown(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    await sign_in(client, admin)
    await client.get("/test/flash-rolled-back")
    assert "Never saved" not in (await client.get("/")).text
    assert await flashes_on_session(db_session) == []


async def test_the_status_region_is_there_without_messages(
    client: AsyncClient, admin: User
) -> None:
    await sign_in(client, admin)
    page = (await client.get("/")).text
    assert '<div class="flash-messages" role="status" data-announce>' in page
    assert "flash--" not in page


# Municipality switcher


def switch_form(page: str, choice: MunicipalityChoice) -> dict[str, str]:
    form = page.split('action="/municipality"', 1)[1].split("</form>", 1)[0]
    target = re.search(r'name="next" value="([^"]+)"', form)
    assert target is not None
    return {
        "csrf_token": csrf_token(form),
        "municipality": str(choice.id),
        "next": unescape(target.group(1)),
    }


async def test_admin_is_available_without_municipalities(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    page = (await client.get("/")).text
    assert 'value="" aria-checked="true">Admin</button>' in page
    assert 'aria-describedby="municipality-hint">Admin</button>' in page
    assert Nav(page, "Municipality").links == []
    photos = (await client.get("/photos")).text
    assert "Create a municipality before uploading a photo." in photos
    assert Nav(photos, "Municipality").links == [("/photos", True)]
    assert (await client.get("/test/current")).text == "None"


async def test_admin_can_switch_with_one_municipality(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    await add_municipality(db_session, "pontiac", PONTIAC.id)
    await sign_in(client, admin)
    page = (await client.get("/")).text
    assert 'value="" aria-checked="true">Admin</button>' in page
    assert "<h1>Dashboard</h1>" in page
    assert (await client.get("/test/current")).text == "None"
    page = (
        await client.post("/municipality", data=switch_form(page, PONTIAC), follow_redirects=True)
    ).text
    assert 'aria-describedby="municipality-hint">Pontiac</button>' in page
    assert ("/municipalities", False) not in Nav(page).links
    assert Nav(page, "Municipality").links == [("/photos", False)]
    assert page.count('href="/photos"') == 1
    assert "<h1>Pontiac</h1>" in page
    assert "Welcome," not in page
    assert "A summary of photos, flags and alerts will appear here." not in page
    assert (await client.get("/test/current")).text == str(PONTIAC.id)


@pytest.mark.usefixtures("municipalities")
async def test_the_switcher_lists_municipalities_by_name(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    page = (await client.get("/")).text
    assert page.index(">Dwight</button>") < page.index(">Pontiac</button>")


async def test_repeat_names_are_compared_as_displayed_and_only_within_scope(
    db_session: AsyncSession, admin: User, representative: User
) -> None:
    town = await add_municipality(db_session, "pontiac-il")
    town.name = "Pontiac"
    first = await add_municipality(db_session, "lake-city-mn")
    second = await add_municipality(db_session, "lake-city-fl")
    first.name, second.name = "Lake City", "Lake  City"
    await db_session.flush()

    choices = await municipality_choices(db_session, admin)
    assert {choice.id: choice.label for choice in choices} == {
        DWIGHT.id: "Dwight",
        first.id: "Lake City (lake-city-mn)",
        second.id: "Lake City (lake-city-fl)",
        PONTIAC.id: "Pontiac (pontiac)",
        town.id: "Pontiac (pontiac-il)",
    }
    assert await municipality_choices(db_session, representative) == [PONTIAC]


@pytest.mark.usefixtures("municipalities")
async def test_a_user_with_one_municipality_works_on_it_without_a_switcher(
    client: AsyncClient, representative: User
) -> None:
    await sign_in(client, representative)
    assert "municipality-switcher" not in (await client.get("/")).text
    assert (await client.get("/test/current")).text == str(PONTIAC.id)


@pytest.mark.usefixtures("municipalities")
async def test_the_admin_switches_and_the_choice_is_remembered(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    await sign_in(client, admin)
    page = (await client.get("/activity?action=published")).text
    assert 'id="municipality-switcher" role="menu" aria-label="Municipality"' in page
    assert 'value="" aria-checked="true">Admin</button>' in page
    assert 'aria-describedby="municipality-hint">Admin</button>' in page
    assert "Switch" not in page
    assert 'href="/photos"' not in page
    assert f'value="{DWIGHT.id}" aria-checked="false">Dwight</button>' in page
    assert (await client.get("/test/current")).text == "None"

    response = await client.post("/municipality", data=switch_form(page, PONTIAC))
    assert (response.status_code, response.headers["location"]) == (
        303,
        "/activity?action=published",
    )
    assert await db_session.scalar(select(UserSession.municipality_id)) == PONTIAC.id
    page = (await client.get("/")).text
    assert f'value="{PONTIAC.id}" aria-checked="true">Pontiac</button>' in page
    assert Nav(page, "Municipality").links == [("/photos", False)]
    assert page.count('href="/photos"') == 1
    assert 'value="" aria-checked="false">Admin</button>' in page
    assert 'aria-describedby="municipality-hint">Pontiac</button>' in page
    assert (await client.get("/test/current")).text == str(PONTIAC.id)


async def switch_after_error(client: AsyncClient, page: str, expected: str) -> None:
    response = await client.post(
        "/municipality", data=switch_form(page, DWIGHT), follow_redirects=True
    )
    assert [r.status_code for r in response.history] == [303]
    assert response.status_code == 200
    assert response.url.path == expected
    assert f'value="{DWIGHT.id}" aria-checked="true">Dwight</button>' in response.text


@pytest.mark.usefixtures("municipalities")
@pytest.mark.parametrize("section", ["profile", "password"])
async def test_switch_after_account_error(client: AsyncClient, admin: User, section: str) -> None:
    await sign_in(client, admin)
    token = csrf_token((await client.get("/account")).text)
    fields = (
        {"name": "   ", "email": admin.email}
        if section == "profile"
        else {"current_password": "wrong"}
    )
    error = await client.post(f"/account/{section}", data={"csrf_token": token, **fields})
    assert error.status_code == 400
    await switch_after_error(client, error.text, "/account")


@pytest.mark.usefixtures("municipalities")
async def test_switch_after_municipality_publish_error(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    path = f"/municipalities/{PONTIAC.id}"
    token = csrf_token((await client.get(path)).text)
    error = await client.post(f"{path}/publish", data={"csrf_token": token})
    assert error.status_code == 400
    await switch_after_error(client, error.text, path)


@pytest.mark.usefixtures("municipalities")
async def test_switch_after_photo_publish_error(
    client: AsyncClient, admin: User, db_session: AsyncSession
) -> None:
    photo = Photograph(municipality_id=PONTIAC.id)
    db_session.add(photo)
    await db_session.flush()
    db_session.add(_asset(photo, ImageKind.ORIGINAL))
    await db_session.commit()
    await sign_in(client, admin)
    path = f"/photos/{photo.id}"
    token = csrf_token((await client.get(path)).text)
    error = await client.post(f"{path}/publish", data={"csrf_token": token})
    assert error.status_code == 422
    await switch_after_error(client, error.text, path)


@pytest.mark.usefixtures("municipalities")
@pytest.mark.parametrize("kind", [ImageKind.ORIGINAL, ImageKind.COLORIZED])
async def test_switch_keeps_the_replacement_target(
    client: AsyncClient, admin: User, db_session: AsyncSession, kind: ImageKind
) -> None:
    photo = Photograph(municipality_id=PONTIAC.id)
    db_session.add(photo)
    await db_session.flush()
    original = _asset(photo, ImageKind.ORIGINAL)
    colorized = _asset(photo, ImageKind.COLORIZED)
    db_session.add_all([original, colorized])
    await db_session.commit()
    await sign_in(client, admin)

    path = f"/photos/{photo.id}/replace"
    target = original if kind == ImageKind.ORIGINAL else colorized
    confirmation = await client.get(path if target is original else f"{path}?version={target.id}")
    field = f'name="asset_id" value="{target.id}"'
    assert field in confirmation.text
    upload = await client.post(
        path, data={"csrf_token": csrf_token(confirmation.text), "asset_id": str(target.id)}
    )
    assert upload.status_code == 200

    returned = await client.post(
        "/municipality", data=switch_form(upload.text, DWIGHT), follow_redirects=True
    )
    assert returned.status_code == 200
    assert returned.url.params["version"] == str(target.id)
    assert f'value="{DWIGHT.id}" aria-checked="true">Dwight</button>' in returned.text
    assert field in returned.text


@pytest.mark.usefixtures("municipalities")
@pytest.mark.parametrize("value", [str(uuid.uuid4()), "not-an-id"])
async def test_switching_to_a_municipality_not_offered_is_not_found(
    client: AsyncClient, db_session: AsyncSession, admin: User, value: str
) -> None:
    await sign_in(client, admin)
    token = csrf_token((await client.get("/")).text)
    response = await client.post("/municipality", data={"csrf_token": token, "municipality": value})
    assert response.status_code == 404
    assert await db_session.scalar(select(UserSession.municipality_id)) is None


@pytest.mark.usefixtures("municipalities")
async def test_admin_clears_selection_and_returns_to_dashboard(
    client: AsyncClient, admin: User
) -> None:
    await sign_in(client, admin)
    await client.post("/municipality", data=switch_form((await client.get("/")).text, DWIGHT))
    assert (await client.get("/test/current")).text == str(DWIGHT.id)
    token = csrf_token((await client.get("/photos")).text)
    response = await client.post(
        "/municipality",
        data={"csrf_token": token, "municipality": "", "next": "/photos"},
    )
    assert (response.status_code, response.headers["location"]) == (303, "/")
    assert (await client.get("/test/current")).text == "None"


@pytest.mark.usefixtures("municipalities")
async def test_a_representative_cannot_switch_to_another_municipality(
    client: AsyncClient, representative: User
) -> None:
    await sign_in(client, representative)
    token = csrf_token((await client.get("/")).text)
    response = await client.post(
        "/municipality", data={"csrf_token": token, "municipality": str(DWIGHT.id)}
    )
    assert response.status_code == 404
    reset = await client.post("/municipality", data={"csrf_token": token, "municipality": ""})
    assert reset.status_code == 404
    assert (await client.get("/test/current")).text == str(PONTIAC.id)


# Confirmation pages


async def test_a_confirmation_page_posts_without_javascript(
    client: AsyncClient, admin: User
) -> None:
    await sign_in(client, admin)
    response = await client.get("/test/confirm")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    html = response.text
    assert "<h1>Delete this photo?</h1>" in html
    assert "<li>Its public page stops working.</li>" in html
    assert '<form class="confirm-form" method="post" action="/test/delete">' in html
    assert 'name="csrf_token"' in html
    assert '<input type="hidden" name="photo" value="1">' in html
    assert '<button class="button button--danger" type="submit">Delete the photo</button>' in html
    assert '<a class="confirm-form__cancel" href="/photos/1">Cancel</a>' in html
    assert "confirm(" not in html
