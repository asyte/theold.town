"""No web route creates an account or resets a password without a session
(docs/design.md, Security: Recovery: command-line only, no web-based bypass).

Every route of the app, with every method it accepts, is sent a form full of the
fields a recovery or sign-up form would take, by a visitor without a session, on
the admin host and on the public hosts. Afterwards there must still be only the
one admin, with the password it started with, and no event saying otherwise. A
route added later is swept the same way without changing this test.

The app's database session is the test's `db_session`, so everything is rolled
back afterwards.
"""

import re

import pytest
from fastapi.routing import iter_route_contexts
from httpx import ASGITransport, AsyncClient
from routesupport import ADMIN_ORIGIN, sample_url
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.routing import Mount

from app.auth import passwords
from app.config import get_settings
from app.db import get_session
from app.main import create_app
from app.models.security_event import SecurityEvent, SecurityEventKind
from app.models.user import User, UserRole
from app.templating import STATIC_PREFIX

pytestmark = pytest.mark.asyncio

EMAIL = "admin@example.org"
PASSWORD = "plum orchard by the mill race"
TAKEOVER = "an intruder's chosen passphrase"
ORIGINS = [ADMIN_ORIGIN, "https://theold.town", "https://pontiac.theold.town"]

FORM = {
    "email": EMAIL,
    "name": "Intruder",
    "display_name": "Intruder",
    "role": "admin",
    "password": TAKEOVER,
    "password_again": TAKEOVER,
    "new_password": TAKEOVER,
    "new_password_again": TAKEOVER,
    "current_password": TAKEOVER,
}
"""What a sign-up or reset form would ask for, aimed at the admin's account."""

CHANGING = {
    SecurityEventKind.ACCOUNT_CREATED,
    SecurityEventKind.ACCOUNT_ACTIVATED,
    SecurityEventKind.PASSWORD_RESET,
    SecurityEventKind.PASSWORD_CHANGED,
    SecurityEventKind.EMAIL_CHANGED,
    SecurityEventKind.SIGN_IN_SUCCEEDED,
}


async def test_no_route_creates_an_admin_or_resets_a_password_without_a_session(
    db_session: AsyncSession,
) -> None:
    admin = User(
        email=EMAIL,
        display_name="Admin",
        role=UserRole.ADMIN,
        password_hash=passwords.hash_password_sync(PASSWORD),
    )
    db_session.add(admin)
    await db_session.commit()
    original_hash = admin.password_hash

    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session

    requests = []
    for context in iter_route_contexts(app.routes):
        if isinstance(context.original_route, Mount):
            assert context.original_route.path == STATIC_PREFIX, context.original_route
            continue
        url = sample_url(context.path_format or "", context.param_convertors)
        requests += [(method, url) for method in sorted(context.methods or ())]
    assert ("POST", "/sign-in") in requests  # the walk found the routes

    for origin in ORIGINS:
        async with AsyncClient(transport=ASGITransport(app=app), base_url=origin) as client:
            if origin == ADMIN_ORIGIN:
                # An anonymous CSRF token, so unsafe requests reach the route itself.
                page = await client.get("/sign-in")
                found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
                assert found is not None
                client.headers["X-CSRF-Token"] = found.group(1)
            for method, url in requests:
                if method in ("GET", "HEAD"):
                    await client.request(method, url, params=FORM)
                else:
                    await client.request(method, url, data=FORM)

    db_session.expire_all()
    stored = list((await db_session.scalars(select(User))).all())
    assert [user.id for user in stored] == [admin.id]
    assert stored[0].password_hash == original_hash
    assert (stored[0].email, stored[0].role, stored[0].is_active) == (EMAIL, UserRole.ADMIN, True)
    kinds = set((await db_session.scalars(select(SecurityEvent.kind))).all())
    assert not kinds & CHANGING, kinds
