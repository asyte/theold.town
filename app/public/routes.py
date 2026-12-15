"""Public routes: the homepage on the apex and each municipality's site.

Placeholders until the public layout (M2.001). M1.024 adds the municipality lookup;
for now any single-label subdomain counts as a municipality, except an old subdomain
of a renamed municipality, which redirects (301) to its current one
(`follow_renamed_subdomain`, M1.023).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.config import Settings, get_settings
from app.db import get_session
from app.hosts import Site, SiteKind, get_site, site_route
from app.models.municipality import redirect_target
from app.templating import templates


async def follow_renamed_subdomain(
    request: Request,
    site: Annotated[Site, Depends(get_site)],
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Send a request for an old subdomain still redirecting (`SubdomainRedirect`) to
    the same path and query on the municipality's current subdomain, with 301."""
    if site.subdomain is None:
        return
    target = await redirect_target(db, site.subdomain)
    if target is None:
        return
    url = request.url.replace(hostname=f"{target}.{settings.base_domain}")
    raise HTTPException(status_code=301, headers={"Location": str(url)})


homepage_router = APIRouter(route_class=site_route(SiteKind.APEX))
municipality_router = APIRouter(
    route_class=site_route(SiteKind.MUNICIPALITY),
    dependencies=[Depends(follow_renamed_subdomain)],
)


@homepage_router.get("/", response_class=HTMLResponse)
async def homepage(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "public/home.html", {"heading": "The Old Town"})


@municipality_router.get("/", response_class=HTMLResponse)
async def municipality_home(
    request: Request, site: Annotated[Site, Depends(get_site)]
) -> HTMLResponse:
    return templates.TemplateResponse(request, "public/home.html", {"heading": site.subdomain})
