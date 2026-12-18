"""A municipality's official outline, cleaned, and what it seeds: the first tile area
and the default map view (M1.037); and the same checks for tile areas drawn by hand
on the map settings page (M1.026).

`clean_outline` checks a GeoJSON outline (from `app/places/outlines.py`, posted back
by the creation form, or drawn). PostGIS drops elevation to match the 2D boundary
and tile area columns, repairs each polygon separately so that overlaps don't
become holes, then unions the surfaces into one MultiPolygon.
In the same query it measures the area and makes the tile area: the outline grown
by `OUTLINE_BUFFER_METRES` (on the geography, so in metres), so streets along the
edge are not cut off; a drawn area is taken as drawn (a buffer of 0).

`fit_view` picks the default view from the outline's bounds: their centre, and the
largest zoom at which they fit a `VIEW_WIDTH` x `VIEW_HEIGHT` pixel map.
`view_bounds` goes the other way, from a view to the area it shows, and
`view_meets_areas` checks that a view shows some of the tile areas.
"""

import json
import math
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, TypeGuard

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
    WITH polygons AS (
        SELECT geom FROM ST_Dump(ST_Force2D(ST_SetSRID(ST_GeomFromGeoJSON(:geojson), :srid)))
    ), outline AS (
        SELECT bool_and(ST_IsValid(geom)) AS valid,
               ST_Multi(ST_Union(ST_CollectionExtract(ST_MakeValid(geom), 3))) AS geom
        FROM polygons
    ), area AS (
        SELECT valid, geom,
               CASE WHEN CAST(:buffer AS double precision) > 0
                    THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(
                        geom::geography, CAST(:buffer AS double precision))::geometry), 3))
                    ELSE geom END AS tiles
        FROM outline
        WHERE NOT ST_IsEmpty(geom)
    )
    SELECT ST_AsEWKT(geom) AS outline, ST_AsGeoJSON(geom, 6) AS geojson,
           ST_Area(geom::geography) AS area, ST_AsEWKT(tiles) AS tiles,
           ST_AsGeoJSON(tiles, 6) AS tiles_geojson, ST_Area(tiles::geography) AS tiles_area,
           valid, ST_XMin(geom) AS west, ST_YMin(geom) AS south,
           ST_XMax(geom) AS east, ST_YMax(geom) AS north
    FROM area
    WHERE NOT ST_IsEmpty(tiles)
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
    tile_areas_geojson: str
    tile_areas_m2: float
    bounds: tuple[float, float, float, float]  # west, south, east, north (of the outline)
    repaired: bool  # whether any individual polygon was invalid

    @property
    def fits_forms(self) -> bool:
        """Both the creation form and the map editor must be able to post their GeoJSON."""
        return max(len(self.geojson), len(self.tile_areas_geojson)) <= MAX_OUTLINE_LENGTH


def polygon_geometry(value: object) -> dict[str, Any] | None:
    """Return a GeoJSON object with a polygon type, without checking its coordinates."""
    if not isinstance(value, dict):
        return None
    kind = value.get("type")
    return value if isinstance(kind, str) and kind in {"Polygon", "MultiPolygon"} else None


def _ring_has_area(ring: list[list[float]]) -> bool:
    # Shoelace formula relative to the first vertex to limit cancellation on small areas.
    x, y = ring[0][:2]
    twice_area = math.fsum(
        (a[0] - x) * (b[1] - y) - (b[0] - x) * (a[1] - y) for a, b in pairwise(ring)
    )
    return twice_area != 0


def is_outline(value: object, *, allow_repair: bool = False) -> TypeGuard[dict[str, Any]]:
    """Check polygon coordinates. Require closed rings with area unless PostGIS will
    repair the geometry before use."""
    geometry = polygon_geometry(value)
    if geometry is None:
        return False
    polygons = geometry.get("coordinates")
    if geometry["type"] == "Polygon":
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
                    and all(type(n) in (int, float) for n in position[:2])
                    and -180 <= position[0] <= 180
                    and -90 <= position[1] <= 90
                ):
                    return False
            if not allow_repair and (ring[0] != ring[-1] or not _ring_has_area(ring)):
                return False
    return True


async def clean_outline(
    db: AsyncSession, outline: dict[str, Any] | str, buffer_metres: float
) -> CleanOutline | None:
    """`outline` (GeoJSON, as a dict or text) repaired, measured and grown by
    `buffer_metres` into a tile area (0: the tile area is the outline). None if it
    is not a usable outline (malformed, or nothing left once repaired: a polygon
    with no surface)."""
    value: Any = outline
    if isinstance(value, str):
        if len(value) > MAX_OUTLINE_LENGTH:
            return None
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not is_outline(value, allow_repair=True):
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
        tile_areas_geojson=row.tiles_geojson,
        tile_areas_m2=float(row.tiles_area),
        bounds=(row.west, row.south, row.east, row.north),
        repaired=not row.valid,
    )


def _mercator_y(latitude: float) -> float:
    """Web Mercator's y for `latitude`, in units where the world is 1 wide."""
    latitude = max(min(latitude, 85.0511), -85.0511)
    sin = math.sin(math.radians(latitude))
    return 0.5 - math.log((1 + sin) / (1 - sin)) / (4 * math.pi)


def _latitude(mercator_y: float) -> float:
    """The latitude at Web Mercator's `mercator_y` (the inverse of `_mercator_y`)."""
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * mercator_y))))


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
    latitude = _latitude((top + bottom) / 2)
    longitude = (west + east) / 2
    return WKTElement(f"POINT({longitude} {latitude})", srid=SRID), zoom


def view_bounds(
    longitude: float, latitude: float, zoom: float
) -> tuple[float, float, float, float]:
    """The area a `VIEW_WIDTH` x `VIEW_HEIGHT` pixel map shows at this centre and
    zoom, as (west, south, east, north), cut to the world's edges."""
    scale = TILE_SIZE * 2**zoom  # the world's width in pixels
    half_width = VIEW_WIDTH / 2 / scale * 360
    middle_y = _mercator_y(latitude)
    half_height = VIEW_HEIGHT / 2 / scale
    west = max(-180.0, longitude - half_width)
    east = min(180.0, longitude + half_width)
    north = _latitude(max(0.0, middle_y - half_height))
    south = _latitude(min(1.0, middle_y + half_height))
    return west, south, east, north


_MEETS = text(
    """
    SELECT ST_Intersects(ST_GeomFromEWKT(:areas),
                         ST_MakeEnvelope(:west, :south, :east, :north, :srid))
    """
)


async def view_meets_areas(
    db: AsyncSession, areas: WKTElement, bounds: tuple[float, float, float, float]
) -> bool:
    """Whether the view showing `bounds` (from `view_bounds`) shows some of `areas`."""
    west, south, east, north = bounds
    found = await db.scalar(
        _MEETS,
        {
            "areas": areas.desc,
            "west": west,
            "south": south,
            "east": east,
            "north": north,
            "srid": SRID,
        },
    )
    return bool(found)
