"""Public routes: the homepage on the apex and each municipality's site.

Placeholders until the public layout (M2.001). Every route of `municipality_router`
runs `resolve_municipality` (`app/hosts.py`) first: only a published municipality
(or a draft in preview) reaches the route; an archived one gets 410, an old
subdomain of a renamed one 301, anything else 404. Routes take the municipality
with `Depends(get_municipality)` and pass `preview_headers(request)` to their
response, so a preview is never cached or indexed.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.hosts import (
    HostedMunicipality,
    SiteKind,
    preview_headers,
    resolve_municipality,
    site_route,
)
from app.templating import templates


def get_municipality(request: Request) -> HostedMunicipality:
    """FastAPI dependency: the municipality `resolve_municipality` found."""
    municipality: HostedMunicipality = request.state.municipality
    return municipality


homepage_router = APIRouter(route_class=site_route(SiteKind.APEX))
municipality_router = APIRouter(
    route_class=site_route(SiteKind.MUNICIPALITY),
    dependencies=[Depends(resolve_municipality)],
)


@homepage_router.get("/", response_class=HTMLResponse)
async def homepage(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "public/home.html", {"heading": "The Old Town"})


@municipality_router.get("/", response_class=HTMLResponse)
async def municipality_home(
    request: Request, municipality: Annotated[HostedMunicipality, Depends(get_municipality)]
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "public/home.html",
        {"heading": municipality.name},
        headers=preview_headers(request),
    )
