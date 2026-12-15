"""Signed-in users against the access rules (app/auth/authorization.py), over HTTP and
in queries. Representatives arrive in M5.001; these are made by the test.

The app's database session is the test's `db_session`, so everything is rolled back
afterwards.
"""

import re
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from fastapi import APIRouter, Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import passwords
from app.auth.authorization import (
    require_admin,
    require_municipality_access,
    require_user,
    scope_to_user,
)
from app.config import get_settings
from app.db import get_session
from app.hosts import SiteKind, site_route
from app.main import create_app
from app.models.user import User, UserRole

pytestmark = pytest.mark.asyncio

PASSWORD = "lantern by the covered bridge"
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
        display_name=name,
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


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    router = APIRouter(route_class=site_route(SiteKind.ADMIN))

    @router.get("/test/me")
    async def me(user: Annotated[User, Depends(require_user)]) -> str:
        return user.display_name

    @router.get("/test/admin-only")
    async def admin_only(user: Annotated[User, Depends(require_admin)]) -> str:
        return "admin only"

    @router.get("/test/municipalities/{municipality_id}")
    async def municipality(
        municipality_id: uuid.UUID,
        user: Annotated[User, Depends(require_municipality_access)],
    ) -> str:
        return str(municipality_id)

    app.include_router(router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://admin.theold.town") as client:
        yield client


async def sign_in(client: AsyncClient, user: User) -> None:
    page = await client.get("/sign-in")
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found is not None
    form = {"csrf_token": found.group(1), "email": user.email, "password": PASSWORD}
    assert (await client.post("/sign-in", data=form)).status_code == 303


async def status(client: AsyncClient, path: str) -> int:
    return (await client.get(path)).status_code


async def test_anonymous_visitors_are_sent_to_sign_in(client: AsyncClient) -> None:
    assert (await client.get("/")).headers["location"] == "/sign-in"
    for path in ["/test/me", "/test/admin-only", f"/test/municipalities/{HERE}"]:
        response = await client.get(path)
        assert response.status_code == 303
        assert response.headers["location"].startswith("/sign-in?next=")


async def test_the_admin_can_access_everything(client: AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    assert (await client.get("/test/me")).json() == "admin"
    assert await status(client, "/") == 200
    assert await status(client, "/test/admin-only") == 200
    assert await status(client, f"/test/municipalities/{HERE}") == 200
    assert await status(client, f"/test/municipalities/{ELSEWHERE}") == 200


async def test_a_representative_reaches_only_their_municipality(
    client: AsyncClient, representative: User
) -> None:
    await sign_in(client, representative)
    assert (await client.get("/test/me")).json() == "here"
    assert await status(client, "/") == 200
    assert (await client.get(f"/test/municipalities/{HERE}")).json() == str(HERE)
    refused = await client.get(f"/test/municipalities/{ELSEWHERE}")
    assert refused.status_code == 404
    assert "Page not found" in refused.text
    assert await status(client, "/test/admin-only") == 404


async def test_queries_are_scoped_to_the_users_municipalities(
    db_session: AsyncSession, admin: User, representative: User
) -> None:
    colleague = await add_user(db_session, "colleague", UserRole.REPRESENTATIVE, HERE)
    other = await add_user(db_session, "other", UserRole.REPRESENTATIVE, ELSEWHERE)
    everyone = {admin.id, representative.id, colleague.id, other.id}

    async def visible(user: User) -> set[uuid.UUID]:
        query = scope_to_user(select(User.id), user, User.municipality_id)
        return set((await db_session.scalars(query)).all())

    assert await visible(admin) == everyone
    assert await visible(representative) == {representative.id, colleague.id}
    assert await visible(other) == {other.id}
    other.is_active = False
    assert await visible(other) == set()
