"""The account settings page: the signed-in user's own name and email, password and
sessions (`GET /account`).

Each section is its own form, posted to its own route. A change that works sends
the browser back to the page with `?done=...`, which shows what was done
(post/redirect/get, so reloading does not send the form again). A form that is
refused is shown again with each problem next to its field, and status 400.

- **Profile** (`POST /account/profile`): name and email. The email changes at once,
  without a confirmation email (none can be sent before M3.004; M5.003 adds the
  check). A changed email is recorded as `EMAIL_CHANGED`.
- **Password** (`POST /account/password`): needs the current password and a new
  one that meets the policy (`app/auth/password_policy.py`), typed twice. A wrong
  current password is recorded as `PASSWORD_CHECK_FAILED` and throttled with
  failed sign-ins for the account's email (`app/auth/throttle.py`), so a stolen
  session cannot be used to guess the password. A change is recorded as
  `PASSWORD_CHANGED`, ends every other session of the account and gives this one a
  new ID.
- **Sessions** (`POST /account/sessions/{id}/end`, `POST /account/sessions/end-others`):
  end one other session, or all of them. Recorded as `SESSIONS_ENDED`. The
  current session ends by signing out.
"""

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any

from asyncpg.exceptions import UniqueViolationError
from babel import Locale, UnknownLocaleError
from babel.dates import format_timedelta
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.admin.nav import NavItem, navigation
from app.auth import throttle, useragent
from app.auth.authorization import require_user
from app.auth.password_policy import MAX_LENGTH, describe, password_problems
from app.auth.passwords import hash_password, verify_password
from app.auth.security_events import client_ip, email_key, record_event
from app.auth.sessions import (
    active_sessions,
    current_session,
    end_other_sessions,
    end_user_session,
    rotate_session,
)
from app.config import Settings, get_settings
from app.db import get_session, utc_now
from app.hosts import SiteKind, site_route
from app.i18n import N_, current_language, gettext, translations
from app.models.security_event import SecurityEventKind
from app.models.session import UserSession
from app.models.user import DISPLAY_NAME_MAX_LENGTH, EMAIL_MAX_LENGTH, User, looks_like_email
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

ACCOUNT_PATH = "/account"

navigation.register(NavItem("account", N_("Account"), ACCOUNT_PATH))

DONE_MESSAGES = {
    "profile": N_("Your name and email are saved."),
    "password": N_("Your password is changed. You are signed out on every other device."),
    "session": N_("The session is ended. That device is signed out."),
    "sessions": N_("Every other session is ended. You are signed out on every other device."),
    "no-sessions": N_("There were no other sessions to end."),
}
"""The confirmation shown for `?done=<key>`; any other value shows none."""


FIELD_IDS = {"name": "profile-name", "email": "profile-email"}
"""Fields whose id is not their name (with `-` for `_`), for the error summary's links."""


@dataclass
class Forms:
    """What the page's forms show again after a refused post: the values typed (never
    a password) and the problems found, by field."""

    name: str | None = None
    email: str | None = None
    errors: dict[str, list[str]] = field(default_factory=dict)
    status_code: int = 200
    retry_after: int = 0

    def add(self, name: str, message: str) -> None:
        self.errors.setdefault(name, []).append(message)


def _locale(request: Request) -> Locale:
    try:
        return Locale.parse(current_language(request), sep="-")
    except (ValueError, UnknownLocaleError):
        return Locale("en")


def _ago(request: Request, moment: datetime, now: datetime) -> str:
    """How long ago `moment` was, as "5 minutes ago", in the page's language."""
    return format_timedelta(moment - now, threshold=1, add_direction=True, locale=_locale(request))


