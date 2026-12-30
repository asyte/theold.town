"""Municipality address imports from a small synthetic OpenStreetMap PBF."""

import uuid
from inspect import unwrap
from pathlib import Path

import osmium
import pytest
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from osmium.osm.mutable import Node, Relation, Way
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db import SRID
from app.geocoding import addresses
from app.geocoding.jobs import refresh_municipality_addresses
from app.models.geocoding import AddressPoint, Street

pytestmark = pytest.mark.asyncio

# A square with a hole and a separate village to its east.
TOWN = "((0 0,10 0,10 10,0 10,0 0),(4 4,4 6,6 6,6 4,4 4))"
VILLAGE = "((12 0,14 0,14 10,12 10,12 0))"


def address(number: str) -> dict[str, str]:
    return {"addr:housenumber": number, "addr:street": "Main Street"}


@pytest.fixture
def region(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> Path:
    sessions = async_sessionmaker(db_session.bind, join_transaction_mode="create_savepoint")
    monkeypatch.setattr(addresses, "job_session", sessions)
    path = get_settings().osm_extract_file
    path.parent.mkdir(parents=True)
    with osmium.SimpleWriter(str(path)) as out:
        out.add_node(Node(id=1, location=(0, 5), tags=address("1A")))  # edge
        out.add_node(Node(id=2, location=(5, 5), tags=address("2")))  # hole
        out.add_node(Node(id=3, location=(11, 5), tags=address("3")))  # gap
        out.add_node(Node(id=4, location=(13, 5), tags=address("4")))
        out.add_node(Node(id=5, location=(15, 5), tags=address("5")))
        out.add_node(Node(id=6, location=(2, 5), tags={"addr:street": "Main Street"}))
        out.add_node(Node(id=7, location=(-1, 5)))
        out.add_node(Node(id=8, location=(-1, 4)))
        for start, x in [(10, 1), (20, 7), (30, 9.5)]:
            for i, point in enumerate([(x, 1), (x + 2, 1), (x + 2, 3), (x, 3)]):
                out.add_node(Node(id=start + i, location=point))

        building = {"building": "yes"}
        out.add_way(Way(id=1, nodes=[10, 11, 12, 13, 10], tags=building | address("10")))
        out.add_way(Way(id=2, nodes=[20, 21, 22, 23, 20]))
        # Only the western edge is in town. Its centroid falls outside.
        out.add_way(Way(id=3, nodes=[30, 31, 32, 33, 30], tags=building | address("30")))
        highway = {"highway": "residential"}
        names = {"name": "Main Street", "old_name": "First;Front", "alt_name": "High Road"}
        out.add_way(Way(id=4, nodes=[7, 5], tags=highway | names))
        out.add_way(Way(id=5, nodes=[7, 1], tags=highway | {"name": "Touches"}))
        out.add_way(Way(id=6, nodes=[7, 8], tags=highway | {"name": "Outside"}))
        out.add_way(Way(id=7, nodes=[1, 4], tags=highway))
        out.add_way(Way(id=8, nodes=[1, 4], tags=names))
        out.add_way(Way(id=9, nodes=[1, 999], tags=highway | names))
        out.add_relation(
            Relation(
                id=1,
                members=[("w", 2, "outer")],
                tags={"type": "multipolygon"} | building | address("20"),
            )
        )
    return path


async def snapshot(db: AsyncSession, town: uuid.UUID) -> tuple:
    points = await db.execute(
        select(
            AddressPoint.osm_type,
            AddressPoint.osm_id,
            AddressPoint.house_number,
            AddressPoint.street,
            func.ST_AsText(AddressPoint.location),
        )
        .where(AddressPoint.municipality_id == town)
        .order_by(AddressPoint.house_number)
    )
    streets = await db.execute(
        select(
            Street.osm_id,
            Street.name,
            Street.old_name,
            Street.alt_name,
            func.ST_AsText(Street.geometry),
        ).where(Street.municipality_id == town)
    )
    return points.all(), streets.all()


async def test_import_clips_streets_and_replaces_only_one_municipality(
    db_session: AsyncSession, region: Path
) -> None:
    first = await add_municipality(db_session, "first")
    second = await add_municipality(db_session, "second")
    for town in (first, second):
        town.tile_areas = WKTElement(f"MULTIPOLYGON({TOWN},{VILLAGE})", srid=SRID)
    await db_session.commit()
    run = unwrap(refresh_municipality_addresses.run)
    await run(str(first.id))
    await run(str(second.id))
    await run(str(first.id))
    expected = (
        [
            ("way", 1, "10", "Main Street", "POINT(2 2)"),
            ("node", 1, "1A", "Main Street", "POINT(0 5)"),
            ("relation", 1, "20", "Main Street", "POINT(8 2)"),
            ("node", 4, "4", "Main Street", "POINT(13 5)"),
        ],
        [
            (
                4,
                "Main Street",
                "First;Front",
                "High Road",
                "MULTILINESTRING((0 5,4 5),(6 5,10 5),(12 5,14 5))",
            )
        ],
    )
    assert await snapshot(db_session, first.id) == expected

    first.tile_areas = WKTElement(f"MULTIPOLYGON({VILLAGE})", srid=SRID)
    await db_session.commit()
    await run(str(first.id))
    assert await snapshot(db_session, first.id) == (
        [("node", 4, "4", "Main Street", "POINT(13 5)")],
        [(4, "Main Street", "First;Front", "High Road", "MULTILINESTRING((12 5,14 5))")],
    )
    assert await snapshot(db_session, second.id) == expected


async def test_failed_and_superseded_imports_keep_previous_rows(
    db_session: AsyncSession, region: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    town = await add_municipality(db_session, "first")
    town.tile_areas = WKTElement(f"MULTIPOLYGON({TOWN})", srid=SRID)
    await db_session.commit()
    await addresses.refresh_addresses(town.id, region)
    before = await snapshot(db_session, town.id)
    assert all(before)

    async def edit_during_scan(*args: object) -> addresses.Candidates:
        town.tile_areas = WKTElement(f"MULTIPOLYGON({VILLAGE})", srid=SRID)
        await db_session.commit()
        return addresses.Candidates()

    with monkeypatch.context() as patch:
        patch.setattr(addresses.asyncio, "to_thread", edit_during_scan)
        await addresses.refresh_addresses(town.id, region)
    assert await snapshot(db_session, town.id) == before

    region.unlink()
    with pytest.raises(FileNotFoundError):
        await addresses.refresh_addresses(town.id, region)
    assert await snapshot(db_session, town.id) == before


async def test_street_insert_failure_rolls_back_both_tables(
    db_session: AsyncSession, region: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    town = await add_municipality(db_session, "first")
    town.tile_areas = WKTElement(f"MULTIPOLYGON({TOWN})", srid=SRID)
    await db_session.commit()
    await addresses.refresh_addresses(town.id, region)
    before = await snapshot(db_session, town.id)

    # Force a duplicate source ID after the new points have been written.
    town.tile_areas = WKTElement(f"MULTIPOLYGON({VILLAGE})", srid=SRID)
    await db_session.commit()
    extract = addresses.extract_candidates

    def duplicate_way(path: Path, bounds: addresses.BBox) -> addresses.Candidates:
        found = extract(path, bounds)
        found.streets.append(found.streets[0])
        return found

    monkeypatch.setattr(addresses, "extract_candidates", duplicate_way)
    with pytest.raises(IntegrityError, match="pk_streets"):
        await addresses.refresh_addresses(town.id, region)
    assert await snapshot(db_session, town.id) == before
