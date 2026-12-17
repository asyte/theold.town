"""Signing in with an email and password (app/auth/routes.py) against PostgreSQL.

The app's database session is the test's `db_session`, so everything is rolled back
afterwards.
"""

import re
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from argon2 import PasswordHasher, Type
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import passwords
from app.config import get_settings
from app.db import get_session
from app.main import create_app
from app.models.session import UserSession
from app.models.user import User, UserRole

PASSWORD = "plum orchard by the mill race"
EMAIL = "Admin@Example.org"
INCORRECT = "The email or password is incorrect."
SESSION = "__Host-session"

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def user(db_session: AsyncSession) -> User:
    user = User(
        email=EMAIL,
        display_name="Admin",
        role=UserRole.ADMIN,
        password_hash=passwords.hash_password_sync(PASSWORD),
    )
    db_session.add(user)
    await db_session.commit()
    return user


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://admin.theold.town") as client:
        yield client


async def sign_in(client: AsyncClient, email: str, password: str, next: str = "") -> Response:
    """Fill in and send the sign-in form, as a browser does."""
    page = await client.get("/sign-in")
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found is not None
    form = {"csrf_token": found.group(1), "email": email, "password": password}
    if next:
        form["next"] = next
    return await client.post("/sign-in", data=form)


async def session_count(db: AsyncSession) -> int:
    return len((await db.scalars(select(UserSession))).all())


def spy_on_checks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the hash each Argon2id check runs against."""
    checks: list[str] = []
    real_check = passwords._check

    def spy(password_hash: str, password: str) -> bool:
        checks.append(password_hash)
        return real_check(password_hash, password)

    monkeypatch.setattr(passwords, "_check", spy)
    return checks


def assert_refused(response: Response) -> None:
    assert response.status_code == 400
    assert INCORRECT in response.text
    assert SESSION not in response.cookies
    assert PASSWORD not in response.text


async def test_the_form_suits_password_managers(client: AsyncClient) -> None:
    response = await client.get("/sign-in")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    html = response.text
    assert re.search(
        r'<input id="sign-in-email" name="email" type="email"[^>]*autocomplete="username"', html
    )
    assert re.search(r'name="password" type="password"\s+autocomplete="current-password"', html)
    assert '<label for="sign-in-email">' in html
    assert '<label for="sign-in-password">' in html
    assert INCORRECT not in html


async def test_correct_password_signs_in(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    response = await sign_in(client, "admin@example.org", PASSWORD)  # any case
    assert (response.status_code, response.headers["location"]) == (303, "/")
    assert client.cookies.get(SESSION)
    assert await session_count(db_session) == 1
    assert user.last_sign_in_at is not None

    dashboard = await client.get("/")
    assert dashboard.status_code == 200
    assert 'action="/sign-out"' in dashboard.text
    assert (await client.get("/sign-in")).headers["location"] == "/"


async def test_sign_in_then_sign_out(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await sign_in(client, EMAIL, PASSWORD)
    dashboard = await client.get("/")
    found = re.search(r'name="csrf_token" value="([^"]+)"', dashboard.text)
    assert found is not None
    response = await client.post("/sign-out", data={"csrf_token": found.group(1)})
    assert (response.status_code, response.headers["location"]) == (303, "/sign-in")
    assert await session_count(db_session) == 0
    assert (await client.get("/")).status_code == 303


async def test_wrong_password_and_unknown_email_look_the_same(
    client: AsyncClient, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    checks = spy_on_checks(monkeypatch)
    wrong = await sign_in(client, EMAIL, PASSWORD + "!")
    unknown = await sign_in(client, "nobody@example.org", PASSWORD)
    assert_refused(wrong)
    assert_refused(unknown)
    # The same page, but for the CSRF token and the email typed in.
    assert re.sub(r'value="[^"]*"', "", wrong.text) == re.sub(r'value="[^"]*"', "", unknown.text)
    # Each ran one Argon2id check with the current parameters: the same work.
    assert len(checks) == 2
    assert all(h.startswith("$argon2id$v=19$m=19456,t=2,p=1$") for h in checks)
    assert checks[0] == user.password_hash
    assert checks[1] != user.password_hash


async def test_the_email_is_kept_and_the_error_is_announced(
    client: AsyncClient, user: User
) -> None:
    html = (await sign_in(client, EMAIL, "wrong password here")).text
    assert f'value="{EMAIL}"' in html
    assert 'role="alert"' in html
    assert 'aria-invalid="true" aria-describedby="sign-in-error"' in html


async def test_account_without_a_password_cannot_sign_in(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add(User(email="invited@example.org", display_name="Invited", role=UserRole.ADMIN))
    await db_session.commit()
    checks = spy_on_checks(monkeypatch)
    for attempt in ("", PASSWORD):
        assert_refused(await sign_in(client, "invited@example.org", attempt))
    assert len(checks) == 2
    assert await session_count(db_session) == 0


async def test_deactivated_account_gets_the_same_message(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    user.is_active = False
    await db_session.commit()
    assert_refused(await sign_in(client, EMAIL, PASSWORD))


async def test_overlong_input_is_refused_the_same_way(client: AsyncClient, user: User) -> None:
    assert_refused(await sign_in(client, EMAIL, PASSWORD + "x" * 200))
    assert_refused(await sign_in(client, "x" * 300 + "@example.org", PASSWORD))


async def test_invalid_stored_email_gets_the_generic_failure(
    client: AsyncClient, user: User, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user.email = "a@exam_ple.org"
    await db_session.commit()
    checks = spy_on_checks(monkeypatch)
    assert_refused(await sign_in(client, user.email, PASSWORD))
    assert len(checks) == 1
    assert checks[0] != user.password_hash


async def test_a_hash_with_old_parameters_is_replaced(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    user.password_hash = weak.hash(PASSWORD)
    await db_session.commit()
    assert (await sign_in(client, EMAIL, PASSWORD)).status_code == 303
    assert user.password_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert passwords.verify_password_sync(user.password_hash, PASSWORD).ok


async def test_sign_in_returns_to_the_requested_page(client: AsyncClient, user: User) -> None:
    first = await client.get("/?view=recent")
    assert first.status_code == 303
    assert first.headers["location"] == "/sign-in?next=%2F%3Fview%3Drecent"
    form = await client.get(first.headers["location"])
    assert '<input type="hidden" name="next" value="/?view=recent">' in form.text
    response = await sign_in(client, EMAIL, PASSWORD, next="/?view=recent")
    assert response.headers["location"] == "/?view=recent"


@pytest.mark.parametrize(
    "target", ["https://evil.example/", "//evil.example/", "/\\evil.example", "/\t/evil.example"]
)
async def test_next_to_another_site_is_ignored(
    client: AsyncClient, user: User, target: str
) -> None:
    page = await client.get("/sign-in", params={"next": target})
    assert 'name="next" value="/"' in page.text
    response = await sign_in(client, EMAIL, PASSWORD, next=target)
    assert (response.status_code, response.headers["location"]) == (303, "/")


async def test_sign_in_needs_the_csrf_token(client: AsyncClient, user: User) -> None:
    response = await client.post("/sign-in", data={"email": EMAIL, "password": PASSWORD})
    assert response.status_code == 403
    assert SESSION not in response.cookies


async def test_sign_in_is_only_on_the_admin_host(db_session: AsyncSession) -> None:
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://pontiac.theold.town"
    ) as public:
        assert (await public.get("/sign-in")).status_code == 404
        response = await public.post("/sign-in", data={"email": EMAIL, "password": PASSWORD})
        assert response.status_code in (404, 405)
        assert not response.cookies
