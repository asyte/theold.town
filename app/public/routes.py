"""Public routes: the homepage on the apex and each municipality's site.

Every route of `municipality_router`
runs `resolve_municipality` (`app/hosts.py`) first: only a published municipality
(or a draft in preview) reaches the route; an archived one gets 410, an old
subdomain of a renamed one 301, anything else 404. Routes take the municipality
with `Depends(get_municipality)` and pass `preview_headers(request)` to their
response, so a preview is never cached or indexed.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import Row, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.admin.photo_form import LICENSES, RIGHTS, date_label
from app.auth.security_events import client_ip
from app.db import get_session
from app.geocoding.match import MAX_QUERY_LENGTH
from app.hosts import (
    HostedMunicipality,
    SiteKind,
    preview_headers,
    resolve_municipality,
    site_route,
)
from app.i18n import N_, gettext
from app.i18n.web import change_language, municipality_locale
from app.models.municipality import Municipality
from app.models.photo import ArchivalSource, ImageAsset, ImageKind, Photograph, SubjectStatus
from app.public import POLICIES, photo_url
from app.public.dates import PhotoDates, date_options, page_dates
from app.public.geojson import photo_feed
from app.public.search import SearchLimiter, search_photos
from app.security_headers import image_page_headers, map_page_headers
from app.storage import Storage, StorageDep
from app.templating import templates
from app.tiles.estimate import CONTEXT_MAX_ZOOM, context_bounds
from app.tiles.municipality import municipality_tiles_url

SUBJECT_LABELS = {
    SubjectStatus.STANDING: N_("Still standing"),
    SubjectStatus.ALTERED: N_("Still standing, much altered"),
    SubjectStatus.GONE: N_("No longer standing"),
}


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


@municipality_router.get("/photos.geojson")
async def photos_geojson(
    request: Request,
    municipality: Annotated[HostedMunicipality, Depends(get_municipality)],
    db: Annotated[AsyncSession, Depends(get_session)],
    storage: StorageDep,
    bbox: str | None = None,
    from_year: Annotated[int | None, Query(alias="from", ge=1, le=9999)] = None,
    to_year: Annotated[int | None, Query(alias="to", ge=1, le=9999)] = None,
    undated: bool | None = None,
) -> Response:
    if undated is None:
        undated = from_year is None and to_year is None
    return await photo_feed(
        request,
        db,
        municipality,
        storage.namespace(municipality.storage_key),
        bbox,
        PhotoDates(from_year, to_year, undated),
    )


def _prefers_html(accept: str) -> bool:
    """Keep JSON for API clients sending */* or no Accept header."""
    quality = {"text/html": 0.0, "application/json": 0.0}
    for entry in accept.lower().split(","):
        media, *params = (part.strip() for part in entry.split(";"))
        if media not in quality:
            continue
        weight = next((p[2:] for p in params if p.startswith("q=")), "1")
        try:
            value = float(weight)
        except ValueError:
            continue
        if 0 < value <= 1:
            quality[media] = max(quality[media], value)
    return quality["text/html"] > quality["application/json"]


@municipality_router.get("/search")
async def search(
    request: Request,
    municipality: Annotated[HostedMunicipality, Depends(get_municipality)],
    db: Annotated[AsyncSession, Depends(get_session)],
    storage: StorageDep,
    q: str = "",
) -> Response:
    headers = {"Cache-Control": "no-store", "Vary": "Accept"} | preview_headers(request)
    limiter: SearchLimiter = request.app.state.search_limiter
    if wait := limiter.retry_after(client_ip(request)):
        raise HTTPException(429, headers=headers | {"Retry-After": str(wait)})
    if len(q) > MAX_QUERY_LENGTH or "\x00" in q:
        raise HTTPException(422, detail="q", headers=headers)
    query = q.strip()
    results = await search_photos(db, municipality, query, request.app.state.settings)
    if _prefers_html(request.headers.get("accept", "")):
        page = await _map_page(request, municipality, db, storage, query=query, results=results)
        page.headers.update(headers)
        return page
    return JSONResponse(results, headers=headers)


PHOTOS_PER_PAGE = 24


async def _date_error(
    request: Request, town: HostedMunicipality, db: AsyncSession, dates: PhotoDates, *, mapped: bool
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "public/date_error.html",
        {
            "status_code": 422,
            "dates": dates,
            "options": await date_options(db, town, mapped=mapped),
        },
        status_code=422,
        headers={"Cache-Control": "no-store"} | preview_headers(request),
    )


async def published_photos(
    db: AsyncSession, municipality: HostedMunicipality, page: int, dates: PhotoDates
) -> tuple[Sequence[Row[Photograph, str | None]], int]:
    """One page of public photographs, including those awaiting a thumbnail."""
    published = (
        Photograph.municipality_id == municipality.id,
        Photograph.is_public,
        dates.matches(),
    )
    total = await db.scalar(select(func.count()).select_from(Photograph).where(*published))
    pages = max(1, math.ceil((total or 0) / PHOTOS_PER_PAGE))
    if page > pages:
        raise HTTPException(404)
    photos = await db.execute(
        select(Photograph, ImageAsset.derivative_keys["thumb"].as_string())
        .outerjoin(
            ImageAsset,
            (ImageAsset.photograph_id == Photograph.id) & (ImageAsset.kind == ImageKind.ORIGINAL),
        )
        .where(*published)
        .options(
            load_only(
                Photograph.title,
                Photograph.slug,
                Photograph.date_start,
                Photograph.date_end,
                Photograph.date_precision,
                Photograph.date_is_estimate,
                Photograph.subject_status,
                Photograph.license,
            )
        )
        .order_by(Photograph.published_at.desc(), Photograph.id)
        .offset((page - 1) * PHOTOS_PER_PAGE)
        .limit(PHOTOS_PER_PAGE)
    )
    return photos.all(), pages


@municipality_router.get("/photos", response_class=HTMLResponse)
async def photo_list(
    request: Request,
    municipality: Annotated[HostedMunicipality, Depends(get_municipality)],
    db: Annotated[AsyncSession, Depends(get_session)],
    storage: StorageDep,
    dates: Annotated[PhotoDates, Depends(page_dates)],
    page: Annotated[int, Query(ge=1)] = 1,
) -> HTMLResponse:
    if dates.reversed:
        return await _date_error(request, municipality, db, dates, mapped=False)
    photos, pages = await published_photos(db, municipality, page, dates)
    return templates.TemplateResponse(
        request,
        "public/photos.html",
        {
            "photos": photos,
            "files": storage.namespace(municipality.storage_key),
            "photo_url": photo_url,
            "license_labels": LICENSES,
            "date_label": date_label,
            "subject_labels": SUBJECT_LABELS,
            "page": page,
            "pages": pages,
            "dates": dates,
            "options": await date_options(db, municipality, mapped=False),
        },
        headers=image_page_headers(request.app.state.settings) | preview_headers(request),
    )


@dataclass(frozen=True)
class MapView:
    longitude: float
    latitude: float
    zoom: int
    bounds: tuple[float, float, float, float]


async def home_details(
    db: AsyncSession, town: HostedMunicipality
) -> tuple[Municipality, MapView | None]:
    """Fetch only the home page fields, leaving large map geometries in PostgreSQL."""
    areas = Municipality.tile_areas
    result = await db.execute(
        select(
            Municipality,
            func.ST_X(Municipality.default_center),
            func.ST_Y(Municipality.default_center),
            func.ST_XMin(areas),
            func.ST_YMin(areas),
            func.ST_XMax(areas),
            func.ST_YMax(areas),
        )
        .where(Municipality.id == town.id)
        .options(
            load_only(
                Municipality.description,
                Municipality.state_or_region,
                Municipality.cover_photo_id,
                Municipality.storage_key,
                Municipality.tiles_path,
                Municipality.default_zoom,
            )
        )
    )
    row = result.one_or_none()
    if row is None:
        raise HTTPException(404)
    details, lng, lat, west, south, east, north = row
    if details.default_zoom is None or west is None:
        return details, None
    bounds = context_bounds([(west, south, east, north)])
    return details, MapView(lng, lat, details.default_zoom, bounds)


@municipality_router.get("/", response_class=HTMLResponse)
async def municipality_home(
    request: Request,
    municipality: Annotated[HostedMunicipality, Depends(get_municipality)],
    db: Annotated[AsyncSession, Depends(get_session)],
    storage: StorageDep,
    dates: Annotated[PhotoDates, Depends(page_dates)],
) -> HTMLResponse:
    if dates.reversed:
        return await _date_error(request, municipality, db, dates, mapped=True)
    return await _map_page(request, municipality, db, storage, dates=dates)


async def _map_page(
    request: Request,
    municipality: HostedMunicipality,
    db: AsyncSession,
    storage: Storage,
    *,
    dates: PhotoDates | None = None,
    query: str = "",
    results: dict[str, object] | None = None,
) -> HTMLResponse:
    details, view = await home_details(db, municipality)
    tiles_url = municipality_tiles_url(storage, details) if view else None
    page_headers = map_page_headers if tiles_url else image_page_headers
    cover = None
    if results is None and details.cover_photo_id:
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
            "view": view,
            "tiles_url": tiles_url,
            "context_zoom": CONTEXT_MAX_ZOOM,
            "cover": cover,
            "files": storage.namespace(municipality.storage_key),
            "rights": RIGHTS,
            "license_labels": LICENSES,
            "subject_labels": SUBJECT_LABELS,
            "dates": dates or PhotoDates(None, None, True),
            "options": await date_options(db, municipality, mapped=True)
            if tiles_url and results is None
            else None,
            "query": query,
            "results": results,
            "nearest_count": request.app.state.settings.search_min_photos,
        },
        headers=page_headers(request.app.state.settings) | preview_headers(request),
    )
