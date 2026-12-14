"""Admin panel routes: answer only on the admin host (`admin.BASE_DOMAIN`).

Every page needs a signed-in user without any code of its own: `admin_guard`
(`app/auth/authorization.py`) sends anyone else to the sign-in page. Take the user
with `require_user`, and narrow access with `require_admin` or
`require_municipality_access`. A placeholder until the admin panel shell (M1.021).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.auth.authorization import require_user
from app.hosts import SiteKind, site_route
from app.models.user import User
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))


@router.get("/", response_class=HTMLResponse)
async def admin_home(
    request: Request, user: Annotated[User, Depends(require_user)]
) -> HTMLResponse:
    return templates.TemplateResponse(request, "admin/home.html")
