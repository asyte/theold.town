"""Public routes: the homepage on the apex and each municipality's site.

Placeholders until the public layout (M2.001). M1.024 adds the municipality lookup;
for now any single-label subdomain counts as a municipality.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse

from app.hosts import Site, SiteKind, get_site, site_route

homepage_router = APIRouter(route_class=site_route(SiteKind.APEX))
municipality_router = APIRouter(route_class=site_route(SiteKind.MUNICIPALITY))


@homepage_router.get("/", response_class=PlainTextResponse)
async def homepage() -> str:
    return "The Old Town homepage (placeholder)"


@municipality_router.get("/", response_class=PlainTextResponse)
async def municipality_home(site: Annotated[Site, Depends(get_site)]) -> str:
    return f"The Old Town: {site.subdomain} (placeholder)"
