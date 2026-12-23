"""The account settings page (app/admin/account.py) against PostgreSQL.

Each test signs in through the real form. A second browser is a second client on
the same app; the app's database session is the test's `db_session`, so
everything is rolled back afterwards.
"""

import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import false, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import passwords, throttle
from app.auth.security_events import email_key, record_event
from app.config import get_settings
from app.db import get_session
from app.main import create_app
from app.models.security_event import SecurityEvent, SecurityEventKind
from app.models.session import UserSession
from app.models.user import User, UserRole

PASSWORD = "plum orchard by the mill race"
NEW_PASSWORD = "lantern ferry under a cold moon"
EMAIL = "admin@example.org"
SESSION = "__Host-session"
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
SAFARI = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
)

pytestmark = pytest.mark.asyncio

Browser = Callable[..., Awaitable[AsyncClient]]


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


@pytest.fixture
def app(db_session: AsyncSession) -> FastAPI:
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    return app


def token(html: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert found is not None
    return found.group(1)


@pytest_asyncio.fixture
async def browser(app: FastAPI, user: User) -> AsyncIterator[Browser]:
    """Opens a browser (a client with its own cookies) and signs it in."""
    clients: list[AsyncClient] = []

    async def open_browser(user_agent: str = FIREFOX, password: str = PASSWORD) -> AsyncClient:
        client = AsyncClient(
            transport=ASGITransport(app=app),
            base_url="https://admin.theold.town",
            headers={"User-Agent": user_agent},
        )
        clients.append(client)
        page = await client.get("/sign-in")
        form = {"csrf_token": token(page.text), "email": EMAIL, "password": password}
        response = await client.post("/sign-in", data=form)
        assert response.status_code == 303, response.text
        return client

    yield open_browser
    for client in clients:
        await client.aclose()


async def post_form(client: AsyncClient, action: str, **fields: str) -> Response:
    """Send a form from the account page, as a browser does."""
    page = await client.get("/account")
    assert page.status_code == 200
    return await client.post(action, data={"csrf_token": token(page.text), **fields})


async def events(db: AsyncSession, kind: SecurityEventKind) -> list[SecurityEvent]:
    return list((await db.scalars(select(SecurityEvent).where(SecurityEvent.kind == kind))).all())


async def sessions(db: AsyncSession) -> list[UserSession]:
    return list((await db.scalars(select(UserSession))).all())


def change_password(
    current: str = PASSWORD, new: str = NEW_PASSWORD, again: str | None = None
) -> dict[str, str]:
    return {
        "current_password": current,
        "new_password": new,
        "new_password_again": new if again is None else again,
    }


def assert_done(response: Response, key: str) -> None:
    assert (response.status_code, response.headers["location"]) == (303, f"/account?done={key}")


# The page


async def test_the_page_shows_each_section(browser: Browser) -> None:
    client = await browser()
    response = await client.get("/account")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    html = response.text
    assert 'value="Admin"' in html
    assert f'value="{EMAIL}"' in html
    # Password managers: which login, the current password, new ones to generate.
    assert re.search(r'name="username" type="email" value="[^"]+"\s+autocomplete="username"', html)
    assert re.search(
        r'name="current_password" type="password"\s+autocomplete="current-password"', html
    )
    assert len(re.findall(r'autocomplete="new-password"', html)) == 2
    for field_id in ("profile-name", "profile-email", "current-password", "new-password"):
        assert f'<label for="{field_id}">' in html
    # This session, described, with no button to end it.
    assert "Firefox on Windows" in html
    assert "This device" in html
    assert "/sessions/end-others" not in html
    assert "You are not signed in anywhere else." in html
    assert 'href="/account"' in html  # in the navigation


async def test_the_page_needs_signing_in(app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://admin.theold.town"
    ) as client:
        response = await client.get("/account")
    assert response.status_code == 303
    assert response.headers["location"] == "/sign-in?next=%2Faccount"


async def test_confirmations_are_announced(browser: Browser) -> None:
    client = await browser()
    html = (await client.get("/account?done=password")).text
    assert '<div class="form-status" role="status">' in html
    assert "Your password is changed." in html
    unknown = (await client.get("/account?done=<script>")).text
    assert "form-status" not in unknown


# Name and email


async def test_name_and_email_are_saved(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    client = await browser()
    response = await post_form(
        client, "/account/profile", name="  Rob Example ", email="Rob@Example.net"
    )
    assert_done(response, "profile")
    assert (user.display_name, user.email) == ("Rob Example", "Rob@Example.net")
    (event,) = await events(db_session, SecurityEventKind.EMAIL_CHANGED)
    assert event.user_id == user.id
    assert "Your name and email are saved." in (await client.get(response.headers["location"])).text


async def test_a_new_name_alone_is_not_a_security_event(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    client = await browser()
    assert_done(await post_form(client, "/account/profile", name="Rob", email=EMAIL), "profile")
    assert_done(
        await post_form(client, "/account/profile", name="Rob", email=EMAIL.upper()), "profile"
    )
    assert user.email == EMAIL.upper()
    assert await events(db_session, SecurityEventKind.EMAIL_CHANGED) == []


@pytest.mark.parametrize(
    ("name", "email", "message"),
    [
        ("", EMAIL, "Enter your name."),
        ("x" * 101, EMAIL, "Use at most 100 characters."),
        ("Rob", "", "Enter your email address."),
        ("Rob", "not an email", "Enter an email address such as name@example.org."),
        ("Rob", "rob@localhost", "Enter an email address such as name@example.org."),
        ("Rob", "a@exam_ple.org", "Enter an email address such as name@example.org."),
        ("Rob", "josé@example.org", "Enter an email address such as name@example.org."),
        ("Rob", "x" * 250 + "@example.org", "Use at most 254 characters."),
    ],
)
async def test_a_bad_name_or_email_is_refused(
    browser: Browser, db_session: AsyncSession, user: User, name: str, email: str, message: str
) -> None:
    client = await browser()
    response = await post_form(client, "/account/profile", name=name, email=email)
    assert response.status_code == 400
    assert message in response.text
    assert 'aria-invalid="true"' in response.text
    assert 'role="alert"' in response.text
    assert (user.display_name, user.email) == ("Admin", EMAIL)


@pytest.mark.parametrize("stale_check", [False, True])
async def test_another_accounts_email_is_refused(
    browser: Browser,
    db_session: AsyncSession,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    stale_check: bool,
) -> None:
    db_session.add(User(email="other@example.org", display_name="Other", role=UserRole.ADMIN))
    await db_session.commit()
    client = await browser()
    if stale_check:
        # The availability check misses a concurrent change. PostgreSQL still
        # enforces the real case-insensitive unique index on the update.
        monkeypatch.setattr(User, "email_is", lambda address: false())
    response = await post_form(client, "/account/profile", name="Rob", email="OTHER@example.org")
    assert response.status_code == 400
    assert "Another account already uses this email address." in response.text
    assert 'value="OTHER@example.org"' in response.text  # kept as typed
    assert 'value="Rob"' in response.text
    assert "This device" in response.text
    assert (user.display_name, user.email) == ("Admin", EMAIL)
    assert await events(db_session, SecurityEventKind.EMAIL_CHANGED) == []


async def test_an_unrelated_unique_violation_is_not_an_email_error(
    browser: Browser, db_session: AsyncSession
) -> None:
    client = await browser()
    await db_session.execute(text("CREATE UNIQUE INDEX test_user_name ON app_user (display_name)"))
    db_session.add(User(email="other@example.org", display_name="Other", role=UserRole.ADMIN))
    await db_session.commit()
    response = await post_form(client, "/account/profile", name="Other", email="free@example.org")
    assert response.status_code == 500
    assert "Another account already uses this email address." not in response.text


# Password


async def test_changing_the_password_ends_other_sessions(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    laptop = await browser()
    phone = await browser(SAFARI)
    old_cookie = laptop.cookies[SESSION]
    assert len(await sessions(db_session)) == 2

    response = await post_form(laptop, "/account/password", **change_password())
    assert_done(response, "password")
    assert user.password_hash is not None
    assert passwords.verify_password_sync(user.password_hash, NEW_PASSWORD).ok
    (event,) = await events(db_session, SecurityEventKind.PASSWORD_CHANGED)
    assert event.user_id == user.id

    # This browser stays signed in, under a new session ID; the other is signed out.
    assert laptop.cookies[SESSION] != old_cookie
    assert len(await sessions(db_session)) == 1
    assert (await laptop.get("/account")).status_code == 200
    assert (await phone.get("/account")).status_code == 303
    # The old password no longer signs in; the new one does.
    with pytest.raises(AssertionError):
        await browser(password=PASSWORD)
    await browser(password=NEW_PASSWORD)


async def test_a_wrong_current_password_is_refused(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    laptop = await browser()
    await browser(SAFARI)
    old_hash = user.password_hash
    response = await post_form(laptop, "/account/password", **change_password(current="guess"))
    assert response.status_code == 400
    assert "The current password is incorrect." in response.text
    assert 'aria-describedby="current-password-error"' in response.text
    assert '<a href="#current-password">The current password is incorrect.</a>' in response.text
    assert NEW_PASSWORD not in response.text
    assert user.password_hash == old_hash
    assert len(await sessions(db_session)) == 2
    (event,) = await events(db_session, SecurityEventKind.PASSWORD_CHECK_FAILED)
    assert event.user_id == user.id
    assert event.email_key == email_key(EMAIL, get_settings())
    assert await events(db_session, SecurityEventKind.PASSWORD_CHANGED) == []


@pytest.mark.parametrize(
    ("form", "message"),
    [
        (change_password(new="short one"), "Use at least 12 characters."),
        (change_password(new="🚂é山x" * 32 + "!"), "Use at most 128 characters."),
        (change_password(new="password1234"), "This password is too common."),
        (change_password(new=EMAIL), "Do not use your email address as your password."),
        (change_password(again=NEW_PASSWORD + "!"), "The two new passwords are not the same."),
    ],
)
async def test_a_new_password_must_meet_the_policy(
    browser: Browser, db_session: AsyncSession, user: User, form: dict[str, str], message: str
) -> None:
    client = await browser()
    old_hash = user.password_hash
    response = await post_form(client, "/account/password", **form)
    assert response.status_code == 400
    assert message in response.text
    assert user.password_hash == old_hash
    assert await events(db_session, SecurityEventKind.PASSWORD_CHANGED) == []
    assert await events(db_session, SecurityEventKind.PASSWORD_CHECK_FAILED) == []


@pytest.mark.parametrize("change_email", [False, True])
async def test_guesses_at_the_current_password_are_throttled(
    browser: Browser,
    db_session: AsyncSession,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    change_email: bool,
) -> None:
    client = await browser()
    for _ in range(throttle.EMAIL_LIMIT.free):
        failure = await record_event(
            db_session,
            SecurityEventKind.PASSWORD_CHECK_FAILED,
            user=user,
            email=EMAIL,
            settings=get_settings(),
        )
    await db_session.commit()
    monkeypatch.setattr(throttle, "utc_now", lambda: failure.occurred_at)
    if change_email:
        saved = await post_form(client, "/account/profile", name="Admin", email="new@example.org")
        assert_done(saved, "profile")
        assert user.email == "new@example.org"

    checks: list[str] = []
    monkeypatch.setattr(passwords, "_check", lambda h, p: checks.append(h) or True)

    response = await post_form(client, "/account/password", **change_password())
    assert response.status_code == 429
    assert response.headers["retry-after"] == "2"
    assert "Too many attempts. Try again in 2 seconds." in response.text
    assert checks == []  # the password was not checked
    assert await events(db_session, SecurityEventKind.PASSWORD_CHANGED) == []


async def test_failed_password_checks_slow_down_sign_in(
    browser: Browser, app: FastAPI, db_session: AsyncSession, user: User
) -> None:
    client = await browser()
    for _ in range(throttle.EMAIL_LIMIT.free):
        await post_form(client, "/account/password", **change_password(current="guess"))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://admin.theold.town"
    ) as other:
        page = await other.get("/sign-in")
        form = {"csrf_token": token(page.text), "email": EMAIL, "password": PASSWORD}
        assert (await other.post("/sign-in", data=form)).status_code == 429


# Sessions


async def test_the_sessions_are_listed(browser: Browser) -> None:
    laptop = await browser()
    await browser(SAFARI)
    html = (await laptop.get("/account")).text
    assert html.index("Firefox on Windows") < html.index("Safari on iOS")  # this one first
    assert html.count("This device") == 1
    assert html.count("/end") == 2  # one other session, and all others
    assert re.search(r'<time datetime="\d{4}-\d\d-\d\dT[^"]+">[^<]+</time>', html)
    assert "127.0.0.1" in html


async def test_ending_one_session_signs_that_browser_out(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    laptop = await browser()
    phone = await browser(SAFARI)
    phone_session = next(s for s in await sessions(db_session) if s.user_agent == "Safari on iOS")

    response = await post_form(laptop, f"/account/sessions/{phone_session.id}/end")
    assert_done(response, "session")
    assert [s.user_agent for s in await sessions(db_session)] == ["Firefox on Windows"]
    assert (await phone.get("/account")).status_code == 303
    assert (await laptop.get("/account")).status_code == 200
    (event,) = await events(db_session, SecurityEventKind.SESSIONS_ENDED)
    assert event.user_id == user.id


async def test_ending_all_other_sessions(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    laptop = await browser()
    others = [await browser(SAFARI), await browser(SAFARI)]
    assert_done(await post_form(laptop, "/account/sessions/end-others"), "sessions")
    assert len(await sessions(db_session)) == 1
    for other in others:
        assert (await other.get("/account")).status_code == 303
    assert (await laptop.get("/account")).status_code == 200
    assert len(await events(db_session, SecurityEventKind.SESSIONS_ENDED)) == 1

    # Nothing left to end: no event.
    assert_done(await post_form(laptop, "/account/sessions/end-others"), "no-sessions")
    assert len(await events(db_session, SecurityEventKind.SESSIONS_ENDED)) == 1


async def test_only_your_other_sessions_can_be_ended(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    other_user = User(email="other@example.org", display_name="Other", role=UserRole.ADMIN)
    db_session.add(other_user)
    await db_session.commit()
    laptop = await browser()
    (own,) = await sessions(db_session)
    foreign = UserSession(
        user_id=other_user.id,
        token_hash=b"\x01" * 32,
        expires_at=own.expires_at,
    )
    db_session.add(foreign)
    await db_session.commit()

    for session_id in (own.id, foreign.id, uuid.uuid4()):
        response = await post_form(laptop, f"/account/sessions/{session_id}/end")
        assert response.status_code == 404
    assert len(await sessions(db_session)) == 2
    assert await events(db_session, SecurityEventKind.SESSIONS_ENDED) == []


async def test_account_forms_need_the_csrf_token(
    browser: Browser, db_session: AsyncSession, user: User
) -> None:
    laptop = await browser()
    await browser(SAFARI)
    for action, form in [
        ("/account/profile", {"name": "Evil", "email": "evil@example.org"}),
        ("/account/password", change_password()),
        ("/account/sessions/end-others", {}),
    ]:
        assert (await laptop.post(action, data=form)).status_code == 403
    assert (user.display_name, user.email) == ("Admin", EMAIL)
    assert len(await sessions(db_session)) == 2
