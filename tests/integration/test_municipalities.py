"""The municipality pages against PostgreSQL (app/admin/municipalities.py): creating,
editing, publishing, archiving, the storage folders, the activity log, the old subdomain's
redirect after a rename, and how the municipality's site answers for each state,
preview included (app/hosts.py)."""

import re
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import event, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.admin import municipalities
from app.auth import passwords
from app.config import Settings, get_settings
from app.db import SRID, get_session, utc_now
from app.main import create_app
from app.models.activity import ActivityAction, ActivityEntry
from app.models.municipality import (
    BoundarySource,
    Municipality,
    MunicipalityPlan,
    MunicipalityStatus,
    SubdomainRedirect,
    TilesStatus,
)
from app.models.photo import (
    ArchivalSource,
    DerivativeStatus,
    ImageAsset,
    ImageKind,
    Photograph,
    PhotoStatus,
)
from app.models.user import User, UserRole
from app.rights import RightsStatus
from app.storage import FOLDERS

pytestmark = pytest.mark.asyncio

PASSWORD = "copper kettle on the station stove"
ADMIN_ORIGIN = "https://admin.theold.town"

PONTIAC_FORM = {
    "name": "Pontiac",
    "state_or_region": "Illinois",
    "country": "US",
    "subdomain": "pontiac",
    "description": "A town on Route 66.",
    "languages": "en",
    "default_language": "en",
    "plan": "free",
}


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


@pytest.fixture
def settings() -> Settings:
    return get_settings()


@pytest_asyncio.fixture
async def app_clients(
    db_session: AsyncSession, settings: Settings
) -> AsyncIterator[tuple[AsyncClient, AsyncClient]]:
    """A client on the admin host, and one for the public sites (any host)."""

    async def request_session() -> AsyncIterator[AsyncSession]:
        # Share the test transaction, but discard uncommitted changes after each request.
        async with AsyncSession(
            bind=db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            yield session

    app = create_app(settings)
    app.dependency_overrides[get_session] = request_session
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url=ADMIN_ORIGIN) as admin_client,
        AsyncClient(transport=transport, base_url="https://theold.town") as public_client,
    ):
        yield admin_client, public_client


@pytest.fixture
def client(app_clients: tuple[AsyncClient, AsyncClient]) -> AsyncClient:
    return app_clients[0]


@pytest.fixture
def public(app_clients: tuple[AsyncClient, AsyncClient]) -> AsyncClient:
    return app_clients[1]


@pytest_asyncio.fixture
async def admin(db_session: AsyncSession) -> User:
    return await add_user(db_session, "admin", UserRole.ADMIN)


