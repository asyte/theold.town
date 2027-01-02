"""Synthetic Pontiac fixtures in the local OSM tables, with no remote geocoder."""

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SRID, utc_now
from app.geocoding import GeocodeResult, geocode
from app.models.geocoding import AddressPoint, Street
from app.models.municipality import Municipality
from app.models.photo import GeographicLocation, Photograph, PhotoStatus

pytestmark = pytest.mark.asyncio

AREA = "((-83.30 42.6,-83.20 42.6,-83.20 42.7,-83.30 42.7,-83.30 42.6))"


def geometry(wkt: str) -> WKTElement:
    return WKTElement(wkt, srid=SRID)


@pytest_asyncio.fixture
async def pontiac(db_session: AsyncSession) -> Municipality:
    town = await add_municipality(db_session, "pontiac")
    town.tile_areas = geometry(f"MULTIPOLYGON({AREA})")
    # Two connected ways form a right angle, so a straight line between
    # houses would put the pin off the street.
    for osm_id, line in enumerate(
        [
            "-83.28 42.62,-83.28 42.66",
            "-83.28 42.66,-83.24 42.66",
        ],
        1,
    ):
        db_session.add(
            Street(
                municipality_id=town.id,
                osm_id=osm_id,
                name="North Saginaw Street",
                old_name="Old Plank Road;Mill Avenue",
                alt_name="Market St",
                geometry=geometry(f"MULTILINESTRING(({line}))"),
            )
        )
    for number, point in [(100, "-83.279 42.62"), (140, "-83.24 42.659")]:
        db_session.add(
            AddressPoint(
                municipality_id=town.id,
                osm_type="node",
                osm_id=number,
                house_number=str(number),
                street="N. Saginaw St",
                location=geometry(f"POINT({point})"),
            )
        )
    await db_session.flush()
    return town


async def add_photo(
    db: AsyncSession,
    town: Municipality,
    *,
    published: bool = True,
    point: str | None = "-83.25 42.65",
    current: str = "7 First Avenue",
    historical: str = "7 Canal Street",
) -> None:
    photo = Photograph(
        municipality_id=town.id,
        current_address=current,
        historical_address=historical,
        status=PhotoStatus.PUBLISHED if published else PhotoStatus.DRAFT,
        published_at=utc_now() if published else None,
    )
    db.add(photo)
    await db.flush()
    db.add(
        GeographicLocation(
            photograph_id=photo.id,
            subject=geometry(f"POINT({point})") if point else None,
            camera=geometry("POINT(-83.26 42.66)"),
        )
    )
    await db.flush()


@pytest.mark.parametrize(
    ("query", "kind", "point", "confidence"),
    [
        ("100 NORTH Saginaw Street Apt 5", "exact", (-83.279, 42.62), 1.0),
        ("110 N Saginaw St.", "interpolated", (-83.28, 42.64), 0.85),
        ("130 N Saginaw St", "interpolated", (-83.26, 42.66), 0.85),
        ("151 N Saginaw St", "nearest", (-83.24, 42.659), 0.7),
        ("N Saginaw St", "street", (-83.28, 42.66), 0.4),
        ("Mill Ave", "street", (-83.28, 42.66), 0.4),
        ("Market Street", "street", (-83.28, 42.66), 0.4),
    ],
)
async def test_osm_matches(
    db_session: AsyncSession,
    pontiac: Municipality,
    query: str,
    kind: str,
    point: tuple[float, float],
    confidence: float,
) -> None:
    result = await geocode(query, pontiac, db=db_session)
    assert result is not None
    assert result.point == pytest.approx(point, abs=1e-8)
    assert result.match_type == kind
    assert result.confidence == confidence


@pytest_asyncio.fixture
async def mile_roads(db_session: AsyncSession) -> Municipality:
    town = await add_municipality(db_session, "mile-roads")
    town.tile_areas = geometry(f"MULTIPOLYGON({AREA})")
    for mile, lat in [(6, 42.62), (7, 42.64), (8, 42.66)]:
        db_session.add(
            Street(
                municipality_id=town.id,
                osm_id=mile,
                name=f"{mile} Mile Road",
                geometry=geometry(f"MULTILINESTRING((-83.28 {lat},-83.22 {lat}))"),
            )
        )
    await db_session.flush()
    return town


@pytest.mark.parametrize(
    ("query", "lat"), [("6 Mile Road", 42.62), ("7 Mile Road", 42.64), ("8 Mile Road", 42.66)]
)
async def test_numbered_street_midpoint(mile_roads: Municipality, query: str, lat: float) -> None:
    assert await geocode(query, mile_roads) == GeocodeResult((-83.25, lat), "street", 0.4)


