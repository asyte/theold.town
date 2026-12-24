"""The activity log against PostgreSQL: recording (app/activity.py) and the admin
pages (app/admin/activity.py).

Users stand in for the things later tasks will log (photos, municipalities). The
app's database session is the test's `db_session`, so everything is rolled back
afterwards.
"""

import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity, snapshot
from app.admin.activity import PAGE_SIZE
from app.auth import passwords
from app.config import get_settings
from app.db import get_session
from app.main import create_app
from app.models.activity import ActivityAction, ActivityEntry
from app.models.user import User, UserRole

pytestmark = pytest.mark.asyncio

PASSWORD = "copper kettle on the station stove"
HERE = uuid.uuid4()
ELSEWHERE = uuid.uuid4()


@pytest_asyncio.fixture(autouse=True)
async def municipalities(db_session: AsyncSession) -> None:
    """The municipalities `HERE` and `ELSEWHERE` point at."""
    await add_municipality(db_session, "here", HERE)
    await add_municipality(db_session, "elsewhere", ELSEWHERE)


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
async def admin(db_session: AsyncSession) -> User:
    return await add_user(db_session, "admin", UserRole.ADMIN)


@pytest_asyncio.fixture
async def representative(db_session: AsyncSession) -> User:
    return await add_user(db_session, "here", UserRole.REPRESENTATIVE, HERE)


async def entries(db: AsyncSession) -> list[ActivityEntry]:
    found = await db.scalars(select(ActivityEntry).order_by(ActivityEntry.created_at))
    return list(found.all())


# Recording


async def test_a_new_thing_is_recorded_with_every_field(
    db_session: AsyncSession, admin: User
) -> None:
    user = User(
        email="new@example.org",
        display_name="New",
        role=UserRole.REPRESENTATIVE,
        municipality_id=HERE,
        password_hash="$argon2id$secret",
    )
    db_session.add(user)
    entry = await record_activity(db_session, ActivityAction.CREATED, user, actor=admin)
    await db_session.commit()

    assert entry is not None
    [saved] = await entries(db_session)
    assert saved.id == entry.id
    assert (saved.actor_id, saved.action) == (admin.id, ActivityAction.CREATED)
    assert (saved.entity_type, saved.entity_id) == ("app_user", user.id)
    assert saved.municipality_id == HERE  # from the entity
    # Python reads both JSON null and SQL NULL as None.
    assert await db_session.scalar(text("SELECT before IS NULL FROM activity_entry"))
    assert saved.after == {
        "id": str(user.id),
        "email": "new@example.org",
        "display_name": "New",
        "role": "representative",
        "municipality_id": str(HERE),
        "is_active": True,
    }


async def test_an_edit_records_only_the_changed_fields(
    db_session: AsyncSession, admin: User, representative: User
) -> None:
    before = snapshot(representative)
    representative.display_name = "Here and there"
    representative.password_hash = "$argon2id$other"
    await record_activity(
        db_session, ActivityAction.UPDATED, representative, actor=admin, before=before
    )
    await db_session.commit()

    [saved] = await entries(db_session)
    assert saved.before == {"display_name": "Here"}
    assert saved.after == {"display_name": "Here and there"}


async def test_an_edit_that_changed_nothing_is_not_recorded(
    db_session: AsyncSession, admin: User, representative: User
) -> None:
    before = snapshot(representative)
    representative.password_hash = "$argon2id$other"  # never logged
    result = await record_activity(
        db_session, ActivityAction.UPDATED, representative, actor=admin, before=before
    )
    await db_session.commit()
    assert result is None
    assert await entries(db_session) == []


async def test_a_deletion_keeps_every_field_and_outlives_the_row(
    db_session: AsyncSession, representative: User
) -> None:
    await record_activity(db_session, ActivityAction.DELETED, representative, actor=None)
    await db_session.delete(representative)
    await db_session.commit()

    [saved] = await entries(db_session)
    assert saved.actor_id is None  # the system or the command line
    assert saved.before is not None and saved.before["display_name"] == "Here"
    assert await db_session.scalar(text("SELECT after IS NULL FROM activity_entry"))


async def test_the_municipality_can_be_given(db_session: AsyncSession, admin: User) -> None:
    await record_activity(
        db_session, ActivityAction.PUBLISHED, admin, actor=admin, municipality_id=ELSEWHERE
    )
    await db_session.commit()
    [saved] = await entries(db_session)
    assert saved.municipality_id == ELSEWHERE


async def test_a_change_that_rolls_back_leaves_no_entry(
    db_session: AsyncSession, admin: User, representative: User
) -> None:
    before = snapshot(representative)
    representative.display_name = "Kept"
    await record_activity(
        db_session, ActivityAction.UPDATED, representative, actor=admin, before=before
    )
    await db_session.commit()

    before = snapshot(representative)
    representative.display_name = "Rolled back"
    await record_activity(
        db_session, ActivityAction.UPDATED, representative, actor=admin, before=before
    )
    await db_session.flush()  # the entry reached the database inside the transaction
    await db_session.rollback()

    [saved] = await entries(db_session)
    assert saved.after == {"display_name": "Kept"}
    await db_session.refresh(representative)
    assert representative.display_name == "Kept"


