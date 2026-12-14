"""Who may open what on the admin host.

Deny by default: `admin_guard` runs before every route of the app (`app/main.py`
passes it to `FastAPI(dependencies=...)`, so it reaches every router included,
those added later too). On the admin host it sends a visitor who has not signed in
to the sign-in page, unless the route is marked `PUBLIC` (`app/auth/public.py`).
A new admin route is therefore protected without any code of its own.

Routes then say what more they need, as dependencies:

- `require_user`: any signed-in user (the admin or a representative). Use it to get
  the user; the guard has already checked there is one.
- `require_admin`: the admin only.
- `require_municipality_access`: the admin, or a representative of the
  municipality named by the route's `municipality_id` path parameter.

Queries over many municipalities' rows go through `scope_to_user` (or
`municipality_filter`), which keeps only the rows the user can see: all of them for
the admin, one municipality's for a representative.

A user who may not open a page gets 404, as for a page that does not exist: a
representative is told nothing about other municipalities or admin-only pages.
"""

import uuid
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import ColumnElement, Select, false, true
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.auth import csrf
from app.auth.public import is_public
from app.auth.sessions import current_session, current_user, sign_in_required
from app.config import Settings, get_settings
from app.db import get_session
from app.models.user import User, UserRole


async def admin_guard(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """App-wide dependency: on the admin host, every route not marked `PUBLIC` needs
    a signed-in user. Does nothing on other hosts. The session it loads is kept on
    the request, so `require_user` and the rest do not look it up again."""
    if not csrf.is_admin(request.scope) or is_public(request.scope.get("route")):
        return
    if await current_session(request, db, settings) is None:
        raise sign_in_required(request)


async def require_user(user: Annotated[User, Depends(current_user)]) -> User:
    """FastAPI dependency: the signed-in user; without one, the sign-in page."""
    return user


def _not_found() -> HTTPException:
    return HTTPException(status_code=404)


async def require_admin(user: Annotated[User, Depends(require_user)]) -> User:
    """FastAPI dependency: the signed-in user if it is the admin, otherwise 404."""
    if user.role is not UserRole.ADMIN:
        raise _not_found()
    return user


def can_access_municipality(user: User, municipality_id: uuid.UUID) -> bool:
    """Whether `user` may see and change `municipality_id`'s data."""
    if not user.is_active:
        return False
    if user.role is UserRole.ADMIN:
        return True
    return user.role is UserRole.REPRESENTATIVE and user.municipality_id == municipality_id


async def require_municipality_access(
    municipality_id: uuid.UUID, user: Annotated[User, Depends(require_user)]
) -> User:
    """FastAPI dependency for a route with a `{municipality_id}` path parameter: the
    signed-in user if they may access that municipality, otherwise 404."""
    if not can_access_municipality(user, municipality_id):
        raise _not_found()
    return user


def municipality_filter(user: User, column: Any) -> ColumnElement[bool]:
    """A `WHERE` condition keeping the rows whose `column` (a municipality ID) `user`
    can see: every row for the admin, their municipality's for a representative,
    none for anyone else."""
    if not user.is_active:
        return false()
    if user.role is UserRole.ADMIN:
        return true()
    if user.role is UserRole.REPRESENTATIVE and user.municipality_id is not None:
        condition: ColumnElement[bool] = column == user.municipality_id
        return condition
    return false()


def scope_to_user[T: tuple[Any, ...]](statement: Select[T], user: User, column: Any) -> Select[T]:
    """`statement` limited to the municipalities `user` can see, by `column`:

    scope_to_user(select(Photo), user, Photo.municipality_id)
    """
    return statement.where(municipality_filter(user, column))
