"""Municipality photo search. See docs/api/search.md for the JSON contract."""

from collections import OrderedDict
from ipaddress import IPv4Address, IPv6Address
from math import ceil
from time import monotonic
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import SRID
from app.geocoding import geocode
from app.geocoding.match import Point
from app.hosts import HostedMunicipality
from app.models.photo import GeographicLocation, Photograph
from app.public import photo_url


class SearchLimiter:
    """One minute per IP from its first request. Only the app event loop uses this."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._windows: OrderedDict[IPv4Address | IPv6Address | None, tuple[float, int]] = (
            OrderedDict()
        )

    def retry_after(self, ip: IPv4Address | IPv6Address | None) -> int:
        now = monotonic()
        # Windows stay in expiry order. Bound memory even during a burst of new IPs.
        while self._windows and next(iter(self._windows.values()))[0] <= now:
            self._windows.popitem(last=False)
        if ip not in self._windows and len(self._windows) >= 10_000:
            self._windows.popitem(last=False)
        expires, count = self._windows.get(ip, (now + 60, 0))
        if count >= self.limit:
            return ceil(expires - now)
        self._windows[ip] = expires, count + 1
        return 0


type Photo = dict[str, object]


def _photo(
    photo_id: UUID, title: str | None, slug: str | None, x: float | None, y: float | None
) -> Photo:
    return {
        "id": str(photo_id),
        "title": title,
        "photo_url": photo_url(photo_id, slug),
        "point": (x, y) if x is not None else None,
    }


_SUBJECT = GeographicLocation.subject
_PHOTOS = (
    select(
        Photograph.id, Photograph.title, Photograph.slug, func.ST_X(_SUBJECT), func.ST_Y(_SUBJECT)
    )
    .outerjoin(GeographicLocation)
    .where(Photograph.is_public)
)


async def _nearby(db: AsyncSession, town: UUID, point: Point, settings: Settings) -> list[Photo]:
    # Geography measures in metres. Sort on the full distance before rounding.
    subject = cast(_SUBJECT, Geography)
    pin = cast(func.ST_SetSRID(func.ST_MakePoint(*point), SRID), Geography)
    distance = func.ST_Distance(subject, pin)
    statement = (
        _PHOTOS.add_columns(distance)
        .where(Photograph.municipality_id == town)
        .order_by(distance, Photograph.id)
    )
    radius = settings.search_radius_metres
    while True:
        rows = (await db.execute(statement.where(func.ST_DWithin(subject, pin, radius)))).all()
        if len(rows) >= settings.search_min_photos or radius >= settings.search_max_radius_metres:
            break
        radius = min(radius * 2, settings.search_max_radius_metres)
    return [
        _photo(key, title, slug, x, y) | {"distance_metres": round(metres)}
        for key, title, slug, x, y, metres in rows
    ]


async def _mentions(db: AsyncSession, town: UUID, query: str) -> list[Photo]:
    fields = (
        Photograph.title,
        Photograph.text,
        Photograph.photographer,
        Photograph.historical_address,
        Photograph.current_address,
    )
    # Keep names and common street words. Plain text can match across fields
    # in any order. Compare whole words for typos even in a long description.
    document = func.to_tsvector("simple", func.concat_ws(" ", *fields))
    terms = func.plainto_tsquery("simple", query)
    matches = document.bool_op("@@")(terms)
    similarity = func.greatest(*(func.strict_word_similarity(query, field) for field in fields))
    # A lone shared word such as "bridge" in "Baker bridge" is weak evidence.
    threshold = 0.6 if len(query.split()) > 1 else 0.4
    exact_title = func.lower(func.coalesce(Photograph.title, "")) == func.lower(query)
    statement = _PHOTOS.where(
        Photograph.municipality_id == town,
        or_(matches, similarity >= threshold),
    ).order_by(
        exact_title.desc(),
        matches.desc(),
        similarity.desc().nulls_last(),
        func.ts_rank_cd(document, terms).desc(),
        Photograph.id,
    )
    return [_photo(*row) for row in await db.execute(statement)]


async def search_photos(
    db: AsyncSession, town: HostedMunicipality, query: str, settings: Settings
) -> dict[str, object]:
    match = await geocode(query, town, db=db) if query else None
    nearby = await _nearby(db, town.id, match.point, settings) if match else []
    mentions = await _mentions(db, town.id, query) if query else []
    return {
        "point": match.point if match else None,
        "groups": [
            {"kind": "nearby", "photos": nearby},
            {"kind": "text", "photos": mentions},
        ],
    }
