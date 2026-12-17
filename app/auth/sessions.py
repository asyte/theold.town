"""Server-side sessions for the admin panel.

A session exists only on the admin host. Signing in (`start_session`, called by the
sign-in form in `app/auth/routes.py`) makes a random token, stores its hash in `user_session`
(`app/models/session.py`) and gives the token to the browser in the session cookie
(`app/auth/cookies.py`). Each request looks the token up again, so ending a session
on the server (sign-out, the recovery CLI, the account settings page) takes effect
at once.

Routes get the signed-in user with a dependency:

    @router.get("/photos")
    async def photos(user: Annotated[User, Depends(current_user)]) -> ...

`current_user` answers a request without a valid session by sending the browser to
the sign-in page (`SignInRequired`, turned into a redirect by `app/auth/routes.py`);
`optional_user` gives None instead.

A session ends when it has been idle for `SESSION_IDLE_MINUTES`, when it is
`SESSION_LIFETIME_HOURS` old, when its user is deactivated, or on sign-out. Its row
is then deleted and the browser told to drop the cookie. The session ID changes at
sign-in and whenever the user's privileges change (`rotate_session`), so a token
seen before cannot be used afterwards.

The account settings page (`app/admin/account.py`) lists a user's sessions
(`active_sessions`) and ends them (`end_user_session`, `end_other_sessions`).
"""

import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import cookies, csrf, useragent
from app.auth.security_events import client_ip
from app.config import Settings, get_settings
from app.db import get_session, utc_now
from app.models.session import UserSession
from app.models.user import User

logger = logging.getLogger("app.auth")

TOKEN_BYTES = 32
LAST_SEEN_RESOLUTION = timedelta(minutes=1)
"""Minimum time between activity writes for idle timeouts longer than a minute."""


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> bytes:
    """The SHA-256 hash stored for a token. Tokens are long and random, so a plain
    hash is enough: there is nothing to guess."""
    return hashlib.sha256(token.encode()).digest()


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _session_cookie(request: Request) -> str:
    return cookies.cookie_name(cookies.SESSION, _settings(request))


def _require_admin_host(request: Request) -> None:
    if not csrf.is_admin(request.scope):
        raise RuntimeError("sessions exist only on the admin host")


def is_expired(session: UserSession, settings: Settings, now: datetime | None = None) -> bool:
    """Whether `session` is past its lifetime or has been idle too long."""
    now = now or utc_now()
    idle = timedelta(minutes=settings.session_idle_minutes)
    return now >= session.expires_at or now - session.last_seen_at >= idle


def _issue(request: Request, session: UserSession) -> None:
    """Give `session` a new token and queue the cookie carrying it."""
    token = new_token()
    session.token_hash = hash_token(token)
    cookies.queue_cookie(request.scope, _session_cookie(request), token)


async def _delete_requested(db: AsyncSession, request: Request) -> None:
    """Delete the session named by the request's cookie, if any."""
    token = cookies.read_cookie(request.headers, _session_cookie(request))
    if token:
        await db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))


async def start_session(db: AsyncSession, request: Request, user: User) -> UserSession:
    """Sign `user` in: end the request's current session, if any, and start a new
    one with a new ID. The caller checks the credentials first and commits after."""
    _require_admin_host(request)
    settings = _settings(request)
    await _delete_requested(db, request)
    now = utc_now()
    session = UserSession(
        user_id=user.id,
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(hours=settings.session_lifetime_hours),
        ip=client_ip(request),
        user_agent=useragent.summarize(request.headers.get("user-agent")),
    )
    _issue(request, session)
    db.add(session)
    # The anonymous CSRF cookie is no longer needed: tokens now follow the session.
    cookies.queue_cookie(request.scope, cookies.cookie_name(cookies.CSRF, settings), None)
    _remember(request, session, user)
    return session


def rotate_session(request: Request, session: UserSession) -> None:
    """Give the current session a new ID, keeping its user and lifetime. Call when
    the user's privileges change; the caller commits."""
    _require_admin_host(request)
    _issue(request, session)


async def end_session(db: AsyncSession, request: Request) -> None:
    """Sign out: delete the request's session and drop the cookie. The caller commits."""
    _require_admin_host(request)
    await _delete_requested(db, request)
    cookies.queue_cookie(request.scope, _session_cookie(request), None)
    _remember(request, None, None)


async def active_sessions(db: AsyncSession, user: User, settings: Settings) -> list[UserSession]:
    """`user`'s sessions that have not ended, the most recently used first."""
    now = utc_now()
    found = await db.scalars(
        select(UserSession)
        .where(UserSession.user_id == user.id)
        .order_by(UserSession.last_seen_at.desc(), UserSession.created_at.desc())
    )
    return [session for session in found if not is_expired(session, settings, now)]


