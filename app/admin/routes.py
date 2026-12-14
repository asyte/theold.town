"""Admin panel routes: answer only on the admin host (`admin.BASE_DOMAIN`).

Every page needs a signed-in user (`current_user`); without one the browser is sent
to the sign-in page. A placeholder until the admin panel shell (M1.021).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.auth.sessions import current_user
from app.hosts import SiteKind, site_route
from app.models.user import User
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))


@router.get("/", response_class=HTMLResponse)
async def admin_home(
    request: Request, user: Annotated[User, Depends(current_user)]
) -> HTMLResponse:
    return templates.TemplateResponse(request, "admin/home.html")
