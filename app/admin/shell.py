"""The admin panel shell: what every admin page shares besides the navigation
(`app/admin/nav.py`).

- **Municipality switcher.** Admins start on the main dashboard and can choose
  a municipality to work on. The choice is kept on their session
  (`UserSession.municipality_id`) and read by pages with `current_municipality_id`.
  A representative works on their assigned municipality and sees no
  switcher. `load_shell`, an app-wide dependency, puts the choices and the current
  one on `request.state` for `admin/base.html`.
- **Flash messages.** `flash(request, text)` keeps a message on the session, to be
  shown on the next page the browser opens (usually the one a form post redirects
  to). It is saved with the caller's commit, so a change rolled back leaves no
  message. `show_flashes` clears the messages only after a GET renders the
  `role="status"` region in `admin/base.html`.
- **Confirmation pages.** A destructive action is a POST from a page that says what
  will happen (`confirmation_page`), never a JavaScript `confirm()`.

Form fields, error summaries, buttons, sortable table headers and pagination are
Jinja macros in `app/templates/admin/macros.html`.
"""

import uuid
from collections import Counter
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.auth import csrf
from app.auth.authorization import can_access_municipality, require_user, scope_to_user
from app.auth.routes import safe_next
from app.db import get_session
from app.hosts import SiteKind, site_route
from app.models.municipality import Municipality
from app.models.session import UserSession
from app.models.user import User, UserRole
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

SWITCH_PATH = "/municipality"

FlashKind = Literal["success", "info", "error"]


@dataclass(frozen=True)
class MunicipalityChoice:
    id: uuid.UUID
    label: str


async def municipality_choices(db: AsyncSession, user: User) -> list[MunicipalityChoice]:
    """Qualify repeated names only among the municipalities this user can see."""
    statement = scope_to_user(
        select(Municipality.id, Municipality.name, Municipality.subdomain), user, Municipality.id
    ).order_by(Municipality.name, Municipality.subdomain)
    # Native select options collapse whitespace in their visible text.
    towns = [
        (id, " ".join(name.split()), subdomain)
        for id, name, subdomain in await db.execute(statement)
    ]
    counts = Counter(name for _, name, _ in towns)
    return [
        MunicipalityChoice(id, f"{name} ({subdomain})" if counts[name] > 1 else name)
        for id, name, subdomain in towns
    ]


async def load_shell(request: Request, db: Annotated[AsyncSession, Depends(get_session)]) -> None:
    """App-wide dependency (after `admin_guard`): on the admin host, with a signed-in
    user, put the switcher's choices (`municipalities`) and the current choice
    (`municipality_choice`) on `request.state`. Skip streamed files, which never
    render navigation."""
    if not csrf.is_admin(request.scope):
        return
    route = request.scope.get("route")
    if isinstance(route, APIRoute) and route.response_class is StreamingResponse:
        return
    user: User | None = getattr(request.state, "user", None)
    session: UserSession | None = getattr(request.state, "user_session", None)
    if user is None or session is None:
        return
    choices = await municipality_choices(db, user)
    request.state.municipalities = choices
    chosen = session.municipality_id if user.role == UserRole.ADMIN else user.municipality_id
    request.state.municipality_choice = next((c for c in choices if c.id == chosen), None)


def current_municipality_id(request: Request) -> uuid.UUID | None:
    """The municipality the signed-in user is working on, or None (no choice made,
    or none to choose from). Check access again before using it to change data."""
    choice: MunicipalityChoice | None = getattr(request.state, "municipality_choice", None)
    return choice.id if choice else None


@router.post(SWITCH_PATH)
async def switch_municipality(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_user)],
    municipality: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "",
) -> Response:
    """Return to the current page for a municipality or the dashboard for Admin."""
    session: UserSession = request.state.user_session
    if not municipality:
        if user.role != UserRole.ADMIN:
            raise HTTPException(status_code=404)
        session.municipality_id = None
        await db.commit()
        return RedirectResponse("/", status_code=303)
    try:
        chosen = uuid.UUID(municipality)
    except ValueError:
        raise HTTPException(status_code=404) from None
    choices = getattr(request.state, "municipalities", [])
    if chosen not in {choice.id for choice in choices} or not can_access_municipality(user, chosen):
        raise HTTPException(status_code=404)
    session.municipality_id = chosen
    await db.commit()
    return RedirectResponse(safe_next(next), status_code=303)


def flash(request: Request, text: str, kind: FlashKind = "success") -> None:
    """Show `text` (already translated) on the next page this browser opens. Saved
    with the caller's commit. Does nothing without a session."""
    session: UserSession | None = getattr(request.state, "user_session", None)
    if session is None:
        return
    # A new list, so SQLAlchemy sees the change.
    session.flashes = [*(session.flashes or []), {"kind": kind, "text": text}]


async def show_flashes(
    request: Request, db: Annotated[AsyncSession, Depends(get_session)]
) -> AsyncIterator[None]:
    """Only a rendered admin page takes messages. A refused POST keeps them too."""
    session: UserSession | None = getattr(request.state, "user_session", None)
    if request.method != "GET" or session is None or not session.flashes:
        yield
        return

    pending = session.flashes
    shown = False

    def take_flashes() -> list[dict[str, str]]:
        nonlocal shown
        shown = True
        return pending

    request.state.take_flashes = take_flashes
    try:
        yield
    finally:
        del request.state.take_flashes

    if not shown:
        return
    # Another tab may have saved a change while this page was rendering.
    # Remove only the messages the page showed, keeping any appended since.
    current = await db.get(UserSession, session.id, with_for_update=True, populate_existing=True)
    if current and current.flashes and current.flashes[: len(pending)] == pending:
        current.flashes = current.flashes[len(pending) :] or None
        await db.commit()


def confirmation_page(
    request: Request,
    *,
    title: str,
    message: str,
    action: str,
    confirm_label: str,
    cancel_url: str,
    fields: Mapping[str, str] | None = None,
    details: list[str] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """A page asking the user to confirm a destructive action: `title` as its
    heading, `message` and optional `details` (a list) saying what will happen, a
    button (`confirm_label`) that posts `fields` to `action`, and a link back to
    `cancel_url`. Texts are already translated."""
    return templates.TemplateResponse(
        request,
        "admin/confirm.html",
        {
            "title": title,
            "message": message,
            "details": details or [],
            "action": action,
            "confirm_label": confirm_label,
            "cancel_url": cancel_url,
            "fields": dict(fields or {}),
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )
