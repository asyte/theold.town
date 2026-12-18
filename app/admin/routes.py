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

The dashboard is a placeholder until M3.011 fills it in. It shows the world overview
map (`app/tiles/basemap.py`), drawn from the site's own copy of the basemap.
"""

from datetime import date
from typing import Annotated

from babel import Locale, UnknownLocaleError
from babel.dates import format_date
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.admin.nav import NavItem, navigation
from app.auth.authorization import require_user
from app.config import Settings, get_settings
from app.hosts import SiteKind, site_route
from app.i18n import N_, current_language
from app.models.user import User, UserRole
from app.security_headers import map_page_headers
from app.storage import StorageDep
from app.templating import templates
from app.tiles.basemap import current_overview, overview_url

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

navigation.register(NavItem("dashboard", N_("Dashboard"), "/"))


def _date(request: Request, day: date) -> str:
    try:
        locale = Locale.parse(current_language(request), sep="-")
    except (ValueError, UnknownLocaleError):
        locale = Locale("en")
    return format_date(day, "long", locale=locale)


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    user: Annotated[User, Depends(require_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: StorageDep,
) -> HTMLResponse:
    overview = await current_overview(storage)
    return templates.TemplateResponse(
        request,
        "admin/home.html",
        {
            "user": user,
            "is_admin": user.role is UserRole.ADMIN,
            "overview": overview,
            "overview_url": overview_url(storage, overview) if overview else None,
            "overview_day": _date(request, overview.build_day)
            if overview and overview.build_day
            else None,
        },
        headers=map_page_headers(settings),
    )
