"""Signing in and out on the admin host.

`GET /sign-in` shows the form and `POST /sign-in` checks the email and password.
Every failure gets the same message, "email or password is incorrect": an unknown
email, a wrong password, an account without a password yet (an invite not yet
accepted) and a deactivated account. Each of them runs one Argon2id check, so they
also take about as long (`app/auth/passwords.py`).

After signing in the browser goes back to `next`, the page that sent it to sign
in, if that is a path on this host (`safe_next`); otherwise to the dashboard.
"""

import logging
from typing import Annotated, cast
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.password_policy import MAX_LENGTH
from app.auth.passwords import hash_password, verify_password
from app.auth.sessions import SignInRequired, end_session, optional_user, start_session
from app.db import get_session, utc_now
from app.hosts import SiteKind, site_route
from app.models.user import EMAIL_MAX_LENGTH, User
from app.templating import templates

logger = logging.getLogger("app.auth")

router = APIRouter(route_class=site_route(SiteKind.ADMIN), include_in_schema=False)

SIGN_IN_PATH = "/sign-in"
DEFAULT_NEXT = "/"
_NEXT_MAX_LENGTH = 2048


def safe_next(value: str | None) -> str:
    """`value` if it is a path on this host, else the dashboard.

    Refuses anything that could take the browser to another site: absolute URLs,
    protocol-relative `//host`, backslashes (which browsers read as slashes),
    control characters and whitespace that browsers strip from URLs.
    """
    if not value or len(value) > _NEXT_MAX_LENGTH:
        return DEFAULT_NEXT
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return DEFAULT_NEXT
    if any(ord(char) < 0x21 or ord(char) == 0x7F for char in value):
        return DEFAULT_NEXT
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return DEFAULT_NEXT
    if parts.path == SIGN_IN_PATH:
        return DEFAULT_NEXT
    return value


def sign_in_url(next_path: str | None) -> str:
    target = safe_next(next_path)
    if target == DEFAULT_NEXT:
        return SIGN_IN_PATH
    return f"{SIGN_IN_PATH}?next={quote(target, safe='')}"


async def _redirect_to_sign_in(request: Request, exc: Exception) -> Response:
    exc = cast(SignInRequired, exc)  # registered for SignInRequired only
    return RedirectResponse(
        sign_in_url(exc.next_path), status_code=303, headers={"Cache-Control": "no-store"}
    )


def install(app: FastAPI) -> None:
    """Answer `SignInRequired` (from `current_user`) with a redirect to the form."""
    app.add_exception_handler(SignInRequired, _redirect_to_sign_in)


def _form(
    request: Request, *, email: str = "", next_path: str, error: bool = False
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "admin/sign_in.html",
        {"email": email, "next": next_path, "error": error},
        status_code=400 if error else 200,
        headers={"Cache-Control": "no-store"},
    )


@router.get(SIGN_IN_PATH, response_class=HTMLResponse)
async def sign_in_form(
    request: Request,
    user: Annotated[User | None, Depends(optional_user)],
    next: str | None = None,
) -> Response:
    target = safe_next(next)
    if user is not None:
        return RedirectResponse(target, status_code=303)
    return _form(request, next_path=target)


async def _check_credentials(db: AsyncSession, email: str, password: str) -> User | None:
    """The user these credentials sign in, or None. Always one Argon2id check."""
    user = None
    if 0 < len(email) <= EMAIL_MAX_LENGTH:
        user = await db.scalar(select(User).where(User.email_is(email)))
    password_hash = user.password_hash if user is not None else None
    if len(password) > MAX_LENGTH:
        # Never set by the policy; check the dummy hash so the time is the same.
        password_hash, password = None, password[:MAX_LENGTH]
    result = await verify_password(password_hash, password)
    if user is None or not result.ok or not user.is_active:
        return None
    if result.needs_rehash:
        user.password_hash = await hash_password(password)
    return user


@router.post(SIGN_IN_PATH, response_class=HTMLResponse)
async def sign_in(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "",
) -> Response:
    email = email.strip()
    target = safe_next(next)
    user = await _check_credentials(db, email, password)
    if user is None:
        logger.info("Sign-in failed")
        return _form(request, email=email, next_path=target, error=True)
    user.last_sign_in_at = utc_now()
    await start_session(db, request, user)
    await db.commit()
    logger.info("Signed in: user %s", user.id)
    return RedirectResponse(target, status_code=303)


@router.post("/sign-out")
async def sign_out(
    request: Request, db: Annotated[AsyncSession, Depends(get_session)]
) -> RedirectResponse:
    """End the session on the server and drop the cookie. Like every unsafe request
    on the admin host it needs the CSRF token, so another site cannot sign a user
    out. Signing out without a session does no harm."""
    await end_session(db, request)
    await db.commit()
    return RedirectResponse(SIGN_IN_PATH, status_code=303)
