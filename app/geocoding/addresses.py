"""Read one municipality's candidates from the verified regional OSM file.

The bounding box keeps the regional data out of PostgreSQL. PostGIS does the
exact tests against the saved polygons, including their boundaries and holes.
"""

import asyncio
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import batched
from pathlib import Path

import osmium
from osmium.osm import Area, Node, NodeRef, Way
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import job_session
from app.models.geocoding import AddressPoint, Street
from app.tiles.basemap import BBox


@dataclass
class Candidates:
    addresses: list[dict[str, object]] = field(default_factory=list)
    streets: list[dict[str, object]] = field(default_factory=list)


def _overlaps(nodes: Iterable[NodeRef], bounds: BBox) -> bool:
    # A way can cross the whole box without a single node inside it.
    west, south, east, north = 180.0, 90.0, -180.0, -90.0
    for node in nodes:
        if not node.location.valid():
            return False
        x, y = node.lon, node.lat
        west, south = min(west, x), min(south, y)
        east, north = max(east, x), max(north, y)
    return (
        west <= bounds.east
        and east >= bounds.west
        and south <= bounds.north
        and north >= bounds.south
    )


def extract_candidates(path: Path, bounds: BBox) -> Candidates:
    """Copy tags and geometries while their pyosmium objects are valid."""
    result = Candidates()
    factory = osmium.geom.WKTFactory()
    # Assemble building relations as well as closed ways. Let libosmium
    # filter the regional file before handing individual objects to Python.
    objects = (
        osmium.FileProcessor(path)
        .with_areas(osmium.filter.KeyFilter("building"))
        .with_filter(osmium.filter.KeyFilter("addr:housenumber", "highway"))
        .with_filter(osmium.filter.KeyFilter("addr:street", "name"))
    )
    for obj in objects:
        tags = obj.tags
        if isinstance(obj, Way):
            name = tags.get("name")
            if not name or not tags.get("highway") or not _overlaps(obj.nodes, bounds):
                continue
            try:
                line = factory.create_linestring(obj)
            except RuntimeError:
                # A degenerate way with fewer than two distinct coordinates.
                continue
            result.streets.append(
                {
                    "osm_id": obj.id,
                    "name": name,
                    "old_name": tags.get("old_name"),
                    "alt_name": tags.get("alt_name"),
                    "wkt": line,
                }
            )
            continue

        number, street = tags.get("addr:housenumber"), tags.get("addr:street")
        if not number or not street:
            continue
        if isinstance(obj, Node):
            if not obj.location.valid() or not (
                bounds.west <= obj.lon <= bounds.east and bounds.south <= obj.lat <= bounds.north
            ):
                continue
            kind, source_id, geometry = "node", obj.id, factory.create_point(obj)
        elif isinstance(obj, Area) and tags.get("building") not in (None, "", "no"):
            if not _overlaps((n for ring in obj.outer_rings() for n in ring), bounds):
                continue
            kind = "way" if obj.from_way() else "relation"
            source_id, geometry = obj.orig_id(), factory.create_multipolygon(obj)
        else:
            continue
        result.addresses.append(
            {
                "osm_type": kind,
                "osm_id": source_id,
                "house_number": number,
                "street": street,
                "wkt": geometry,
            }
        )
    return result


# A point's centroid is the point itself. Test a building's centroid before
# clipping so a building straddling an edge doesn't move into the municipality.
_ADDRESSES = text("""
    INSERT INTO address_points (municipality_id, osm_type, osm_id, house_number, street, location)
    SELECT m.id, a.osm_type, a.osm_id, a.house_number, a.street, p.location
    FROM municipality m
    CROSS JOIN jsonb_to_recordset(:rows) AS a(
        osm_type text, osm_id bigint, house_number text, street text, wkt text
    )
    CROSS JOIN LATERAL (SELECT ST_Centroid(ST_GeomFromText(a.wkt, 4326)) AS location) p
    WHERE m.id = :id AND ST_Covers(m.tile_areas, p.location)
""")

# Keep all line pieces of one way in one row. A point-only contact with
# the boundary isn't a street segment.
_STREETS = text("""
    INSERT INTO streets (municipality_id, osm_id, name, old_name, alt_name, geometry)
    SELECT m.id, s.osm_id, s.name, s.old_name, s.alt_name, ST_Multi(c.lines)
    FROM municipality m
    CROSS JOIN jsonb_to_recordset(:rows) AS s(
        osm_id bigint, name text, old_name text, alt_name text, wkt text
    )
    CROSS JOIN LATERAL (
        SELECT ST_CollectionExtract(
            ST_Intersection(m.tile_areas, ST_GeomFromText(s.wkt, 4326)), 2
        ) AS lines
    ) c
    WHERE m.id = :id AND NOT ST_IsEmpty(c.lines)
""")


async def _bounds(
    db: AsyncSession, municipality_id: uuid.UUID, *, lock: bool = False
) -> BBox | None:
    query = """
        SELECT ST_XMin(tile_areas), ST_YMin(tile_areas), ST_XMax(tile_areas), ST_YMax(tile_areas)
        FROM municipality WHERE id = :id AND tile_areas IS NOT NULL
    """
    if lock:
        query += " FOR UPDATE"
    row = (await db.execute(text(query), {"id": municipality_id})).one_or_none()
    return BBox(*row) if row else None


async def refresh_addresses(municipality_id: uuid.UUID, path: Path) -> None:
    """Scan outside the transaction, then atomically replace just this town's rows."""
    async with job_session() as db:
        bounds = await _bounds(db, municipality_id)
    if bounds is None:
        return
    source = path.stat()
    candidates = await asyncio.to_thread(extract_candidates, path, bounds)

    async with job_session() as db, db.begin():
        # An edit during the scan queues another run. For the same bounds
        # the candidate set is still complete, and SQL uses the latest shape.
        if await _bounds(db, municipality_id, lock=True) != bounds:
            return
        if source.st_ino != path.stat().st_ino:
            raise RuntimeError("Regional extract changed during address import")
        await db.execute(
            delete(AddressPoint).where(AddressPoint.municipality_id == municipality_id)
        )
        await db.execute(delete(Street).where(Street.municipality_id == municipality_id))
        for query, rows in ((_ADDRESSES, candidates.addresses), (_STREETS, candidates.streets)):
            for batch in batched(rows, 1000):
                await db.execute(query, {"id": municipality_id, "rows": json.dumps(batch)})
