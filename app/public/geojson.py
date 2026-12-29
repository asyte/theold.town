"""Published subject points for the municipality map. See docs/api/geojson.md."""

import hashlib
from datetime import date
from urllib.parse import quote

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db import SRID
from app.hosts import HostedMunicipality, preview_headers
from app.models.photo import GeographicLocation, ImageAsset, ImageKind, Photograph
from app.storage import NamespaceStorage
from app.tiles.basemap import BBox


def _filters(
    bbox: str | None, from_year: int | None, to_year: int | None
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if from_year is not None and to_year is not None and from_year > to_year:
        raise HTTPException(422, detail="from > to")
    if from_year is not None:
        conditions.append(Photograph.date_end >= date(from_year, 1, 1))
    if to_year is not None:
        conditions.append(Photograph.date_start <= date(to_year, 12, 31))
    if bbox is not None:
        try:
            west, south, east, north = map(float, bbox.split(","))
            box = BBox(west, south, east, north)
        except ValueError:
            raise HTTPException(422, detail="bbox") from None
        envelope = func.ST_MakeEnvelope(box.west, box.south, box.east, box.north, SRID)
        conditions.append(func.ST_Intersects(GeographicLocation.subject, envelope))
    return conditions


async def photo_feed(
    request: Request,
    db: AsyncSession,
    town: HostedMunicipality,
    files: NamespaceStorage,
    bbox: str | None,
    from_year: int | None,
    to_year: int | None,
) -> Response:
    original = aliased(ImageAsset)
    colorized = (
        select(ImageAsset.id)
        .where(
            ImageAsset.photograph_id == Photograph.id,
            ImageAsset.kind == ImageKind.COLORIZED,
            ImageAsset.review_allows_publication(),
            ImageAsset.derivative_keys["thumb"].as_string().is_not(None),
        )
        .exists()
    )
    location = GeographicLocation
    rows = await db.execute(
        select(
            Photograph.id,
            Photograph.slug,
            Photograph.title,
            Photograph.date_start,
            Photograph.date_end,
            Photograph.date_precision,
            Photograph.date_is_estimate,
            Photograph.updated_at,
            func.ST_X(location.subject).label("longitude"),
            func.ST_Y(location.subject).label("latitude"),
            location.bearing,
            location.field_of_view,
            location.ar_ready.label("ar_ready"),
            original.derivative_keys["thumb"].as_string().label("thumbnail"),
            colorized.label("has_colorized"),
        )
        .select_from(Photograph)
        .join(location, location.photograph_id == Photograph.id)
        .outerjoin(
            original,
            (original.photograph_id == Photograph.id) & (original.kind == ImageKind.ORIGINAL),
        )
        .where(
            Photograph.municipality_id == town.id,
            Photograph.is_public,
            location.subject.is_not(None),
            *_filters(bbox, from_year, to_year),
        )
        .order_by(Photograph.id)
    )
    features = []
    latest = None
    for row in rows:
        if latest is None or row.updated_at > latest:
            latest = row.updated_at
        slug = quote(row.slug or "photo", safe="")
        properties = {
            "id": str(row.id),
            "title": row.title,
            "date_start": row.date_start.isoformat() if row.date_start else None,
            "date_end": row.date_end.isoformat() if row.date_end else None,
            "date_precision": row.date_precision,
            "date_is_estimate": row.date_is_estimate,
            "thumbnail_url": files.public_url(row.thumbnail) if row.thumbnail else None,
            "photo_url": f"/photos/{row.id}-{slug}",
            "has_colorized": row.has_colorized,
            "ar_ready": row.ar_ready,
        }
        if row.bearing is not None:
            properties["bearing"] = row.bearing
        if row.field_of_view is not None:
            properties["fov"] = row.field_of_view
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [row.longitude, row.latitude]},
                "properties": properties,
            }
        )

    response = JSONResponse(
        {"type": "FeatureCollection", "features": features},
        media_type="application/geo+json",
    )
    # A timestamp alone misses placement edits, finished web copies and the
    # removal of any photo other than the most recently edited one.
    digest = hashlib.sha256(response.body)
    if latest is not None:
        digest.update(latest.isoformat().encode())
    etag = f'"{digest.hexdigest()}"'
    headers = {"ETag": etag, "Cache-Control": "public, no-cache"} | preview_headers(request)
    for value in request.headers.getlist("if-none-match"):
        if any(tag.strip().removeprefix("W/") in ("*", etag) for tag in value.split(",")):
            return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response