async def end_user_session(db: AsyncSession, user: User, session_id: uuid.UUID) -> bool:
    """End one of `user`'s sessions by its ID; whether there was one. The caller
    commits. Takes effect on that browser's next request."""
    result = await db.execute(
        delete(UserSession).where(UserSession.id == session_id, UserSession.user_id == user.id)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def end_other_sessions(db: AsyncSession, user: User, keep: UserSession | None) -> int:
    """End every session of `user` but `keep` (None ends them all); how many ended.
    The caller commits."""
    statement = delete(UserSession).where(UserSession.user_id == user.id)
    if keep is not None:
        statement = statement.where(UserSession.id != keep.id)
    result = await db.execute(statement)
    return int(result.rowcount)  # type: ignore[attr-defined]


async def _load(
    db: AsyncSession, request: Request, settings: Settings
) -> tuple[UserSession, User] | None:
    token = cookies.read_cookie(request.headers, _session_cookie(request))
    if not token:
        return None
    row = (
        await db.execute(
            select(UserSession, User)
            .join(User, UserSession.user_id == User.id)
            .where(UserSession.token_hash == hash_token(token))
        )
    ).one_or_none()
    now = utc_now()
    if row is None:
        cookies.queue_cookie(request.scope, _session_cookie(request), None)
        return None
    session, user = row
    if not user.is_active or is_expired(session, settings, now):
        await db.delete(session)
        await db.commit()
        cookies.queue_cookie(request.scope, _session_cookie(request), None)
        return None
    changed = False
    # With a one-minute timeout the session would expire before the first refresh.
    if settings.session_idle_minutes == 1 or now - session.last_seen_at >= LAST_SEEN_RESOLUTION:
        session.last_seen_at = now
        changed = True
    if session.flashes and request.method == "GET":
        # Shown on this page (admin/base.html), so taken off the session. Only on a
        # GET: a form post that is refused and shown again keeps them for later.
        request.state.flashes = session.flashes
        session.flashes = None
        changed = True
    if changed:
        await db.commit()
    return session, user


def _remember(request: Request, session: UserSession | None, user: User | None) -> None:
    """Keep the request's session and user on `request.state`, for the dependencies
    and the templates. `user_role` is a plain copy of the role, which templates can
    read even after a rollback has expired the user (an error page, for example)."""
    request.state.user_session = session
    request.state.user = user
    request.state.user_role = user.role if user is not None else None


async def current_session(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UserSession | None:
    """FastAPI dependency: the request's valid session, or None. Always None off the
    admin host, where no session cookie is read."""
    if not csrf.is_admin(request.scope):
        return None
    if hasattr(request.state, "user_session"):
        found: UserSession | None = request.state.user_session
        return found
    session, user = await _load(db, request, settings) or (None, None)
    _remember(request, session, user)
    return session


async def optional_user(
    request: Request,
    session: Annotated[UserSession | None, Depends(current_session)],
) -> User | None:
    """FastAPI dependency: the signed-in user, or None."""
    if session is None:
        return None
    user: User = request.state.user
    return user


class SignInRequired(Exception):
    """Raised by `current_user` without a signed-in user; answered with a redirect to
    the sign-in page, which comes back to `next` (a same-host path) afterwards."""

    def __init__(self, next_path: str | None) -> None:
        super().__init__("sign-in required")
        self.next_path = next_path


def sign_in_required(request: Request) -> SignInRequired:
    """The exception that sends the browser to sign in; a GET comes back to the same
    page afterwards."""
    next_path = None
    if request.method in ("GET", "HEAD"):
        next_path = request.url.path
        if request.url.query:
            next_path += "?" + request.url.query
    return SignInRequired(next_path)


async def current_user(
    request: Request, user: Annotated[User | None, Depends(optional_user)]
) -> User:
    """FastAPI dependency: the signed-in user. Without one, the browser is sent to
    the sign-in page; a GET comes back to the same page after signing in."""
    if user is None:
        raise sign_in_required(request)
    return user


async def purge_expired(db: AsyncSession, settings: Settings) -> int:
    """Delete every expired or idle session; how many were deleted."""
    now = utc_now()
    idle_since = now - timedelta(minutes=settings.session_idle_minutes)
    result = await db.execute(
        delete(UserSession).where(
            or_(UserSession.expires_at <= now, UserSession.last_seen_at <= idle_since)
        )
    )
    await db.commit()
    return int(result.rowcount)  # type: ignore[attr-defined]
