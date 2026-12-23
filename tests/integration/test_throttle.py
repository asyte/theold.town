"""Sign-in throttling and security events (app/auth/throttle.py,
app/auth/security_events.py) against PostgreSQL, through the sign-in form.

The app's database session is the test's `db_session`, so everything is rolled back
afterwards. Instead of waiting, tests move the recorded events back in time.
"""

import re
from collections.abc import AsyncIterator
from datetime import timedelta
from ipaddress import ip_address

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import passwords, security_events, throttle
from app.auth.security_events import (
    OWNER_NOTIFIED,
    SECURITY_EVENT_RETENTION_DAYS,
    email_key,
    purge_old_events,
    record_event,
)
from app.config import get_settings
from app.db import get_session, utc_now
from app.main import create_app
from app.models.security_event import SecurityEvent, SecurityEventKind, SecurityEventSource
from app.models.user import User, UserRole

PASSWORD = "plum orchard by the mill race"
EMAIL = "admin@example.org"
INCORRECT = "The email or password is incorrect."
TOO_MANY = "Too many attempts."
# ASGITransport's client address; the proxy middleware trusts it, so a test can
# pass another address in X-Forwarded-For.
LOCAL_IP = ip_address("127.0.0.1")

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


async def sign_in(
    client: AsyncClient, email: str, password: str, *, from_ip: str | None = None
) -> Response:
    """Fill in and send the sign-in form, as a browser does."""
    headers = {"X-Forwarded-For": from_ip} if from_ip else {}
    page = await client.get("/sign-in")
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found is not None
    form = {"csrf_token": found.group(1), "email": email, "password": password}
    return await client.post("/sign-in", data=form, headers=headers)


async def go_back_in_time(db: AsyncSession, by: timedelta) -> None:
    """Move every event `by` into the past, as if that time had gone by."""
    await db.execute(update(SecurityEvent).values(occurred_at=SecurityEvent.occurred_at - by))
    await db.commit()


async def events(db: AsyncSession) -> list[SecurityEvent]:
    return list(await db.scalars(select(SecurityEvent).order_by(SecurityEvent.occurred_at)))


async def fail(client: AsyncClient, times: int, email: str = EMAIL) -> None:
    for _ in range(times):
        assert (await sign_in(client, email, "not the password")).status_code == 400


def assert_throttled(response: Response, seconds: int) -> None:
    """Refused with a wait of `seconds`, counted from the last failure: a second less
    if the test was slow to send the request."""
    assert response.status_code == 429
    wait = int(response.headers["retry-after"])
    assert wait in (seconds - 1, seconds)
    assert response.headers["cache-control"] == "no-store"
    unit = "second" if wait == 1 else "seconds"
    assert f"Too many attempts. Try again in {wait} {unit}." in response.text
    assert INCORRECT not in response.text
    assert "__Host-session" not in response.cookies


# --- Throttling ------------------------------------------------------------------------


