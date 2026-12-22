"""The admin panel's dashboard (`GET /`). Admin routes answer only on the admin host
(`admin.BASE_DOMAIN`).

Every page needs a signed-in user without any code of its own: `admin_guard`
(`app/auth/authorization.py`) sends anyone else to the sign-in page. Take the user
with `require_user`, and narrow access with `require_admin` or
`require_municipality_access`.

A new admin feature adds its navigation link with `navigation.register(...)`
(`app/admin/nav.py`) next to its routes, and builds its pages on `admin/base.html`
and the macros in `admin/macros.html` (`app/admin/shell.py` lists what the shell
offers).

The dashboard fits the selected municipality independently of its saved default view.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.admin.map_settings import editor_tiles_url
from app.admin.nav import NavItem, navigation
from app.admin.shell import current_municipality_id
from app.auth.authorization import require_user, scope_to_user
from app.config import Settings, get_settings
from app.db import get_session
from app.hosts import SiteKind, site_route
from app.i18n import N_
from app.models.municipality import Municipality
from app.models.user import User
from app.security_headers import map_page_headers
from app.storage import StorageDep
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

navigation.register(NavItem("dashboard", N_("Dashboard"), "/"))


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: StorageDep,
) -> HTMLResponse:
    headers = {"Cache-Control": "no-store"}
    context: dict[str, object] = {"user": user, "town": None, "outline": None}
    chosen = current_municipality_id(request)
    if chosen is not None:
        # Return only the shape we draw. NULL and empty polygons have no extent.
        shape = case(
            (func.ST_Area(Municipality.boundary) > 0, Municipality.boundary),
            (func.ST_Area(Municipality.tile_areas) > 0, Municipality.tile_areas),
        )
        statement = (
            select(Municipality, func.ST_AsGeoJSON(shape, 6).label("outline"))
            .options(
                load_only(Municipality.name, Municipality.storage_key, Municipality.tiles_path)
            )
            .where(Municipality.id == chosen)
        )
        row = (await db.execute(scope_to_user(statement, user, Municipality.id))).one_or_none()
        if row is not None:
            town, outline = row
            context.update(town=town, outline=outline)
            if outline:
                context["tiles_url"] = await editor_tiles_url(storage, town)
                headers.update(map_page_headers(settings))
    return templates.TemplateResponse(request, "admin/home.html", context, headers=headers)
