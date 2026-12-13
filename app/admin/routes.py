"""Admin panel routes: answer only on the admin host (`admin.BASE_DOMAIN`).

A placeholder until the admin panel shell (M1.021).
"""

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from app.hosts import SiteKind, site_route

router = APIRouter(route_class=site_route(SiteKind.ADMIN))


@router.get("/", response_class=PlainTextResponse)
async def admin_home() -> str:
    return "The Old Town admin panel (placeholder)"