async def test_the_wait_grows_with_each_failure_and_success_resets_it(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await fail(client, 4)
    await fail(client, 1)  # the fifth: no wait before it, a wait after it
    # Even the right password is refused while the wait lasts.
    assert_throttled(await sign_in(client, EMAIL, PASSWORD), 2)

    await go_back_in_time(db_session, timedelta(seconds=2))
    await fail(client, 1)
    assert_throttled(await sign_in(client, EMAIL, PASSWORD), 4)

    await go_back_in_time(db_session, timedelta(seconds=4))
    await fail(client, 1)
    assert_throttled(await sign_in(client, EMAIL, PASSWORD), 8)

    await go_back_in_time(db_session, timedelta(seconds=8))
    assert (await sign_in(client, EMAIL, PASSWORD)).status_code == 303
    # Counting starts again: four more failures earn no wait.
    client.cookies.clear()
    await go_back_in_time(db_session, timedelta(seconds=1))
    await fail(client, 4)
    assert (await sign_in(client, EMAIL, PASSWORD)).status_code == 303


async def test_refused_attempts_are_not_checked_or_counted(
    client: AsyncClient, db_session: AsyncSession, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fail(client, 5)
    checks: list[str] = []
    monkeypatch.setattr(passwords, "_check", lambda h, p: checks.append(h) or False)
    for _ in range(3):
        assert_throttled(await sign_in(client, EMAIL, PASSWORD), 2)
    assert checks == []
    assert len(await events(db_session)) == 5


async def test_unknown_emails_are_throttled_the_same_way(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await fail(client, 5, email=EMAIL)
    await fail(client, 5, email="nobody@example.org")
    known = await sign_in(client, EMAIL, PASSWORD)
    unknown = await sign_in(client, "nobody@example.org", PASSWORD)
    assert_throttled(known, 2)
    assert_throttled(unknown, 2)
    without_values = re.compile(r'value="[^"]*"')
    assert without_values.sub("", known.text) == without_values.sub("", unknown.text)


async def test_the_email_is_counted_ignoring_case(client: AsyncClient, user: User) -> None:
    await fail(client, 3, email="Admin@Example.org")
    await fail(client, 2, email=" ADMIN@example.ORG ")
    assert_throttled(await sign_in(client, EMAIL, PASSWORD), 2)


async def test_one_address_trying_many_emails_is_slowed_down(
    client: AsyncClient, user: User
) -> None:
    for n in range(throttle.IP_LIMIT.free):
        await fail(client, 1, email=f"guess{n}@example.org")
    # A new email from the same address waits; so does the real account.
    assert_throttled(await sign_in(client, "guess-new@example.org", PASSWORD), 2)
    assert_throttled(await sign_in(client, EMAIL, PASSWORD), 2)
    # Another address is not held up.
    elsewhere = await sign_in(client, EMAIL, PASSWORD, from_ip="203.0.113.9")
    assert elsewhere.status_code == 303


async def test_a_success_does_not_clear_the_address_count(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    for n in range(throttle.IP_LIMIT.free - 1):
        await fail(client, 1, email=f"guess{n}@example.org")
    assert (await sign_in(client, EMAIL, PASSWORD)).status_code == 303
    client.cookies.clear()
    await fail(client, 1, email="guess-last@example.org")
    assert_throttled(await sign_in(client, "guess-next@example.org", PASSWORD), 2)


async def test_failures_older_than_the_window_are_forgotten(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await fail(client, 5)
    await go_back_in_time(db_session, throttle.WINDOW)
    assert (await sign_in(client, EMAIL, PASSWORD)).status_code == 303


async def test_long_waits_are_given_in_minutes(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    key = email_key(EMAIL, get_settings())
    now = utc_now()
    db_session.add_all(
        SecurityEvent(
            occurred_at=now - timedelta(seconds=1),
            kind=SecurityEventKind.SIGN_IN_FAILED,
            source=SecurityEventSource.WEB,
            email_key=key,
        )
        for _ in range(12)  # wait_after(12) == 256 seconds
    )
    await db_session.commit()
    response = await sign_in(client, EMAIL, PASSWORD)
    assert response.status_code == 429
    assert 240 < int(response.headers["retry-after"]) <= 255
    assert "Too many attempts. Try again in 5 minutes." in response.text


async def test_the_wait_is_never_longer_than_the_cap(db_session: AsyncSession, user: User) -> None:
    key = email_key(EMAIL, get_settings())
    db_session.add_all(
        SecurityEvent(
            kind=SecurityEventKind.SIGN_IN_FAILED, source=SecurityEventSource.WEB, email_key=key
        )
        for _ in range(100)
    )
    await db_session.commit()
    wait = await throttle.wait_seconds(db_session, email_key=key, ip=None)
    assert 0 < wait <= throttle.EMAIL_LIMIT.max_wait


@pytest.mark.parametrize(
    "restart", [SecurityEventKind.SIGN_IN_SUCCEEDED, SecurityEventKind.PASSWORD_RESET]
)
async def test_account_wait_spans_emails_until_sign_in_or_reset(
    db_session: AsyncSession, user: User, restart: SecurityEventKind
) -> None:
    settings = get_settings()
    key = email_key(EMAIL, settings)
    for i in range(throttle.EMAIL_LIMIT.free):
        failure = await record_event(
            db_session,
            SecurityEventKind.PASSWORD_CHECK_FAILED,
            user=user,
            email="old@example.org" if i == 0 else EMAIL,
            settings=settings,
        )
    await db_session.commit()
    now = failure.occurred_at
    assert await throttle.wait_seconds(db_session, email_key=key, ip=None, now=now) == 0
    assert (
        await throttle.wait_seconds(db_session, email_key=key, ip=None, user_id=user.id, now=now)
        == 2
    )

    await record_event(db_session, restart, user=user, email=EMAIL, settings=settings)
    await db_session.commit()
    assert await throttle.wait_seconds(db_session, email_key=key, ip=None, user_id=user.id) == 0


async def test_hold_takes_the_locks(db_session: AsyncSession, user: User) -> None:
    key = email_key(EMAIL, get_settings())
    held_by_us = text(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
    )
    before = await db_session.scalar(held_by_us)
    await throttle.hold(db_session, email_key=key, ip=LOCAL_IP)
    assert await db_session.scalar(held_by_us) == before + 2  # one per email, one per address
    await throttle.hold(db_session, email_key=key, ip=LOCAL_IP, user_id=user.id)
    assert await db_session.scalar(held_by_us) == before + 3  # also one per account


# --- Security events ---------------------------------------------------------------------


async def test_sign_ins_are_recorded_without_the_email(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await sign_in(client, EMAIL, "not the password")
    await sign_in(client, "nobody@example.org", "not the password")
    await sign_in(client, EMAIL, PASSWORD, from_ip="2001:db8::7")

    wrong, unknown, success = await events(db_session)
    key = email_key(EMAIL, get_settings())
    assert (wrong.kind, wrong.user_id, wrong.email_key) == (
        SecurityEventKind.SIGN_IN_FAILED,
        user.id,
        key,
    )
    assert (unknown.kind, unknown.user_id) == (SecurityEventKind.SIGN_IN_FAILED, None)
    assert unknown.email_key not in (None, key)
    assert (success.kind, success.user_id, success.email_key) == (
        SecurityEventKind.SIGN_IN_SUCCEEDED,
        user.id,
        key,
    )
    assert [event.ip for event in (wrong, unknown, success)] == [
        LOCAL_IP,
        LOCAL_IP,
        ip_address("2001:db8::7"),
    ]
    for event in (wrong, unknown, success):
        assert event.source == SecurityEventSource.WEB
        assert event.email_key is not None and len(event.email_key) == 32
        assert b"example.org" not in event.email_key


async def test_a_deactivated_account_failure_names_the_account(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    user.is_active = False
    await db_session.commit()
    await sign_in(client, EMAIL, PASSWORD)
    (event,) = await events(db_session)
    assert (event.kind, event.user_id) == (SecurityEventKind.SIGN_IN_FAILED, user.id)


async def test_the_email_key_depends_on_the_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    first = email_key(EMAIL, get_settings())
    assert email_key(" Admin@EXAMPLE.org", get_settings()) == first
    monkeypatch.setenv("SECRET_KEY", "another-secret-key-that-is-long-enough-0000")
    get_settings.cache_clear()
    assert email_key(EMAIL, get_settings()) != first


@pytest.mark.parametrize("kind", list(SecurityEventKind))
async def test_each_kind_of_event_is_written(
    db_session: AsyncSession,
    user: User,
    kind: SecurityEventKind,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notified: list[SecurityEventKind] = []

    async def notify(owner: User, event: SecurityEvent) -> None:
        assert owner is user
        notified.append(event.kind)

    monkeypatch.setattr(security_events, "notify_owner", notify)
    # Without a request, as the recovery CLI (M1.019) records them.
    await record_event(db_session, kind, user=user)
    await db_session.commit()

    (event,) = await events(db_session)
    assert (event.kind, event.user_id, event.source) == (kind, user.id, SecurityEventSource.CLI)
    assert (event.ip, event.email_key) == (None, None)
    assert notified == ([kind] if kind in OWNER_NOTIFIED else [])


async def test_events_outlive_a_deleted_account(db_session: AsyncSession, user: User) -> None:
    await record_event(db_session, SecurityEventKind.ACCOUNT_DEACTIVATED, user=user)
    await db_session.commit()
    await db_session.delete(user)
    await db_session.commit()
    (event,) = await events(db_session)
    await db_session.refresh(event)
    assert (event.kind, event.user_id) == (SecurityEventKind.ACCOUNT_DEACTIVATED, None)


async def test_an_email_needs_the_settings(db_session: AsyncSession) -> None:
    with pytest.raises(ValueError, match="settings"):
        await record_event(db_session, SecurityEventKind.SIGN_IN_FAILED, email=EMAIL)


# --- Retention ---------------------------------------------------------------------------


async def test_old_events_are_deleted(db_session: AsyncSession, user: User) -> None:
    now = utc_now()

    def event(age: timedelta) -> SecurityEvent:
        return SecurityEvent(
            occurred_at=now - age,
            kind=SecurityEventKind.SIGN_IN_SUCCEEDED,
            source=SecurityEventSource.WEB,
            user_id=user.id,
        )

    retention = timedelta(days=SECURITY_EVENT_RETENTION_DAYS)
    recent = event(timedelta(days=1))
    just_kept = event(retention - timedelta(minutes=1))
    db_session.add_all(
        [recent, just_kept, event(retention + timedelta(minutes=1)), event(timedelta(days=400))]
    )
    await db_session.commit()

    assert await purge_old_events(db_session) == 2
    remaining = {event.id for event in await events(db_session)}
    assert remaining == {recent.id, just_kept.id}
