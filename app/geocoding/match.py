"""Local geocoding for the public map. Queries stay in the request and local database."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_object_session

from app.config import get_settings
from app.db import get_sessionmaker
from app.geocoding.normalize import Address, normalize_address
from app.hosts import HostedMunicipality
from app.models.geocoding import AddressPoint, Street
from app.models.municipality import Municipality
from app.models.photo import GeographicLocation, Photograph

type Point = tuple[float, float]
type MatchType = Literal["exact", "interpolated", "nearest", "photo", "street"]

MAX_QUERY_LENGTH = 256

# A missing directional or street type is less specific than an exact key,
# but still ranks ahead of a guess based on spelling.
_SAME_NAME = 0.9


@dataclass(frozen=True)
class GeocodeResult:
    """WGS 84 (longitude, latitude). Confidence ranks matches, it isn't a probability."""

    point: Point
    match_type: MatchType
    confidence: float


def _trigrams(name: str) -> set[str]:
    padded = f"  {name} "
    return {padded[i : i + 3] for i in range(len(name) + 1)}


def _score(query: Address, candidate: Address) -> float:
    # Only the name can be misspelled. Don't confuse North and South Saginaw,
    # or let a shared "Street" or house number outweigh an unrelated name.
    if query.direction and candidate.direction and query.direction != candidate.direction:
        return 0
    if query.suffix and candidate.suffix and query.suffix != candidate.suffix:
        return 0
    score = 1.0
    if query.name != candidate.name:
        if query.name.isdecimal() or candidate.name.isdecimal():
            return 0
        a, b = _trigrams(query.name), _trigrams(candidate.name)
        similarity = len(a & b) / len(a | b)
        if similarity < 0.3:
            return 0
        score = similarity * 0.85
    if query.direction != candidate.direction or query.suffix != candidate.suffix:
        score *= _SAME_NAME
    return score


async def _house(
    db: AsyncSession, town: UUID, query: Address
) -> tuple[GeocodeResult | None, float]:
    # Normalize the distinct OSM spellings once per street, not per building.
    names = await db.scalars(
        select(AddressPoint.street).where(AddressPoint.municipality_id == town).distinct()
    )
    keys = {s: normalize_address(s, street_only=True) for s in names}
    scores = {key: _score(query, key) for key in keys.values()}
    best = max(scores.values(), default=0)
    if not best:
        return None, 0
    points = await db.execute(
        select(
            AddressPoint.street,
            AddressPoint.house_number,
            func.ST_X(AddressPoint.location),
            func.ST_Y(AddressPoint.location),
        )
        .join(Municipality)
        .where(
            Municipality.id == town,
            AddressPoint.street.in_([name for name, key in keys.items() if scores[key] == best]),
            func.ST_Covers(Municipality.tile_areas, AddressPoint.location),
        )
        .order_by(AddressPoint.osm_type, AddressPoint.osm_id)
    )
    # A query without a direction can match both N and S. Never use a
    # lower number from one street and an upper number from another.
    groups: dict[Address, dict[int, Point]] = {}
    for street, number, x, y in points:
        number = number.strip().casefold()
        if number == query.number:
            return GeocodeResult((x, y), "exact", best), best
        if number.isdecimal() and len(number) <= 10:
            groups.setdefault(keys[street], {}).setdefault(int(number), (x, y))
    if not groups or not query.number.isdecimal():
        return None, 0
    wanted = int(query.number)
    key = min(groups, key=lambda k: min(abs(n - wanted) for n in groups[k]))
    return await _estimate(db, town, key, wanted, groups[key], best), best


async def _street_names(
    db: AsyncSession,
    town: UUID,
    query: Address,
    *,
    full_street: Address | None = None,
    interpolate: bool = False,
) -> tuple[list[str], float]:
    streets = await db.execute(
        select(Street.name, Street.old_name, Street.alt_name)
        .where(Street.municipality_id == town)
        .distinct()
    )
    exact_names: set[str] = set()
    scores: dict[str, float] = {}
    for name, old, alt in streets:
        spellings = [name]
        if not interpolate:
            spellings.extend((old or "").split(";"))
            spellings.extend((alt or "").split(";"))
        for spelling in spellings:
            if spelling:
                candidate = normalize_address(spelling, street_only=True)
                # A leading number can belong to the street itself ("8 Mile Road").
                if candidate == full_street:
                    exact_names.add(name)
                    break
                # Only project house numbers onto the street they belong to.
                if interpolate and candidate.name != query.name:
                    continue
                score = _score(query, candidate)
                scores[name] = max(scores.get(name, 0), score)
    if exact_names:
        return sorted(exact_names), 1.0
    best = max(scores.values(), default=0)
    return [name for name, score in scores.items() if best and score == best], best


