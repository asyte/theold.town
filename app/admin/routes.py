"""Admin panel routes: answer only on the admin host (`admin.BASE_DOMAIN`).

A placeholder until the admin panel shell (M1.021).
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.hosts import SiteKind, site_route
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))


@router.get("/", response_class=HTMLResponse)
async def admin_home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "admin/home.html")
