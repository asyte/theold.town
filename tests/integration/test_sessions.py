"""Server-side sessions on the admin host (app/auth/sessions.py) against PostgreSQL.

The app's database session is the test's `db_session`, so everything is rolled
back afterwards. A test route signs a user in with `start_session`, as the sign-in
form does (tested in test_sign_in.py). Without a valid session `current_user` sends
the browser to the sign-in page: 303.
"""

import hashlib
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from ipaddress import ip_address
from typing import Annotated

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import PlainTextResponse
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.csrf import csrf_token
from app.auth.public import PUBLIC
from app.auth.sessions import (
    current_session,
    current_user,
    purge_expired,
    rotate_session,
    start_session,
)
from app.config import get_settings
from app.db import get_session, utc_now
from app.hosts import SiteKind, site_route
from app.main import create_app
from app.models.municipality import MunicipalityStatus
from app.models.session import UserSession
from app.models.user import User, UserRole

SESSION = "__Host-session"
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def user(db_session: AsyncSession) -> User:
    user = User(email="admin@example.org", display_name="Admin", role=UserRole.ADMIN)
    db_session.add(user)
    await db_session.commit()
    return user


def _app(db_session: AsyncSession) -> FastAPI:
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    admin = APIRouter(route_class=site_route(SiteKind.ADMIN))

    @admin.get("/test/token", dependencies=[PUBLIC])
    async def token(request: Request) -> PlainTextResponse:
        return PlainTextResponse(csrf_token(request))

    @admin.post("/test/sign-in/{user_id}", dependencies=[PUBLIC])
    async def sign_in(
        request: Request, user_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_session)]
    ) -> PlainTextResponse:
        found = await db.get(User, user_id)
        assert found is not None
        await start_session(db, request, found)
        await db.commit()
        return PlainTextResponse("signed in")

    @admin.get("/test/me")
    async def me(user: Annotated[User, Depends(current_user)]) -> PlainTextResponse:
        return PlainTextResponse(str(user.id))

    @admin.post("/test/promote")
    async def promote(
        request: Request,
        session: Annotated[UserSession | None, Depends(current_session)],
        db: Annotated[AsyncSession, Depends(get_session)],
    ) -> PlainTextResponse:
        assert session is not None
        rotate_session(request, session)
        await db.commit()
        return PlainTextResponse("rotated")

    app.include_router(admin)
    return app


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=_app(db_session))
    async with AsyncClient(transport=transport, base_url="https://admin.theold.town") as client:
        yield client


async def post(client: AsyncClient, path: str, **headers: str) -> Response:
    """POST with the CSRF token for the client's current cookies."""
    token = (await client.get("/test/token")).text
    return await client.post(path, data={"csrf_token": token}, headers=headers)


async def sign_in(client: AsyncClient, user: User) -> str:
    response = await post(client, f"/test/sign-in/{user.id}", **{"User-Agent": FIREFOX})
    assert response.status_code == 200
    token = client.cookies.get(SESSION)
    assert token
    return token


async def sessions(db: AsyncSession) -> list[UserSession]:
    query = select(UserSession).execution_options(populate_existing=True)
    return list((await db.scalars(query)).all())


def use_cookie(client: AsyncClient, token: str) -> None:
    """Send only this session cookie from now on (a copy of an old one, say)."""
    client.cookies.clear()
    client.cookies.set(SESSION, token)


def set_cookies(response: Response) -> list[str]:
    return response.headers.get_list("set-cookie")