async def test_an_entity_not_in_the_session_is_refused(
    db_session: AsyncSession, admin: User
) -> None:
    with pytest.raises(ValueError, match="add the entity"):
        await record_activity(
            db_session, ActivityAction.CREATED, User(email="x@example.org"), actor=admin
        )


# The pages


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app: FastAPI = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://admin.theold.town") as client:
        yield client


async def sign_in(client: AsyncClient, user: User) -> None:
    page = await client.get("/sign-in")
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found is not None
    form = {"csrf_token": found.group(1), "email": user.email, "password": PASSWORD}
    assert (await client.post("/sign-in", data=form)).status_code == 303


def add_entry(
    db: AsyncSession,
    *,
    actor: User | None,
    action: ActivityAction = ActivityAction.UPDATED,
    entity_type: str = "photo",
    municipality_id: uuid.UUID | None = HERE,
    created_at: datetime | None = None,
    before: dict[str, object] | None = None,
    after: dict[str, object] | None = None,
) -> ActivityEntry:
    entry = ActivityEntry(
        created_at=created_at or datetime(2026, 12, 10, 12, tzinfo=UTC),
        actor_id=actor.id if actor else None,
        municipality_id=municipality_id,
        action=action,
        entity_type=entity_type,
        entity_id=uuid.uuid4(),
        before=before,
        after=after,
    )
    db.add(entry)
    return entry


def shown(html: str) -> set[str]:
    """The IDs of the entries listed on the page."""
    return set(re.findall(r'href="/activity/([0-9a-f-]{36})"', html))


@pytest_asyncio.fixture
async def logged(db_session: AsyncSession, admin: User, representative: User) -> dict[str, str]:
    """Five entries that differ in one way each from the first."""
    found = {
        "base": add_entry(db_session, actor=admin),
        "elsewhere": add_entry(db_session, actor=admin, municipality_id=ELSEWHERE),
        "representative": add_entry(db_session, actor=representative),
        "system": add_entry(db_session, actor=None, action=ActivityAction.PUBLISHED),
        "album": add_entry(
            db_session,
            actor=admin,
            entity_type="album",
            created_at=datetime(2026, 11, 30, 23, 59, tzinfo=UTC),
        ),
    }
    await db_session.commit()
    return {name: str(entry.id) for name, entry in found.items()}


async def test_the_admin_sees_every_entry(
    client: AsyncClient, admin: User, logged: dict[str, str]
) -> None:
    await sign_in(client, admin)
    response = await client.get("/activity")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert shown(response.text) == set(logged.values())
    assert "5 entries" in response.text
    assert "System or command line" in response.text
    assert '<a href="/activity" aria-current="page">Activity log</a>' in response.text  # nav


async def test_selected_municipality_limits_entries_and_filter_options(
    client: AsyncClient,
    db_session: AsyncSession,
    admin: User,
    representative: User,
    logged: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unassigned = add_entry(db_session, actor=admin, municipality_id=None)
    await db_session.commit()
    await sign_in(client, admin)
    token = re.search(r'name="csrf_token" value="([^"]+)"', (await client.get("/")).text)
    assert token
    client.headers["X-CSRF-Token"] = token.group(1)
    assert (
        await client.post("/municipality", data={"municipality": str(ELSEWHERE)})
    ).status_code == 303

    page = await client.get(f"/activity?municipality={HERE}")
    assert page.status_code == 200
    assert shown(page.text) == {logged["elsewhere"]}
    assert "1 entry" in page.text
    assert 'id="filter-municipality"' not in page.text
    assert f'<option value="{representative.id}"' not in page.text
    assert '<option value="album"' not in page.text
    assert not shown((await client.get("/activity?entity=album")).text)
    assert (await client.get(f"/activity/{logged['elsewhere']}")).status_code == 200
    for entry_id in (logged["base"], unassigned.id):
        assert (await client.get(f"/activity/{entry_id}")).status_code == 404

    await client.post("/municipality", data={"municipality": str(HERE)})
    monkeypatch.setattr("app.admin.activity.PAGE_SIZE", 2)
    first = await client.get("/activity?municipality=invalid&entity=photo")
    assert first.status_code == 200
    assert "3 entries" in first.text
    assert 'href="?entity=photo&amp;page=2" rel="next"' in first.text
    second = await client.get("/activity?entity=photo&page=2")
    assert shown(first.text) | shown(second.text) == {
        logged["base"],
        logged["representative"],
        logged["system"],
    }


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (f"municipality={ELSEWHERE}", {"elsewhere"}),
        ("actor=system", {"system"}),
        ("entity=album", {"album"}),
        ("action=published", {"system"}),
        ("to=2026-11-30", {"album"}),  # the end date is included
        ("from=2026-12-01", {"base", "elsewhere", "representative", "system"}),
        ("from=2026-12-01&to=2026-12-01", set()),
        ("entity=album&action=published", set()),
    ],
)
async def test_filters(
    client: AsyncClient, admin: User, logged: dict[str, str], query: str, expected: set[str]
) -> None:
    await sign_in(client, admin)
    response = await client.get(f"/activity?{query}")
    assert response.status_code == 200
    assert shown(response.text) == {logged[name] for name in expected}