async def _page(
    request: Request,
    db: AsyncSession,
    user: User,
    session: UserSession | None,
    settings: Settings,
    forms: Forms | None = None,
    done: str | None = None,
) -> HTMLResponse:
    forms = forms or Forms()
    _ = gettext(request)
    now = utc_now()
    sessions: list[dict[str, Any]] = [
        {
            "id": found.id,
            "current": session is not None and found.id == session.id,
            "device": useragent.describe(found.user_agent, _),
            "ip": found.ip,
            "created_iso": found.created_at.isoformat(),
            "created_ago": _ago(request, found.created_at, now),
            "seen_iso": found.last_seen_at.isoformat(),
            "seen_ago": _ago(request, found.last_seen_at, now),
        }
        for found in await active_sessions(db, user, settings)
    ]
    sessions.sort(key=lambda row: not row["current"])  # this one first
    headers = {"Cache-Control": "no-store"}
    if forms.retry_after:
        headers["Retry-After"] = str(forms.retry_after)
    message = DONE_MESSAGES.get(done or "")
    return templates.TemplateResponse(
        request,
        "admin/account.html",
        {
            "user": user,
            "name": user.display_name if forms.name is None else forms.name,
            "email": user.email if forms.email is None else forms.email,
            "errors": forms.errors,
            "done": _(message) if message else None,
            "sessions": sessions,
            "others": sum(not row["current"] for row in sessions),
            "name_max": DISPLAY_NAME_MAX_LENGTH,
            "email_max": EMAIL_MAX_LENGTH,
            "password_max": MAX_LENGTH,
            "field_ids": FIELD_IDS,
        },
        status_code=forms.status_code,
        headers=headers,
    )


def _done(key: str) -> RedirectResponse:
    return RedirectResponse(f"{ACCOUNT_PATH}?done={key}", status_code=303)


@router.get(ACCOUNT_PATH, response_class=HTMLResponse)
async def account(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_user)],
    session: Annotated[UserSession | None, Depends(current_session)],
    done: str | None = None,
) -> HTMLResponse:
    return await _page(request, db, user, session, settings, done=done)


@router.post(f"{ACCOUNT_PATH}/profile", response_class=HTMLResponse)
async def save_profile(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_user)],
    session: Annotated[UserSession | None, Depends(current_session)],
    name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
) -> Response:
    _ = gettext(request)
    name, email = name.strip(), email.strip()
    forms = Forms(name=name, email=email)

    if not name:
        forms.add("name", _("Enter your name."))
    elif len(name) > DISPLAY_NAME_MAX_LENGTH:
        forms.add("name", _("Use at most %(max)d characters.") % {"max": DISPLAY_NAME_MAX_LENGTH})

    email_changed = email.lower() != user.email.lower()
    email_taken = False
    if not email:
        forms.add("email", _("Enter your email address."))
    elif len(email) > EMAIL_MAX_LENGTH:
        forms.add("email", _("Use at most %(max)d characters.") % {"max": EMAIL_MAX_LENGTH})
    elif not looks_like_email(email):
        forms.add("email", _("Enter an email address such as name@example.org."))
    elif email_changed:
        taken = await db.scalar(select(User.id).where(User.email_is(email), User.id != user.id))
        email_taken = taken is not None

    if not forms.errors and not email_taken:
        user.display_name = name
        user.email = email
        try:
            # Another account can take the address after the check. Let the
            # unique index decide before recording or notifying about a change.
            await db.flush()
        except IntegrityError as exc:
            # SQLAlchemy's asyncpg adapter raises its error from the driver's.
            driver = exc.orig.__cause__ if exc.orig is not None else None
            if not (
                isinstance(driver, UniqueViolationError)
                and driver.constraint_name == "uq_app_user_email_lower"
            ):
                raise
            await db.rollback()
            # Rollback expires both objects the form needs to render.
            await db.refresh(user)
            if session is not None:
                await db.refresh(session)
            email_taken = True

    if email_taken:
        forms.add("email", _("Another account already uses this email address."))
    if forms.errors:
        forms.status_code = 400
        return await _page(request, db, user, session, settings, forms)

    if email_changed:
        await record_event(db, SecurityEventKind.EMAIL_CHANGED, user=user, request=request)
    await db.commit()
    return _done("profile")