def csrf_token(html: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert found is not None
    return found.group(1)


async def sign_in(client: AsyncClient, user: User) -> None:
    page = await client.get("/sign-in")
    form = {"csrf_token": csrf_token(page.text), "email": user.email, "password": PASSWORD}
    response = await client.post("/sign-in", data=form)
    assert response.status_code == 303


def profile_revision(html: str) -> str:
    found = re.search(r'name="profile_revision" value="([^"]+)"', html)
    assert found is not None
    return found.group(1)


async def post_form(
    client: AsyncClient, page: str, action: str, form: dict[str, str | list[str]]
) -> Response:
    """Include the hidden fields from the page being submitted."""
    html = (await client.get(page)).text
    hidden = {"csrf_token": csrf_token(html)}
    if page == action and 'name="profile_revision"' in html:
        hidden["profile_revision"] = profile_revision(html)
    return await client.post(action, data={**hidden, **form})


async def create(client: AsyncClient, **changes: str | list[str]) -> Response:
    return await post_form(
        client, "/municipalities/new?manual=1", "/municipalities/new", {**PONTIAC_FORM, **changes}
    )


async def entries(db: AsyncSession, municipality_id: uuid.UUID) -> list[ActivityEntry]:
    found = await db.scalars(
        select(ActivityEntry)
        .where(ActivityEntry.entity_id == municipality_id)
        .order_by(ActivityEntry.created_at, ActivityEntry.id)
    )
    return list(found)


async def by_subdomain(db: AsyncSession, subdomain: str) -> Municipality | None:
    found: Municipality | None = await db.scalar(
        select(Municipality).where(Municipality.subdomain == subdomain)
    )
    return found


def field_errors(html: str, field_id: str) -> list[str]:
    found = re.search(rf'<ul class="field-error" id="{field_id}-error">(.*?)</ul>', html, re.S)
    return re.findall(r"<li>(.*?)</li>", found.group(1)) if found else []


async def publish(db: AsyncSession, municipality: Municipality) -> None:
    """Set up a published municipality for preview and rename tests."""
    municipality.status = MunicipalityStatus.PUBLISHED
    municipality.published_at = utc_now()
    await db.commit()


# List


async def test_list_omits_map_shapes(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    # 1,000 segments per quadrant plus the closing point, as in the bug report.
    center = func.ST_SetSRID(func.ST_MakePoint(-88.63, 40.88), SRID)
    outline = func.ST_Multi(func.ST_Buffer(center, 0.01, 1000))
    pontiac.boundary = pontiac.tile_areas = outline
    pontiac.boundary_source = BoundarySource.TIGERWEB
    await db_session.commit()
    await sign_in(client, admin)

    connection = (await db_session.connection()).sync_connection
    queries: list[str] = []

    @event.listens_for(connection, "before_cursor_execute")
    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        queries.append(statement.lower())

    try:
        listing = await client.get("/municipalities")
    finally:
        event.remove(connection, "before_cursor_execute", capture)

    assert listing.status_code == 200
    assert f'<a href="/municipalities/{pontiac.id}">Pontiac</a>' in listing.text
    # Check the list query was captured, then cover the switcher and any extra loads too.
    assert any("municipality.status" in sql for sql in queries)
    for sql in queries:
        assert not re.search(r"\b(boundary|tile_areas)\b", sql)


async def test_list_counts_all_photos_per_municipality(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    dwight = await add_municipality(db_session, "dwight")
    await add_municipality(db_session, "odell")
    db_session.add_all(
        [
            Photograph(municipality_id=pontiac.id),
            Photograph(
                municipality_id=pontiac.id, status=PhotoStatus.PUBLISHED, published_at=utc_now()
            ),
            Photograph(municipality_id=dwight.id, status=PhotoStatus.ARCHIVED),
        ]
    )
    await db_session.commit()
    await sign_in(client, admin)

    listing = await client.get("/municipalities")
    assert listing.status_code == 200
    rows = re.findall(r"<tr>(.*?)</tr>", listing.text.split("<tbody>")[1], re.S)
    assert len(rows) == 3
    for row, (name, count) in zip(rows, [("Dwight", 1), ("Odell", 0), ("Pontiac", 2)], strict=True):
        assert f">{name}</a>" in row
        assert re.search(rf"Photos</span>\s*{count}\s*</td>", row)


# Creating


async def test_the_admin_creates_pontiac_from_the_browser(
    client: AsyncClient, db_session: AsyncSession, admin: User, settings: Settings
) -> None:
    await sign_in(client, admin)
    page = await client.get("/municipalities/new")
    assert page.status_code == 200
    assert "<h1>New municipality</h1>" in page.text

    response = await create(client)
    pontiac = await by_subdomain(db_session, "pontiac")
    assert pontiac is not None
    assert (response.status_code, response.headers["location"]) == (
        303,
        f"/municipalities/{pontiac.id}",
    )
    assert (pontiac.name, pontiac.state_or_region, pontiac.country) == (
        "Pontiac",
        "Illinois",
        "US",
    )
    assert (pontiac.languages, pontiac.default_language) == (["en"], "en")
    assert (pontiac.plan, pontiac.plan_override) == (MunicipalityPlan.FREE, False)
    assert (pontiac.status, pontiac.storage_key) == (MunicipalityStatus.DRAFT, "pontiac")

    edit_page = await client.get(response.headers["location"])
    assert "Pontiac is created, as a draft." in edit_page.text
    listing = await client.get("/municipalities")
    assert f'<a href="/municipalities/{pontiac.id}">Pontiac</a>' in listing.text
    assert "pontiac.theold.town" in listing.text


@pytest.mark.parametrize(("subdomain", "key"), [("pontiac", "pontiac"), ("nul", "nul-2")])
async def test_creating_makes_the_storage_folders(
    client: AsyncClient,
    db_session: AsyncSession,
    admin: User,
    settings: Settings,
    subdomain: str,
    key: str,
) -> None:
    await sign_in(client, admin)
    response = await create(client, subdomain=subdomain)
    assert response.status_code == 303
    town = await by_subdomain(db_session, subdomain)
    assert town is not None and town.storage_key == key
    root = Path(settings.local_storage_dir)
    for folder, area in FOLDERS.items():
        assert (root / area.value / key / folder).is_dir(), folder


async def test_creating_is_recorded(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    await sign_in(client, admin)
    await create(client)
    pontiac = await by_subdomain(db_session, "pontiac")
    assert pontiac is not None
    [entry] = await entries(db_session, pontiac.id)
    assert (entry.action, entry.actor_id, entry.municipality_id) == (
        ActivityAction.CREATED,
        admin.id,
        pontiac.id,
    )
    assert entry.after is not None and entry.after["subdomain"] == "pontiac"


async def test_a_renamed_municipalitys_old_storage_key_is_not_reused(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    old = await add_municipality(db_session, "pontiac")
    old.subdomain = "pontiac-il"
    await db_session.commit()
    await sign_in(client, admin)
    await create(client)
    pontiac = await by_subdomain(db_session, "pontiac")
    assert pontiac is not None and pontiac.storage_key == "pontiac-2"


@pytest.mark.parametrize(
    ("changes", "field", "message"),
    [
        ({"name": "  "}, "name", "Enter the municipality&#39;s name."),
        ({"name": "x" * 101}, "name", "Use at most 100 characters."),
        ({"country": "XX"}, "country", "Choose a country from the list."),
        ({"subdomain": ""}, "subdomain", "Enter a subdomain."),
        ({"subdomain": "po"}, "subdomain", "Use 3 to 63 characters."),
        (
            {"subdomain": "pon_tiac"},
            "subdomain",
            "Use only letters, digits and hyphens, with no hyphen first or last.",
        ),
        (
            {"subdomain": "-pontiac"},
            "subdomain",
            "Use only letters, digits and hyphens, with no hyphen first or last.",
        ),
        (
            {"subdomain": "WWW"},
            "subdomain",
            "This subdomain is reserved for the site. Choose another.",
        ),
        ({"languages": []}, "languages", "Choose at least one language."),
        ({"languages": ["en", "xx"]}, "languages", "Choose languages from the list."),
        ({"default_language": "xx"}, "default-language", "Choose a language from the list."),
        ({"plan": "gold"}, "plan", "Choose a plan from the list."),
    ],
)
async def test_problems_are_shown_next_to_their_fields(
    client: AsyncClient,
    db_session: AsyncSession,
    admin: User,
    changes: dict[str, str | list[str]],
    field: str,
    message: str,
) -> None:
    await sign_in(client, admin)
    response = await create(client, **changes)
    assert response.status_code == 400
    assert field_errors(response.text, field) == [message]
    assert f'<a href="#{field}">{message}</a>' in response.text  # the summary
    assert 'aria-invalid="true"' in response.text
    assert await db_session.scalar(select(Municipality)) is None


async def test_a_refused_form_keeps_what_was_typed(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    response = await create(client, subdomain="Pon Tiac", description="Route <66>")
    assert 'value="pon tiac"' in response.text
    assert "Route &lt;66&gt;</textarea>" in response.text


async def test_a_subdomain_in_use_is_refused(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    await add_municipality(db_session, "pontiac")
    await sign_in(client, admin)
    response = await create(client, subdomain=" Pontiac ")
    assert response.status_code == 400
    assert field_errors(response.text, "subdomain") == [
        "Another municipality already uses this subdomain."
    ]


@pytest_asyncio.fixture
async def competing_create(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> AsyncIterator[None]:
    """Commit a competing create or rename after the request has chosen its first key."""
    assert isinstance(db_session.bind, AsyncConnection)
    async with AsyncSession(db_session.bind.engine, expire_on_commit=False) as other:
        choose = municipalities.free_storage_key
        winner: Municipality | None = None

        async def race(db: AsyncSession, subdomain: str) -> str:
            nonlocal winner
            key = await choose(db, subdomain)
            if winner is None:
                winner = await add_municipality(other, request.param)
                winner.subdomain = key
                await other.commit()
            return key

        monkeypatch.setattr(municipalities, "free_storage_key", race)
        try:
            yield
        finally:
            if winner is not None:
                await other.delete(winner)
                await other.commit()


# A duplicate create takes both values. A rename takes only the subdomain.
@pytest.mark.parametrize("competing_create", ["pontiac", "old-pontiac"], indirect=True)
async def test_subdomain_taken_during_creation_redisplays_the_form(
    client: AsyncClient, db_session: AsyncSession, admin: User, competing_create: None
) -> None:
    await sign_in(client, admin)
    response = await create(client, description="Route <66>")
    assert response.status_code == 400
    assert field_errors(response.text, "subdomain") == [
        "Another municipality already uses this subdomain."
    ]
    assert "Route &lt;66&gt;</textarea>" in response.text
    [winner] = await db_session.scalars(select(Municipality))
    assert winner.subdomain == "pontiac" and winner.description == ""
    assert await db_session.scalar(select(ActivityEntry)) is None


@pytest.mark.parametrize("competing_create", ["nul-2"], indirect=True)
async def test_storage_key_taken_during_creation_gets_a_new_suffix(
    client: AsyncClient, db_session: AsyncSession, admin: User, competing_create: None
) -> None:
    # The Windows device name "nul" and the subdomain "nul-2" both want "nul-2".
    await sign_in(client, admin)
    response = await create(client, subdomain="nul")
    assert response.status_code == 303
    town = await by_subdomain(db_session, "nul")
    assert town is not None and town.storage_key == "nul-3"
    [entry] = await entries(db_session, town.id)
    assert entry.action == ActivityAction.CREATED


async def test_the_admin_hosts_own_subdomain_is_refused(
    db_session: AsyncSession, admin: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADMIN_SUBDOMAIN", "manage")
    get_settings.cache_clear()
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://manage.theold.town") as client:
        await sign_in(client, admin)
        response = await create(client, subdomain="manage")
    assert response.status_code == 400
    assert field_errors(response.text, "subdomain") == [
        "This subdomain is reserved for the site. Choose another."
    ]


async def test_the_default_language_must_be_one_of_the_languages(
    client: AsyncClient, admin: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only English is complete, so the mismatch needs a second complete language.
    monkeypatch.setattr(
        "app.admin.municipalities.language_options",
        lambda request: [("en", "English"), ("fr", "Français")],
    )
    await sign_in(client, admin)
    response = await create(client, languages=["fr"], default_language="en")
    assert response.status_code == 400
    assert field_errors(response.text, "default-language") == [
        "Choose one of the languages ticked above."
    ]


# Editing


async def test_an_edit_is_saved_and_recorded(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    form = {**PONTIAC_FORM, "name": "City of Pontiac", "plan": "paid", "plan_override": "1"}
    response = await post_form(client, page, page, form)
    assert (response.status_code, response.headers["location"]) == (303, page)
    await db_session.refresh(pontiac)
    assert (pontiac.name, pontiac.plan, pontiac.plan_override) == (
        "City of Pontiac",
        MunicipalityPlan.PAID,
        True,
    )
    [entry] = await entries(db_session, pontiac.id)
    assert entry.action is ActivityAction.UPDATED
    assert entry.before is not None and entry.after is not None
    assert entry.after["name"] == "City of Pontiac"
    assert entry.before["name"] == "Pontiac"
    assert "subdomain" not in entry.after
    assert "Your changes to City of Pontiac are saved." in (await client.get(page)).text


async def test_stale_profile_keeps_input_without_overwriting_the_saved_description(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    older = (await client.get(page)).text
    saved = {**PONTIAC_FORM, "state_or_region": "", "description": "Saved town history"}
    assert (await post_form(client, page, page, saved)).status_code == 303

    fields = {**PONTIAC_FORM, "description": "", "csrf_token": csrf_token(older)}
    for revision in (profile_revision(older), ""):
        data = {**fields, "profile_revision": revision} if revision else fields
        response = await client.post(page, data=data)
        assert response.status_code == 409
        assert 'value="Illinois"' in response.text
        assert 'name="profile_revision"' not in response.text
    await db_session.refresh(pontiac)
    assert (pontiac.description, pontiac.state_or_region) == ("Saved town history", "")
    [entry] = await entries(db_session, pontiac.id)
    assert entry.action is ActivityAction.UPDATED


@pytest.mark.parametrize("is_admin", [True, False])
async def test_plan_change_only_conflicts_for_editors_who_can_change_it(
    client: AsyncClient, db_session: AsyncSession, admin: User, is_admin: bool
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    representative = await add_user(db_session, "rep", UserRole.REPRESENTATIVE, pontiac.id)
    await sign_in(client, admin if is_admin else representative)
    page = f"/municipalities/{pontiac.id}"
    older = (await client.get(page)).text
    pontiac.plan = MunicipalityPlan.PAID
    await db_session.commit()
    fields = {
        **PONTIAC_FORM,
        "csrf_token": csrf_token(older),
        "profile_revision": profile_revision(older),
    }
    response = await client.post(page, data=fields)
    assert response.status_code == (409 if is_admin else 303)
    await db_session.refresh(pontiac)
    assert pontiac.plan is MunicipalityPlan.PAID
    assert pontiac.description == ("" if is_admin else PONTIAC_FORM["description"])


async def test_an_edit_that_changes_nothing_records_nothing(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    form = {**PONTIAC_FORM, "state_or_region": "", "description": ""}
    await post_form(client, page, page, form)
    assert await entries(db_session, pontiac.id) == []
    assert "Nothing was changed." in (await client.get(page)).text


async def test_an_edit_with_problems_is_refused(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    response = await post_form(client, page, page, {**PONTIAC_FORM, "name": ""})
    assert response.status_code == 400
    assert field_errors(response.text, "name") == ["Enter the municipality&#39;s name."]
    await db_session.refresh(pontiac)
    assert pontiac.name == "Pontiac"

    # Map changes do not invalidate the corrected profile.
    pontiac.default_center = WKTElement("POINT(-88.63 40.88)", srid=SRID)
    pontiac.default_zoom = 12
    await db_session.commit()
    retry = {
        **PONTIAC_FORM,
        "csrf_token": csrf_token(response.text),
        "profile_revision": profile_revision(response.text),
    }
    assert (await client.post(page, data=retry)).status_code == 303
    await db_session.refresh(pontiac)
    assert (pontiac.default_zoom, pontiac.description) == (12, PONTIAC_FORM["description"])


async def test_an_unknown_municipality_is_not_found(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    assert (await client.get(f"/municipalities/{uuid.uuid4()}")).status_code == 404


# Representatives


async def test_a_representative_edits_their_municipality_but_not_its_subdomain_or_plan(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    dwight = await add_municipality(db_session, "dwight")
    here = await add_user(db_session, "here", UserRole.REPRESENTATIVE, pontiac.id)
    await sign_in(client, here)

    listing = await client.get("/municipalities")
    assert "Pontiac" in listing.text and "Dwight" not in listing.text
    assert "/municipalities/new" not in listing.text

    page = f"/municipalities/{pontiac.id}"
    edit_page = await client.get(page)
    assert 'name="subdomain"' not in edit_page.text
    assert 'name="plan"' not in edit_page.text
    assert "/archive" not in edit_page.text
    assert "/publish" not in edit_page.text
    form = {**PONTIAC_FORM, "name": "Pontiac, Illinois", "subdomain": "taken-over"}
    form |= {"plan": "paid", "plan_override": "1"}
    response = await post_form(client, page, page, form)
    assert response.status_code == 303
    await db_session.refresh(pontiac)
    assert (pontiac.name, pontiac.subdomain) == ("Pontiac, Illinois", "pontiac")
    assert (pontiac.plan, pontiac.plan_override) == (MunicipalityPlan.FREE, False)

    other = f"/municipalities/{dwight.id}"
    assert (await client.get(other)).status_code == 404
    assert (await client.get("/municipalities/new")).status_code == 404
    assert (await client.get(f"{page}/archive")).status_code == 404
    assert (await client.get(f"{page}/unpublish")).status_code == 404
    token = csrf_token(edit_page.text)
    assert (await client.post(other, data={"csrf_token": token})).status_code == 404
    for action in (
        "/municipalities/new",
        f"{page}/archive",
        f"{page}/unarchive",
        f"{page}/publish",
        f"{page}/unpublish",
    ):
        response = await client.post(action, data={"csrf_token": token, **PONTIAC_FORM})
        assert response.status_code == 404, action


# Publishing


@pytest_asyncio.fixture
async def ready_draft(db_session: AsyncSession) -> Municipality:
    pontiac = Municipality(
        name="Pontiac",
        country="US",
        subdomain="pontiac",
        description="A town on Route 66.",
        languages=["en"],
        default_language="en",
        default_center=WKTElement("POINT(-88.63 40.88)", srid=SRID),
        default_zoom=0,
        tiles_status=TilesStatus.READY,
    )
    db_session.add(pontiac)
    await db_session.commit()
    return pontiac


async def test_publish_lists_every_failed_check_and_ignores_posted_settings(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    pontiac.description = "  "
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    draft = await client.get(page)
    assert "At least one language is selected." in draft.text
    assert "disabled>Publish the municipality</button>" in draft.text
    response = await post_form(client, page, f"{page}/publish", PONTIAC_FORM)
    assert response.status_code == 400
    assert profile_revision(response.text) == profile_revision(draft.text)
    summary = response.text.split('class="error-summary__list">')[1].split("</ul>")[0]
    assert summary.count("<li>") == 3
    for problem in (
        "Set the default map view.",
        "Map tiles are not ready. Check tile generation.",
        "Add a description.",
    ):
        assert problem in draft.text and problem in summary
    await db_session.refresh(pontiac)
    assert pontiac.status is MunicipalityStatus.DRAFT and pontiac.published_at is None
    assert await entries(db_session, pontiac.id) == []


@pytest.mark.parametrize("status", [TilesStatus.PENDING, TilesStatus.RUNNING, TilesStatus.FAILED])
async def test_publish_rechecks_tiles_after_the_page_was_opened(
    client: AsyncClient,
    db_session: AsyncSession,
    admin: User,
    ready_draft: Municipality,
    status: TilesStatus,
) -> None:
    await sign_in(client, admin)
    page = f"/municipalities/{ready_draft.id}"
    token = csrf_token((await client.get(page)).text)
    ready_draft.tiles_status = status
    await db_session.commit()
    response = await client.post(f"{page}/publish", data={"csrf_token": token})
    assert response.status_code == 400
    assert "Map tiles are not ready." in response.text
    assert await entries(db_session, ready_draft.id) == []


async def status_page(client: AsyncClient, page: str, message: str) -> str:
    """The redirected page shows the confirmation once. Refreshing clears it from view."""
    first = await client.get(page)
    assert first.status_code == 200
    assert first.text.count(message) == 1
    refreshed = await client.get(page)
    assert refreshed.status_code == 200
    assert message not in refreshed.text
    return first.text


async def test_publish_and_unpublish_change_the_public_site_at_once(
    client: AsyncClient,
    public: AsyncClient,
    db_session: AsyncSession,
    admin: User,
    ready_draft: Municipality,
) -> None:
    await sign_in(client, admin)
    page = f"/municipalities/{ready_draft.id}"
    site = "https://pontiac.theold.town/"
    assert (await public.get(site)).status_code == 404
    response = await post_form(client, page, f"{page}/publish", {})
    assert (response.status_code, response.headers["location"]) == (303, page)
    await db_session.refresh(ready_draft)
    published_at = ready_draft.published_at
    assert published_at is not None and ready_draft.status is MunicipalityStatus.PUBLISHED
    published = await status_page(client, page, "Pontiac is published.")
    assert f'<a href="{site}">{site}</a>' in published
    assert f'href="{page}/unpublish"' in published
    assert f'action="{page}/publish"' not in published

    confirm = await client.get(f"{page}/unpublish")
    assert confirm.status_code == 200
    assert "<h1>Unpublish Pontiac?</h1>" in confirm.text
    assert f'action="{page}/unpublish"' in confirm.text
    live = await public.get(site)
    assert live.status_code == 200 and "<h1>Pontiac</h1>" in live.text
    assert "Preview: this site is a draft" not in live.text
    response = await client.post(f"{page}/unpublish", data={"csrf_token": csrf_token(confirm.text)})
    assert (response.status_code, response.headers["location"]) == (303, page)
    assert (await public.get(site)).status_code == 404
    await db_session.refresh(ready_draft)
    assert ready_draft.status is MunicipalityStatus.DRAFT
    assert ready_draft.published_at == published_at
    draft = await status_page(client, page, "Pontiac is now a draft.")
    assert "Changing the subdomain breaks links" in draft
    first, second = await entries(db_session, ready_draft.id)
    assert [first.action, second.action] == [ActivityAction.PUBLISHED, ActivityAction.UNPUBLISHED]
    assert first.actor_id == second.actor_id == admin.id
    assert first.after is not None and first.after["status"] == "published"
    assert second.before == {"status": "published"} and second.after == {"status": "draft"}


async def test_stale_publication_actions_leave_status_and_activity_alone(
    client: AsyncClient,
    db_session: AsyncSession,
    admin: User,
    ready_draft: Municipality,
) -> None:
    await sign_in(client, admin)
    page = f"/municipalities/{ready_draft.id}"
    assert (await client.get(f"{page}/unpublish")).headers["location"] == page
    for action in ("unpublish", "publish", "publish", "archive", "publish", "unpublish"):
        response = await post_form(client, page, f"{page}/{action}", {})
        assert (response.status_code, response.headers["location"]) == (303, page)
    await db_session.refresh(ready_draft)
    assert ready_draft.status is MunicipalityStatus.ARCHIVED
    assert [entry.action for entry in await entries(db_session, ready_draft.id)] == [
        ActivityAction.PUBLISHED,
        ActivityAction.ARCHIVED,
    ]


# Archiving


async def test_archiving_asks_first_and_is_recorded(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"

    confirm = await client.get(f"{page}/archive")
    assert confirm.status_code == 200
    assert "<h1>Archive Pontiac?</h1>" in confirm.text
    assert f'action="{page}/archive"' in confirm.text

    response = await post_form(client, f"{page}/archive", f"{page}/archive", {})
    assert (response.status_code, response.headers["location"]) == (303, page)
    await db_session.refresh(pontiac)
    assert pontiac.status is MunicipalityStatus.ARCHIVED
    assert pontiac.archived_at is not None
    [entry] = await entries(db_session, pontiac.id)
    assert entry.action is ActivityAction.ARCHIVED
    assert entry.after is not None and entry.after["status"] == "archived"
    edit_page = await status_page(client, page, "Pontiac is archived.")
    assert "Status: Archived" in edit_page

    response = await post_form(client, page, f"{page}/unarchive", {})
    assert (response.status_code, response.headers["location"]) == (303, page)
    await status_page(
        client, page, "Pontiac is unarchived. It is a draft until it is published again."
    )
    await db_session.refresh(pontiac)
    assert pontiac.status is MunicipalityStatus.DRAFT
    assert [entry.action for entry in await entries(db_session, pontiac.id)] == [
        ActivityAction.ARCHIVED,
        ActivityAction.UPDATED,
    ]


async def test_archiving_twice_changes_nothing(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    await post_form(client, page, f"{page}/archive", {})
    second = await post_form(client, page, f"{page}/archive", {})
    assert second.status_code == 303
    assert len(await entries(db_session, pontiac.id)) == 1
    # The confirmation page sends an archived municipality back to its page.
    assert (await client.get(f"{page}/archive")).headers["location"] == page


# Renaming the subdomain


async def rename(client: AsyncClient, municipality: Municipality, subdomain: str) -> Response:
    page = f"/municipalities/{municipality.id}"
    form = {**PONTIAC_FORM, "subdomain": subdomain, "confirm_rename": "1"}
    return await post_form(client, page, page, form)


async def test_renaming_a_published_municipality_needs_confirming(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await publish(db_session, pontiac)
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"

    edit_page = await client.get(page)
    assert "Changing the subdomain breaks links to the old address." in edit_page.text
    assert "for 365 days" in edit_page.text

    response = await post_form(client, page, page, {**PONTIAC_FORM, "subdomain": "pontiac-il"})
    assert response.status_code == 400
    assert field_errors(response.text, "confirm-rename") == [
        "Tick the box to confirm the new subdomain."
    ]
    await db_session.refresh(pontiac)
    assert pontiac.subdomain == "pontiac"


async def test_the_old_subdomain_redirects_after_a_rename(
    client: AsyncClient, public: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await publish(db_session, pontiac)
    await sign_in(client, admin)
    assert (await rename(client, pontiac, "pontiac-il")).status_code == 303

    await db_session.refresh(pontiac)
    assert (pontiac.subdomain, pontiac.storage_key) == ("pontiac-il", "pontiac")
    redirect = await db_session.scalar(select(SubdomainRedirect))
    assert redirect is not None and redirect.subdomain == "pontiac"
    remaining = redirect.expires_at - utc_now()
    assert timedelta(days=364) < remaining <= timedelta(days=365)

    response = await public.get("https://pontiac.theold.town/?lang=en")
    assert (response.status_code, response.headers["location"]) == (
        301,
        "https://pontiac-il.theold.town/?lang=en",
    )
    assert (await public.get("https://pontiac-il.theold.town/")).status_code == 200

    # Renamed again: both old subdomains lead to the newest.
    assert (await rename(client, pontiac, "pontiac-town")).status_code == 303
    for old in ("pontiac", "pontiac-il"):
        response = await public.get(f"https://{old}.theold.town/")
        assert response.headers["location"] == "https://pontiac-town.theold.town/", old

    # Taken back: no longer redirected.
    assert (await rename(client, pontiac, "pontiac")).status_code == 303
    assert (await public.get("https://pontiac.theold.town/")).status_code == 200
    assert (await public.get("https://pontiac-il.theold.town/")).status_code == 301


async def test_the_redirect_lasts_as_long_as_configured(
    db_session: AsyncSession, admin: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUBDOMAIN_REDIRECT_DAYS", "30")
    get_settings.cache_clear()
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    pontiac = await add_municipality(db_session, "pontiac")
    await publish(db_session, pontiac)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=ADMIN_ORIGIN) as client:
        await sign_in(client, admin)
        await rename(client, pontiac, "pontiac-il")
    redirect = await db_session.scalar(select(SubdomainRedirect))
    assert redirect is not None
    remaining = redirect.expires_at - utc_now()
    assert timedelta(days=29) < remaining <= timedelta(days=30)


async def test_an_expired_redirect_is_not_followed(
    client: AsyncClient, public: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await publish(db_session, pontiac)
    await sign_in(client, admin)
    await rename(client, pontiac, "pontiac-il")
    redirect = await db_session.scalar(select(SubdomainRedirect))
    assert redirect is not None
    redirect.expires_at = utc_now() - timedelta(seconds=1)
    await db_session.commit()
    # Nothing is at the old subdomain now.
    assert (await public.get("https://pontiac.theold.town/")).status_code == 404


async def test_renaming_a_draft_keeps_no_redirect(
    client: AsyncClient, public: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    assert "breaks links" not in (await client.get(page)).text
    response = await post_form(client, page, page, {**PONTIAC_FORM, "subdomain": "pontiac-il"})
    assert response.status_code == 303
    assert await db_session.scalar(select(SubdomainRedirect)) is None
    [entry] = await entries(db_session, pontiac.id)
    assert entry.before is not None and entry.after is not None
    assert (entry.before["subdomain"], entry.after["subdomain"]) == ("pontiac", "pontiac-il")


async def test_a_new_municipality_takes_over_a_redirected_subdomain(
    client: AsyncClient, public: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    old = await add_municipality(db_session, "pontiac")
    await publish(db_session, old)
    await sign_in(client, admin)
    await rename(client, old, "pontiac-il")
    assert (await create(client)).status_code == 303
    assert await db_session.scalar(select(SubdomainRedirect)) is None
    # The new one is a draft, hidden from the public.
    assert (await public.get("https://pontiac.theold.town/")).status_code == 404


# The public site (app/hosts.py)


async def test_public_cover_and_metadata(public: AsyncClient, db_session: AsyncSession) -> None:
    town = await add_municipality(db_session, "pontiac")
    town.description = 'Main & "Water" streets'
    other = await add_municipality(db_session, "other")
    await publish(db_session, town)
    source = ArchivalSource(name="City archives", notes="Internal notes")
    db_session.add(source)
    await db_session.flush()
    photo = Photograph(
        municipality_id=town.id,
        archival_source_id=source.id,
        title="The crossroads",
        alt_text="Two carts on Main Street",
        credit="A. Smith",
        rights_status=RightsStatus.PUBLIC_DOMAIN,
        status=PhotoStatus.PUBLISHED,
        published_at=utc_now(),
    )
    db_session.add(photo)
    await db_session.flush()
    town.cover_photo_id = photo.id
    # Stand in for the worker after publication, without queuing jobs.
    await db_session.execute(
        insert(ImageAsset).values(
            photograph_id=photo.id,
            kind=ImageKind.ORIGINAL,
            storage_key="originals/private.webp",
            received_width=800,
            received_height=600,
            stored_width=800,
            stored_height=600,
            checksum="a" * 64,
            file_size=100,
            mime_type="image/webp",
            derivative_status=DerivativeStatus.READY,
            derivative_keys={"400": "web/small.webp", "800": "web/large.webp"},
        )
    )
    await db_session.commit()
    site = "https://pontiac.theold.town/"
    page = await public.get(site + "?preview=ignored")
    assert page.status_code == 200 and "set-cookie" not in page.headers
    html = page.text
    assert "<title>Pontiac \u2013 Photo map \u2013 The Old Town</title>" in html
    assert f'<link rel="canonical" href="{site}">' in html
    assert '<meta name="description" content="Main &amp; &#34;Water&#34; streets">' in html
    assert "/media/pontiac/web/small.webp 400w, /media/pontiac/web/large.webp 800w" in html
    assert 'alt="Two carts on Main Street"' in html
    assert "City archives" in html and "A. Smith" in html and "Public domain" in html
    assert "Internal notes" not in html and "originals/" not in html
    # A stale cover selection must never expose another town's or a hidden photo.
    for owner, status in [(other.id, PhotoStatus.PUBLISHED), (town.id, PhotoStatus.DRAFT)]:
        await db_session.execute(
            update(Photograph)
            .where(Photograph.id == photo.id)
            .values(municipality_id=owner, status=status)
        )
        await db_session.commit()
        hidden = await public.get(site)
        assert hidden.status_code == 200
        assert "<picture>" not in hidden.text and "The crossroads" not in hidden.text


def forget_hosts(client: AsyncClient) -> None:
    """Clear the app's cache of municipality lookups, as the admin pages do."""
    transport = client._transport
    assert isinstance(transport, ASGITransport)
    transport.app.state.municipality_hosts.clear()  # type: ignore[attr-defined]


async def test_the_site_answers_by_the_municipalitys_state(
    public: AsyncClient, db_session: AsyncSession
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    site = "https://pontiac.theold.town/"
    assert (await public.get(site)).status_code == 404
    forget_hosts(public)

    await publish(db_session, pontiac)
    response = await public.get(site)
    assert (response.status_code, "<h1>Pontiac</h1>" in response.text) == (200, True)
    forget_hosts(public)

    pontiac.status = MunicipalityStatus.ARCHIVED
    pontiac.archived_at = utc_now()
    await db_session.commit()
    response = await public.get(site)
    assert response.status_code == 410
    assert "<h1>Site no longer available</h1>" in response.text

    assert (await public.get("https://royal-oak.theold.town/")).status_code == 404


async def test_the_cache_follows_changes_made_in_the_admin_panel(
    client: AsyncClient, public: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await publish(db_session, pontiac)
    await sign_in(client, admin)
    site = "https://pontiac.theold.town/"
    page = f"/municipalities/{pontiac.id}"
    assert (await public.get(site)).status_code == 200

    # Changed behind the admin panel's back: the cached answer stands.
    pontiac.name = "Pontiac, Illinois"
    await db_session.commit()
    assert "<h1>Pontiac</h1>" in (await public.get(site)).text

    # Archived in the admin panel: gone at once, with no restart.
    archive = await post_form(client, f"{page}/archive", f"{page}/archive", {})
    assert archive.status_code == 303
    assert (await public.get(site)).status_code == 410

    # Unarchived, it is a draft again.
    unarchive = await post_form(client, page, f"{page}/unarchive", {})
    assert unarchive.status_code == 303
    assert (await public.get(site)).status_code == 404


async def test_the_admin_previews_a_draft(
    client: AsyncClient, public: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    assert f'<a href="{page}/preview">Preview the site</a>' in (await client.get(page)).text

    response = await client.get(f"{page}/preview")
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("https://pontiac.theold.town/?preview=")

    preview = await public.get(location)
    assert preview.status_code == 200
    assert "Preview: this site is a draft" in preview.text
    assert preview.headers["X-Robots-Tag"] == "noindex"
    # Without the token, the public sees nothing.
    assert (await public.get("https://pontiac.theold.town/")).status_code == 404


async def test_preview_of_a_published_or_archived_municipality(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    await publish(db_session, pontiac)
    await sign_in(client, admin)
    page = f"/municipalities/{pontiac.id}"
    assert 'href="https://pontiac.theold.town/"' in (await client.get(page)).text
    response = await client.get(f"{page}/preview")
    assert response.headers["location"] == "https://pontiac.theold.town/"

    pontiac.status = MunicipalityStatus.ARCHIVED
    pontiac.archived_at = utc_now()
    await db_session.commit()
    assert f"{page}/preview" not in (await client.get(page)).text
    response = await client.get(f"{page}/preview")
    assert response.headers["location"] == page


async def test_only_those_who_may_edit_it_preview_a_draft(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    royal_oak = await add_municipality(db_session, "royal-oak")
    await db_session.commit()
    representative = await add_user(
        db_session, "rep", UserRole.REPRESENTATIVE, municipality_id=royal_oak.id
    )
    await sign_in(client, representative)
    assert (await client.get(f"/municipalities/{pontiac.id}/preview")).status_code == 404
    response = await client.get(f"/municipalities/{royal_oak.id}/preview")
    assert response.headers["location"].startswith("https://royal-oak.theold.town/?preview=")


# The activity log


async def test_the_activity_log_names_municipalities(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    await sign_in(client, admin)
    await create(client)
    pontiac = await by_subdomain(db_session, "pontiac")
    assert pontiac is not None
    listing = await client.get("/activity")
    assert f'<option value="{pontiac.id}">Pontiac</option>' in listing.text
    [entry] = await entries(db_session, pontiac.id)
    detail = await client.get(f"/activity/{entry.id}")
    assert f'<a href="/municipalities/{pontiac.id}">Pontiac</a>' in detail.text