async def test_end_date_includes_the_last_microsecond_even_at_the_maximum_date(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    midnight = datetime(2026, 12, 1, tzinfo=UTC)
    last = add_entry(db_session, actor=admin, created_at=midnight - timedelta(microseconds=1))
    following = add_entry(db_session, actor=admin, created_at=midnight)
    maximum = add_entry(db_session, actor=admin, created_at=datetime.max.replace(tzinfo=UTC))
    await db_session.commit()
    await sign_in(client, admin)

    response = await client.get("/activity?to=2026-11-30")
    assert response.status_code == 200
    assert shown(response.text) == {str(last.id)}

    response = await client.get("/activity?to=9999-12-31")
    assert response.status_code == 200
    assert shown(response.text) == {str(last.id), str(following.id), str(maximum.id)}


async def test_the_actor_filter(
    client: AsyncClient, admin: User, representative: User, logged: dict[str, str]
) -> None:
    await sign_in(client, admin)
    response = await client.get(f"/activity?actor={representative.id}")
    assert shown(response.text) == {logged["representative"]}
    # The choices are the people found in the log.
    assert f'<option value="{representative.id}" selected>Here</option>' in response.text
    assert f'<option value="{admin.id}">Admin</option>' in response.text


async def test_unreadable_filters_are_reported_and_not_applied(
    client: AsyncClient, admin: User, logged: dict[str, str]
) -> None:
    await sign_in(client, admin)
    response = await client.get("/activity?municipality=nope&from=yesterday&entity=album")
    assert response.status_code == 400
    assert 'id="filter-municipality-error"' in response.text
    assert "Enter a date such as 2026-12-31." in response.text
    assert shown(response.text) == {logged["album"]}

    response = await client.get("/activity?from=2026-12-02&to=2026-12-01")
    assert response.status_code == 400
    assert "The end date is before the start date." in response.text


async def test_the_list_is_paginated(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    added = [
        add_entry(db_session, actor=admin, created_at=start + timedelta(minutes=minute))
        for minute in range(PAGE_SIZE + 5)
    ]
    await db_session.commit()
    newest_first = [str(entry.id) for entry in reversed(added)]
    await sign_in(client, admin)

    first = await client.get("/activity?entity=photo")
    assert shown(first.text) == set(newest_first[:PAGE_SIZE])
    assert "Page 1 of 2" in first.text
    assert 'href="?entity=photo&amp;page=2" rel="next"' in first.text

    second = await client.get("/activity?entity=photo&page=2")
    assert shown(second.text) == set(newest_first[PAGE_SIZE:])
    assert 'href="?entity=photo&amp;page=1" rel="prev"' in second.text
    # A page past the end shows the last one.
    assert shown((await client.get("/activity?page=9")).text) == shown(second.text)


async def test_the_detail_shows_the_changes(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    entry = add_entry(
        db_session,
        actor=admin,
        before={"title": "Main Street", "year": 1910, "note": None},
        after={"title": "Main Street, looking north", "year": 1912, "note": "Postcard"},
    )
    await db_session.commit()
    await sign_in(client, admin)

    response = await client.get(f"/activity/{entry.id}")
    assert response.status_code == 200
    html = response.text
    assert "<h1>Edited: photo</h1>" in html
    assert "<del>Main Street</del>" in html
    assert "<ins>Main Street, looking north</ins>" in html
    assert "<del>1910</del>" in html and "<ins>1912</ins>" in html
    assert "(empty)" in html and "<ins>Postcard</ins>" in html
    assert ">Admin<" in html


async def test_a_new_things_detail_has_no_before_column(
    client: AsyncClient, db_session: AsyncSession, admin: User
) -> None:
    entry = add_entry(
        db_session, actor=admin, action=ActivityAction.CREATED, after={"title": "Mill"}
    )
    await db_session.commit()
    await sign_in(client, admin)
    html = (await client.get(f"/activity/{entry.id}")).text
    assert "<ins>Mill</ins>" in html
    assert ">Before<" not in html


async def test_an_unknown_entry_is_not_found(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    assert (await client.get(f"/activity/{uuid.uuid4()}")).status_code == 404


async def test_the_log_is_the_admins_alone(
    client: AsyncClient, representative: User, logged: dict[str, str]
) -> None:
    await sign_in(client, representative)
    assert (await client.get("/activity")).status_code == 404
    assert (await client.get(f"/activity/{logged['representative']}")).status_code == 404
    home = await client.get("/")
    assert 'href="/activity"' not in home.text


async def test_signing_in_is_needed(client: AsyncClient, logged: dict[str, str]) -> None:
    for path in ["/activity", f"/activity/{logged['base']}"]:
        response = await client.get(path)
        assert response.status_code == 303
        assert response.headers["location"].startswith("/sign-in")