def _wait_message(ngettext: Callable[[str, str, int], str], wait: int) -> str:
    """How long to wait before trying again, as on the sign-in form."""
    if wait < 60:
        return ngettext(
            "Too many attempts. Try again in %(num)d second.",
            "Too many attempts. Try again in %(num)d seconds.",
            wait,
        ) % {"num": wait}
    minutes = math.ceil(wait / 60)
    return ngettext(
        "Too many attempts. Try again in %(num)d minute.",
        "Too many attempts. Try again in %(num)d minutes.",
        minutes,
    ) % {"num": minutes}


@router.post(f"{ACCOUNT_PATH}/password", response_class=HTMLResponse)
async def change_password(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_user)],
    session: Annotated[UserSession | None, Depends(current_session)],
    current_password: Annotated[str, Form()] = "",
    new_password: Annotated[str, Form()] = "",
    new_password_again: Annotated[str, Form()] = "",
) -> Response:
    _ = gettext(request)
    forms = Forms(status_code=400)

    for problem in password_problems(new_password, email=user.email):
        forms.add("new_password", describe(problem, _))
    if new_password != new_password_again:
        forms.add("new_password_again", _("The two new passwords are not the same."))

    # Guesses at the current password are throttled like sign-ins (app/auth/throttle.py).
    key, ip = email_key(user.email, settings), client_ip(request)
    await throttle.hold(db, email_key=key, ip=ip)
    if wait := await throttle.wait_seconds(db, email_key=key, ip=ip):
        await db.commit()  # nothing to save: releases the hold
        forms.add("current_password", _wait_message(translations(request).ngettext, wait))
        forms.status_code, forms.retry_after = 429, wait
        return await _page(request, db, user, session, settings, forms)

    # One Argon2id check whatever is typed; an overlong guess never matches.
    result = await verify_password(user.password_hash, current_password[:MAX_LENGTH])
    if not result.ok or len(current_password) > MAX_LENGTH:
        await record_event(
            db,
            SecurityEventKind.PASSWORD_CHECK_FAILED,
            user=user,
            request=request,
            email=user.email,
            settings=settings,
        )
        await db.commit()
        forms.add("current_password", _("The current password is incorrect."))
        return await _page(request, db, user, session, settings, forms)

    if forms.errors:
        await db.commit()  # nothing to save: releases the hold
        return await _page(request, db, user, session, settings, forms)

    user.password_hash = await hash_password(new_password)
    await record_event(db, SecurityEventKind.PASSWORD_CHANGED, user=user, request=request)
    await end_other_sessions(db, user, keep=session)
    if session is not None:
        rotate_session(request, session)
    await db.commit()
    return _done("password")


@router.post(f"{ACCOUNT_PATH}/sessions/end-others")
async def end_others(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_user)],
    session: Annotated[UserSession | None, Depends(current_session)],
) -> Response:
    ended = await end_other_sessions(db, user, keep=session)
    if not ended:
        await db.rollback()
        return _done("no-sessions")
    await record_event(db, SecurityEventKind.SESSIONS_ENDED, user=user, request=request)
    await db.commit()
    return _done("sessions")


@router.post(ACCOUNT_PATH + "/sessions/{session_id}/end")
async def end_one(
    request: Request,
    session_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_user)],
    session: Annotated[UserSession | None, Depends(current_session)],
) -> Response:
    """End another of the user's sessions. 404 for the current session (sign out
    instead) and for an ID that is not one of the user's sessions."""
    if session is not None and session_id == session.id:
        raise HTTPException(status_code=404)
    if not await end_user_session(db, user, session_id):
        await db.rollback()
        raise HTTPException(status_code=404)
    await record_event(db, SecurityEventKind.SESSIONS_ENDED, user=user, request=request)
    await db.commit()
    return _done("session")
