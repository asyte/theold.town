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

The dashboard is a placeholder until M3.011 fills it in.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.admin.nav import NavItem, navigation
from app.auth.authorization import require_user
from app.hosts import SiteKind, site_route
from app.i18n import N_
from app.models.user import User
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

navigation.register(NavItem("dashboard", N_("Dashboard"), "/"))


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    user: Annotated[User, Depends(require_user)],
) -> HTMLResponse:
    return templates.TemplateResponse(request, "admin/home.html", {"user": user})
