"""A municipality's official outline, cleaned, and what it seeds: the first tile area
and the default map view (M1.037).

`clean_outline` checks a GeoJSON outline (from `app/places/outlines.py`, or posted
back by the creation form) and lets PostGIS repair it: `ST_MakeValid`, polygons
only, as one MultiPolygon. In the same query it measures the area and makes the
first tile area: the outline grown by `OUTLINE_BUFFER_METRES` (on the geography, so
in metres), so streets along the edge are not cut off.

`fit_view` picks the default view from the outline's bounds: their centre, and the
largest zoom at which they fit a `VIEW_WIDTH` x `VIEW_HEIGHT` pixel map.
"""

import json
import math
from dataclasses import dataclass
from typing import Any

from geoalchemy2 import WKTElement
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SRID
from app.models.municipality import MIN_ZOOM

MAX_OUTLINE_LENGTH = 5_000_000
"""The longest GeoJSON outline accepted, in characters: a large city's is ~1 MB."""
VIEW_WIDTH, VIEW_HEIGHT = 800, 500
"""The map size the default view is fitted to, in CSS pixels: a laptop's map."""
VIEW_MAX_ZOOM = 15
"""The basemap's most detailed zoom (app/static/js/map.js), so the closest view."""
TILE_SIZE = 512
"""MapLibre's tile size in pixels at zoom 0, which its zoom levels are counted in."""

_CLEAN = text(
    """
    WITH outline AS (
        SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(
            ST_SetSRID(ST_GeomFromGeoJSON(:geojson), :srid)), 3)) AS geom
    ), area AS (
        SELECT geom, ST_Multi(ST_CollectionExtract(ST_MakeValid(
            ST_Buffer(geom::geography, :buffer)::geometry), 3)) AS tiles
        FROM outline
        WHERE NOT ST_IsEmpty(geom)
    )
    SELECT ST_AsEWKT(geom) AS outline, ST_AsGeoJSON(geom, 6) AS geojson,
           ST_Area(geom::geography) AS area, ST_AsEWKT(tiles) AS tiles,
           ST_XMin(geom) AS west, ST_YMin(geom) AS south,
           ST_XMax(geom) AS east, ST_YMax(geom) AS north
    FROM area
    """
)


@dataclass(frozen=True)
class CleanOutline:
    # As extended WKT ("SRID=4326;MULTIPOLYGON(...)"): GeoAlchemy binds text as it
    # is, where binding WKB on PostgreSQL would need Shapely.
    outline: WKTElement  # MultiPolygon, SRID 4326
    geojson: str  # the same, as GeoJSON with 6 decimals
    area_m2: float
    tile_areas: WKTElement  # the outline plus the buffer, MultiPolygon
    bounds: tuple[float, float, float, float]  # west, south, east, north


def _is_outline(value: Any) -> bool:
    """A GeoJSON Polygon or MultiPolygon whose positions are numbers in range."""
    if not isinstance(value, dict) or value.get("type") not in {"Polygon", "MultiPolygon"}:
        return False
    polygons = value.get("coordinates")
    if value["type"] == "Polygon":
        polygons = [polygons]
    if not isinstance(polygons, list) or not polygons:
        return False
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            return False
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4:
                return False
            for position in ring:
                if not (
                    isinstance(position, list)
                    and len(position) >= 2
                    and all(isinstance(n, int | float) for n in position[:2])
                    and -180 <= position[0] <= 180
                    and -90 <= position[1] <= 90
                ):
                    return False
    return True


async def clean_outline(
    db: AsyncSession, outline: dict[str, Any] | str, buffer_metres: float
) -> CleanOutline | None:
    """`outline` (GeoJSON, as a dict or text) repaired, measured and grown into the
    first tile area. None if it is not a usable outline (malformed, or nothing left
    once repaired)."""
    value: Any = outline
    if isinstance(value, str):
        if len(value) > MAX_OUTLINE_LENGTH:
            return None
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not _is_outline(value):
        return None
    geojson = json.dumps({"type": value["type"], "coordinates": value["coordinates"]})
    try:
        # A savepoint, so a geometry PostGIS refuses does not end the transaction.
        async with db.begin_nested():
            row = (
                await db.execute(
                    _CLEAN, {"geojson": geojson, "srid": SRID, "buffer": buffer_metres}
                )
            ).one_or_none()
    except DBAPIError:
        return None
    if row is None:
        return None
    return CleanOutline(
        outline=WKTElement(row.outline, extended=True),
        geojson=row.geojson,
        area_m2=float(row.area),
        tile_areas=WKTElement(row.tiles, extended=True),
        bounds=(row.west, row.south, row.east, row.north),
    )


def _mercator_y(latitude: float) -> float:
    """Web Mercator's y for `latitude`, in units where the world is 1 wide."""
    latitude = max(min(latitude, 85.0511), -85.0511)
    sin = math.sin(math.radians(latitude))
    return 0.5 - math.log((1 + sin) / (1 - sin)) / (4 * math.pi)


def fit_view(bounds: tuple[float, float, float, float]) -> tuple[WKTElement, int]:
    """The default view that shows `bounds` (west, south, east, north) whole: its
    centre as a point, and a zoom from `MIN_ZOOM` to `VIEW_MAX_ZOOM`."""
    west, south, east, north = bounds
    top, bottom = _mercator_y(north), _mercator_y(south)
    width = max((east - west) / 360, 1e-9)
    height = max(bottom - top, 1e-9)
    zoom = math.floor(
        min(
            math.log2(VIEW_WIDTH / (TILE_SIZE * width)),
            math.log2(VIEW_HEIGHT / (TILE_SIZE * height)),
        )
    )
    zoom = max(MIN_ZOOM, min(VIEW_MAX_ZOOM, zoom))
    middle_y = (top + bottom) / 2
    latitude = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * middle_y))))
    longitude = (west + east) / 2
    return WKTElement(f"POINT({longitude} {latitude})", srid=SRID), zoom