# Re-clip while an area edit is waiting for its import. Merge connected ways
# before measuring along them. Never interpolate across a gap or polygon hole.
_LINES = """
    WITH street AS (
        SELECT ST_LineMerge(ST_Union(ST_CollectionExtract(
            ST_Intersection(m.tile_areas, s.geometry), 2
        ))) AS line
        FROM streets s JOIN municipality m ON m.id = s.municipality_id
        WHERE m.id = :town AND s.name = ANY(:names)
    )
"""
_MIDDLE = text(
    _LINES  # noqa: S608 - constant SQL, all values bound separately
    + """
    SELECT ST_X(p), ST_Y(p) FROM (
        SELECT CASE WHEN GeometryType(line) = 'LINESTRING'
            THEN ST_LineInterpolatePoint(line, 0.5)
            ELSE ST_ClosestPoint(line, ST_Centroid(line)) END AS p
        FROM street WHERE NOT ST_IsEmpty(line)
    ) midpoint
"""
)
_INTERPOLATE = text(
    _LINES  # noqa: S608 - constant SQL, all values bound separately
    + """
    , parts AS (
        SELECT (ST_Dump(line)).geom AS part,
               ST_SetSRID(ST_MakePoint(:x1, :y1), 4326) AS a,
               ST_SetSRID(ST_MakePoint(:x2, :y2), 4326) AS b
        FROM street
    ), positions AS (
        SELECT part, ST_LineLocatePoint(part, a) AS start_pos,
               ST_LineLocatePoint(part, b) AS end_pos,
               rank() OVER (ORDER BY ST_Distance(part, a)) AS near_a,
               rank() OVER (ORDER BY ST_Distance(part, b)) AS near_b
        FROM parts
    )
    SELECT ST_X(p), ST_Y(p) FROM (
        SELECT ST_LineInterpolatePoint(part,
            start_pos + (end_pos - start_pos) * :fraction) AS p
        FROM positions WHERE near_a = 1 AND near_b = 1
        ORDER BY part LIMIT 1
    ) interpolated
"""
)


async def _estimate(
    db: AsyncSession,
    town: UUID,
    street: Address,
    number: int,
    points: dict[int, Point],
    score: float,
) -> GeocodeResult:
    below = max((n for n in points if n < number), default=None)
    above = min((n for n in points if n > number), default=None)
    if below is not None and above is not None:
        names, _ = await _street_names(db, town, street, interpolate=True)
        x1, y1 = points[below]
        x2, y2 = points[above]
        row = (
            await db.execute(
                _INTERPOLATE,
                {
                    "town": town,
                    "names": names,
                    "x1": x1,
                    "y1": y1,
                    "x2": x2,
                    "y2": y2,
                    "fraction": (number - below) / (above - below),
                },
            )
        ).first()
        if row:
            return GeocodeResult((row[0], row[1]), "interpolated", score * 0.85)
    nearest = min(points, key=lambda n: (abs(n - number), n))
    return GeocodeResult(points[nearest], "nearest", score * 0.7)


async def _photo(
    db: AsyncSession, town: UUID, query: Address, street_score: float, house_score: float
) -> GeocodeResult | None:
    subject = GeographicLocation.subject
    current, historical = Photograph.current_address, Photograph.historical_address
    statement = (
        select(current, historical, func.ST_X(subject), func.ST_Y(subject))
        .select_from(Photograph)
        .join(GeographicLocation)
        .join(Municipality, Municipality.id == Photograph.municipality_id)
        .where(
            Photograph.municipality_id == town,
            Photograph.is_public,
            or_(current.is_not(None), historical.is_not(None)),
            func.ST_Covers(Municipality.tile_areas, subject),
        )
        .order_by(Photograph.id)
    )
    # Use pg_trgm to discard unrelated photo addresses before fetching subjects.
    # Written ordinals like "First" share no trigrams with "1st".
    if query.name.isalpha() and len(query.name) >= 4:
        statement = statement.where(
            or_(
                func.word_similarity(query.name, current) >= 0.25,
                func.word_similarity(query.name, historical) >= 0.25,
            )
        )
    best = house_score
    result = None
    for now, then, x, y in await db.execute(statement):
        for address in (now, then):
            if not address:
                continue
            candidate = normalize_address(address)
            if query.number and query.number != candidate.number:
                continue
            score = _score(query, candidate)
            if score < _SAME_NAME and score < street_score:
                continue
            # A street-only search belongs at its midpoint, not at a random
            # numbered photo. Keep the photo as a fallback for vanished streets.
            if not query.number and candidate.number and street_score >= score:
                continue
            if score > best:
                best = score
                result = GeocodeResult((x, y), "photo", score * 0.6)
    return result


async def geocode(
    query: str, municipality: HostedMunicipality | Municipality, *, db: AsyncSession | None = None
) -> GeocodeResult | None:
    """Resolve a local address without logging it.

    Reuse the request session when supplied or attached to the municipality.
    A cached host record can also be used on its own.
    """
    if len(query) > MAX_QUERY_LENGTH:
        return None
    address = normalize_address(query)
    if not address.name:
        return None
    full_street = normalize_address(query, street_only=True) if address.number else None
    if db is None and isinstance(municipality, Municipality):
        db = async_object_session(municipality)
    if db is not None:
        return await _lookup(db, municipality.id, address, full_street)
    async with get_sessionmaker(get_settings())() as session:
        return await _lookup(session, municipality.id, address, full_street)


async def _lookup(
    db: AsyncSession, town: UUID, address: Address, full_street: Address | None
) -> GeocodeResult | None:
    house, house_score = None, 0.0
    if address.number:
        house, house_score = await _house(db, town, address)
        if house_score >= _SAME_NAME:
            return house
    # A similar modern street shouldn't hide an exact historical name.
    names, street_score = await _street_names(db, town, address, full_street=full_street)
    if photo := await _photo(db, town, address, street_score, house_score):
        return photo
    if house and house_score >= street_score:
        return house
    if names:
        row = (await db.execute(_MIDDLE, {"town": town, "names": names})).first()
        if row:
            return GeocodeResult((row[0], row[1]), "street", street_score * 0.4)
    return None
