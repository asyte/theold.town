"""Public routes: the homepage on the apex and each municipality's site.

Placeholders until the public layout (M2.001). M1.024 adds the municipality lookup;
for now any single-label subdomain counts as a municipality.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.hosts import Site, SiteKind, get_site, site_route
from app.templating import templates

homepage_router = APIRouter(route_class=site_route(SiteKind.APEX))
municipality_router = APIRouter(route_class=site_route(SiteKind.MUNICIPALITY))


@homepage_router.get("/", response_class=HTMLResponse)
async def homepage(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "public/home.html", {"heading": "The Old Town"})


@municipality_router.get("/", response_class=HTMLResponse)
async def municipality_home(
    request: Request, site: Annotated[Site, Depends(get_site)]
) -> HTMLResponse:
    return templates.TemplateResponse(request, "public/home.html", {"heading": site.subdomain})