async def test_house_on_numbered_street(db_session: AsyncSession, mile_roads: Municipality) -> None:
    db_session.add(
        AddressPoint(
            municipality_id=mile_roads.id,
            osm_type="node",
            osm_id=123,
            house_number="123",
            street="8 Mile Road",
            location=geometry("POINT(-83.27 42.66)"),
        )
    )
    await db_session.flush()
    assert await geocode("123 8 Mile Rd", mile_roads) == GeocodeResult(
        (-83.27, 42.66), "exact", 1.0
    )
    assert await geocode("8 Mile Rd", mile_roads) == GeocodeResult((-83.25, 42.66), "street", 0.4)


async def test_typo_and_direction(db_session: AsyncSession, pontiac: Municipality) -> None:
    for typo in ("140 N Saginw St", "140 N Sagniaw St"):
        result = await geocode(typo, pontiac, db=db_session)
        assert result and result.point == (-83.24, 42.659)
        assert 0 < result.confidence < 1
    for query in (
        "140 South Saginaw St",
        "100 N Saginaw Ave",
        "100 N Ash St",
        "100",
        "",
        "!" * 300,
    ):
        assert await geocode(query, pontiac, db=db_session) is None


async def test_photo_subject_and_precedence(
    db_session: AsyncSession, pontiac: Municipality
) -> None:
    await add_photo(db_session, pontiac)
    await add_photo(db_session, pontiac, current="110 N Saginaw Street", historical="Market Street")
    for query in ("7 Canal St.", "Canal", "7 1st Ave, Suite B", "Market St"):
        assert await geocode(query, pontiac, db=db_session) == GeocodeResult(
            (-83.25, 42.65), "photo", 0.54 if query == "Canal" else 0.6
        )
    assert await geocode("8 Canal St", pontiac, db=db_session) is None
    result = await geocode("110 N Saginaw St", pontiac, db=db_session)
    assert result and result.match_type == "interpolated"
    result = await geocode("N Saginaw St", pontiac)
    assert result and result.match_type == "street"


async def test_directionless_numbers_stay_on_one_street(
    db_session: AsyncSession, pontiac: Municipality
) -> None:
    db_session.add(
        AddressPoint(
            municipality_id=pontiac.id,
            osm_type="node",
            osm_id=165,
            house_number="165",
            street="South Saginaw Street",
            location=geometry("POINT(-83.28 42.61)"),
        )
    )
    await db_session.flush()
    assert await geocode("150 Saginaw St", pontiac) == GeocodeResult(
        (-83.24, 42.659), "nearest", pytest.approx(0.63)
    )


async def test_similar_modern_name_cannot_hide_an_old_address(
    db_session: AsyncSession, pontiac: Municipality
) -> None:
    await add_photo(db_session, pontiac, historical="100 N Sagina Street")
    assert await geocode("100 N Sagina St", pontiac) == GeocodeResult((-83.25, 42.65), "photo", 0.6)


async def test_private_unlocated_and_foreign_data_are_excluded(
    db_session: AsyncSession, pontiac: Municipality
) -> None:
    other = await add_municipality(db_session, "other")
    other.tile_areas = geometry(f"MULTIPOLYGON({AREA})")
    await add_photo(db_session, pontiac)
    await add_photo(db_session, other, published=False)
    await add_photo(db_session, other, point=None)
    await add_photo(db_session, other, point="-83.40 42.65")
    for query in ("7 Canal St", "7 First Avenue", "100 N Saginaw St", "Market Street"):
        assert await geocode(query, other, db=db_session) is None


async def test_changed_areas_before_reimport(
    db_session: AsyncSession, pontiac: Municipality
) -> None:
    hole = "(-83.29 42.65,-83.29 42.67,-83.27 42.67,-83.27 42.65,-83.29 42.65)"
    pontiac.tile_areas = geometry(f"MULTIPOLYGON({AREA[:-1]},{hole}))")
    await db_session.flush()
    assert await geocode("110 N Saginaw St", pontiac, db=db_session) == GeocodeResult(
        (-83.279, 42.62), "nearest", 0.7
    )
    result = await geocode("N Saginaw St", pontiac, db=db_session)
    assert result and (result.point[0] >= -83.27 or result.point[1] <= 42.65)
    pontiac.tile_areas = None
    await db_session.flush()
    for query in ("100 N Saginaw St", "N Saginaw St"):
        assert await geocode(query, pontiac, db=db_session) is None
