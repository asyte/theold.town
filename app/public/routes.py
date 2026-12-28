"""Public routes: the homepage on the apex and each municipality's site.

Every route of `municipality_router`
runs `resolve_municipality` (`app/hosts.py`) first: only a published municipality
(or a draft in preview) reaches the route; an archived one gets 410, an old
subdomain of a renamed one 301, anything else 404. Routes take the municipality
with `Depends(get_municipality)` and pass `preview_headers(request)` to their
response, so a preview is never cached or indexed.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.admin.photo_form import RIGHTS
from app.db import get_session
from app.hosts import (
    HostedMunicipality,
    SiteKind,
    preview_headers,
    resolve_municipality,
    site_route,
)
from app.i18n import gettext
from app.i18n.web import change_language, municipality_locale
from app.models.municipality import Municipality
from app.models.photo import ArchivalSource, ImageAsset, ImageKind, Photograph
from app.public import POLICIES
from app.security_headers import image_page_headers
from app.storage import StorageDep
from app.templating import templates


def get_municipality(request: Request) -> HostedMunicipality:
    """FastAPI dependency: the municipality `resolve_municipality` found."""
    municipality: HostedMunicipality = request.state.municipality
    return municipality


homepage_router = APIRouter(route_class=site_route(SiteKind.APEX))
municipality_router = APIRouter(
    route_class=site_route(SiteKind.MUNICIPALITY),
    dependencies=[Depends(resolve_municipality), Depends(municipality_locale)],
)
municipality_router.post("/language", include_in_schema=False)(change_language)


@homepage_router.get("/", response_class=HTMLResponse)
async def homepage(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "public/home.html")


@homepage_router.get("/policies/{kind}", response_class=HTMLResponse)
@municipality_router.get("/policies/{kind}", response_class=HTMLResponse)
async def policy_placeholder(request: Request, kind: str) -> HTMLResponse:
    """Keep footer links usable until policy publication in M3.009."""
    if kind not in POLICIES:
        raise HTTPException(404)
    return templates.TemplateResponse(
        request,
        "public/policy.html",
        {"title": gettext(request)(POLICIES[kind])},
        headers=preview_headers(request),
    )


async def home_details(db: AsyncSession, town: HostedMunicipality) -> Municipality:
    """Fetch only the home page fields, leaving large map geometries in PostgreSQL."""
    details = await db.get(
        Municipality,
        town.id,
        options=[
            load_only(
                Municipality.description, Municipality.state_or_region, Municipality.cover_photo_id
            )
        ],
    )
    if details is None:
        raise HTTPException(404)
    return details


@municipality_router.get("/", response_class=HTMLResponse)
async def municipality_home(
    request: Request,
    municipality: Annotated[HostedMunicipality, Depends(get_municipality)],
    db: Annotated[AsyncSession, Depends(get_session)],
    storage: StorageDep,
) -> HTMLResponse:
    details = await home_details(db, municipality)
    cover = None
    if details.cover_photo_id:
        cover = (
            await db.execute(
                select(Photograph, ImageAsset, ArchivalSource)
                .join(ImageAsset, ImageAsset.photograph_id == Photograph.id)
                .join(ArchivalSource, ArchivalSource.id == Photograph.archival_source_id)
                .where(
                    Photograph.id == details.cover_photo_id,
                    Photograph.municipality_id == municipality.id,
                    Photograph.is_public,
                    ImageAsset.kind == ImageKind.ORIGINAL,
                )
            )
        ).one_or_none()
    return templates.TemplateResponse(
        request,
        "public/municipality.html",
        {
            "details": details,
            "cover": cover,
            "files": storage.namespace(municipality.storage_key),
            "rights": RIGHTS,
        },
        headers=image_page_headers(request.app.state.settings) | preview_headers(request),
    )