async def test_sign_in_starts_a_server_side_session(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await client.get("/test/token")  # the anonymous CSRF cookie, as on the sign-in page
    response = await post(client, f"/test/sign-in/{user.id}", **{"User-Agent": FIREFOX})
    session_cookie, csrf_cookie = sorted(set_cookies(response), reverse=True)
    name, _, rest = session_cookie.partition("=")
    value, *attributes = (part.strip() for part in rest.split(";"))
    assert name == SESSION
    assert sorted(attributes) == ["HttpOnly", "Path=/", "SameSite=Lax", "Secure"]
    assert csrf_cookie.startswith('__Host-csrf=""; ')  # no longer needed

    [stored] = await sessions(db_session)
    assert stored.token_hash == hashlib.sha256(value.encode()).digest()
    assert stored.user_id == user.id
    assert stored.ip == ip_address("127.0.0.1")
    assert stored.user_agent == "Firefox on Windows"
    assert stored.created_at == stored.last_seen_at
    assert stored.expires_at - stored.created_at == timedelta(hours=12)

    me = await client.get("/test/me")
    assert (me.status_code, me.text) == (200, str(user.id))


async def test_session_id_changes_after_sign_in(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    first = await sign_in(client, user)
    [old] = await sessions(db_session)
    second = await sign_in(client, user)
    [new] = await sessions(db_session)
    assert second != first
    assert new.id != old.id

    use_cookie(client, first)
    assert (await client.get("/test/me")).status_code == 303


async def test_csrf_token_changes_after_sign_in(client: AsyncClient, user: User) -> None:
    before = (await client.get("/test/token")).text
    await sign_in(client, user)
    after = (await client.get("/test/token")).text
    assert after != before
    response = await client.post("/sign-out", data={"csrf_token": before})
    assert response.status_code == 403


async def test_rotation_changes_the_id_and_keeps_the_session(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    first = await sign_in(client, user)
    [before] = await sessions(db_session)
    assert (await post(client, "/test/promote")).status_code == 200
    [after] = await sessions(db_session)
    assert client.cookies.get(SESSION) != first
    assert (after.id, after.expires_at) == (before.id, before.expires_at)
    assert (await client.get("/test/me")).status_code == 200

    use_cookie(client, first)
    assert (await client.get("/test/me")).status_code == 303


async def test_no_session_is_sent_to_sign_in(client: AsyncClient) -> None:
    response = await client.get("/test/me?x=1")
    assert response.status_code == 303
    assert response.headers["location"] == "/sign-in?next=%2Ftest%2Fme%3Fx%3D1"
    assert set_cookies(response) == []


async def test_unknown_token_is_refused_and_cleared(client: AsyncClient) -> None:
    use_cookie(client, "made-up")
    response = await client.get("/test/me")
    assert response.status_code == 303
    assert set_cookies(response)[0].startswith(f'{SESSION}=""; ')


@pytest.mark.parametrize(
    ("field", "age"),
    [
        ("last_seen_at", timedelta(minutes=60)),  # SESSION_IDLE_MINUTES
        ("expires_at", timedelta(0)),
    ],
)
async def test_idle_or_expired_session_is_rejected_and_deleted(
    client: AsyncClient, db_session: AsyncSession, user: User, field: str, age: timedelta
) -> None:
    await sign_in(client, user)
    [stored] = await sessions(db_session)
    if field == "last_seen_at":
        stored.last_seen_at = utc_now() - age
    else:
        stored.expires_at = utc_now() - age
    await db_session.commit()

    response = await client.get("/test/me")
    assert response.status_code == 303
    assert set_cookies(response)[0].startswith(f'{SESSION}=""; ')
    assert await sessions(db_session) == []


async def test_default_timeout_refreshes_activity_at_most_once_a_minute(
    client: AsyncClient, db_session: AsyncSession, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = now = utc_now()
    monkeypatch.setattr("app.auth.sessions.utc_now", lambda: now)
    await sign_in(client, user)

    now = start + timedelta(seconds=59)
    assert (await client.get("/test/me")).status_code == 200
    [stored] = await sessions(db_session)
    assert stored.last_seen_at == start

    now = start + timedelta(minutes=1)
    assert (await client.get("/test/me")).status_code == 200
    [stored] = await sessions(db_session)
    assert stored.last_seen_at == now


async def test_one_minute_timeout_counts_from_last_request(
    client: AsyncClient, db_session: AsyncSession, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "session_idle_minutes", 1)
    start = now = utc_now()
    monkeypatch.setattr("app.auth.sessions.utc_now", lambda: now)
    await sign_in(client, user)

    for seconds in (30, 59, 61, 120):
        now = start + timedelta(seconds=seconds)
        assert (await client.get("/test/me")).status_code == 200

    now += timedelta(minutes=1)
    assert (await client.get("/test/me")).status_code == 303
    assert await sessions(db_session) == []


async def test_activity_cannot_extend_absolute_lifetime(
    client: AsyncClient, db_session: AsyncSession, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "session_idle_minutes", 1)
    await sign_in(client, user)
    [stored] = await sessions(db_session)
    deadline = stored.expires_at
    stored.last_seen_at = deadline - timedelta(seconds=30)
    await db_session.commit()

    now = deadline - timedelta(seconds=1)
    monkeypatch.setattr("app.auth.sessions.utc_now", lambda: now)
    assert (await client.get("/test/me")).status_code == 200
    now = deadline
    assert (await client.get("/test/me")).status_code == 303
    assert await sessions(db_session) == []


async def test_deactivated_user_is_signed_out(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await sign_in(client, user)
    user.is_active = False
    await db_session.commit()
    assert (await client.get("/test/me")).status_code == 303
    assert await sessions(db_session) == []


async def test_sign_out_ends_the_session_on_the_server(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    token = await sign_in(client, user)
    response = await post(client, "/sign-out")
    assert (response.status_code, response.headers["location"]) == (303, "/sign-in")
    assert set_cookies(response)[0].startswith(f'{SESSION}=""; ')
    assert await sessions(db_session) == []

    use_cookie(client, token)  # a copy of the old cookie
    assert (await client.get("/test/me")).status_code == 303


async def test_sign_out_without_a_session(client: AsyncClient) -> None:
    assert (await post(client, "/sign-out")).status_code == 303


async def test_public_hosts_ignore_the_session(
    db_session: AsyncSession, client: AsyncClient, user: User
) -> None:
    pontiac = await add_municipality(db_session, "pontiac")
    pontiac.status = MunicipalityStatus.PUBLISHED
    pontiac.published_at = utc_now()
    await db_session.commit()
    token = await sign_in(client, user)
    transport = ASGITransport(app=_app(db_session))
    for host in ("theold.town", "pontiac.theold.town"):
        async with AsyncClient(transport=transport, base_url=f"https://{host}") as public:
            public.cookies.set(SESSION, token)
            response = await public.get("/")
            assert response.status_code == 200
            assert set_cookies(response) == []


async def test_deleting_a_user_deletes_their_sessions(
    client: AsyncClient, db_session: AsyncSession, user: User
) -> None:
    await sign_in(client, user)
    await db_session.delete(user)
    await db_session.commit()
    assert await sessions(db_session) == []


async def test_purge_removes_only_ended_sessions(db_session: AsyncSession, user: User) -> None:
    now = utc_now()

    def session(last_seen: timedelta, expires: timedelta) -> UserSession:
        return UserSession(
            token_hash=uuid.uuid4().bytes * 2,
            user_id=user.id,
            created_at=now - timedelta(hours=1),
            last_seen_at=now - last_seen,
            expires_at=now + expires,
        )

    live = session(timedelta(minutes=5), timedelta(hours=1))
    db_session.add_all(
        [
            live,
            session(timedelta(minutes=61), timedelta(hours=1)),  # idle
            session(timedelta(minutes=5), -timedelta(seconds=1)),  # expired
        ]
    )
    await db_session.commit()

    assert await purge_expired(db_session, get_settings()) == 2
    remaining = await db_session.scalars(select(UserSession.id))
    assert list(remaining) == [live.id]
    assert await db_session.scalar(select(func.count()).select_from(UserSession)) == 1
