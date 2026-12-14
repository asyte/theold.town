"""Routes for signing out on the admin host. Sign-in comes with M1.015."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.sessions import end_session
from app.db import get_session
from app.hosts import SiteKind, site_route

router = APIRouter(route_class=site_route(SiteKind.ADMIN), include_in_schema=False)


@router.post("/sign-out")
async def sign_out(
    request: Request, db: Annotated[AsyncSession, Depends(get_session)]
) -> RedirectResponse:
    """End the session on the server and drop the cookie. Like every unsafe request
    on the admin host it needs the CSRF token, so another site cannot sign a user
    out. Signing out without a session does no harm."""
    await end_session(db, request)
    await db.commit()
    return RedirectResponse("/", status_code=303)
