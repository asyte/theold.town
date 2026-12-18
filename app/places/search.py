"""Searching the local list of US places (`place`, from the Census Gazetteer) by name.

Used by the admin's "new municipality" autocomplete (M1.037) and later the
homepage's town search (M5.013). Everything happens in our own database: nothing is
sent anywhere while someone types.

The name is matched with PostgreSQL's trigram search (pg_trgm), on `search_name`
(lowercase, without accents), so "Pont" finds Pontiac by its start and "Pontaic"
or "Springfeild" still find the right place. Text after a comma narrows the state:
"Pontiac, MI" or "Pontiac, Mich".

Ranking: the exact name first, then names that start with the text, then the
closest; among equals, cities, villages and other incorporated places before
townships, and those before census-designated places, larger before smaller.
"""

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.place import STATE_NAMES, Place, PlaceLevel
from app.places.gazetteer import fold

MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100
DEFAULT_LIMIT = 10
MAX_LIMIT = 50


def _states(text: str) -> list[str] | None:
    """Prefer an exact postal code ("MI") over a state name prefix ("Mich").
    Return None if nothing was given and an empty list if nothing matches."""
    wanted = fold(text).strip().rstrip(".")
    if not wanted:
        return None
    postal_code = wanted.upper()
    if postal_code in STATE_NAMES:
        return [postal_code]
    return [code for code, name in STATE_NAMES.items() if fold(name).startswith(wanted)]


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def search_places(db: AsyncSession, text: str, limit: int = DEFAULT_LIMIT) -> list[Place]:
    """The places best matching `text`, best first, at most `limit`. Empty for text
    shorter than `MIN_QUERY_LENGTH`."""
    name_part, _comma, state_part = text[:MAX_QUERY_LENGTH].partition(",")
    query = " ".join(fold(name_part).split())
    if len(query) < MIN_QUERY_LENGTH:
        return []
    limit = max(1, min(limit, MAX_LIMIT))
    prefix = _escape_like(query) + "%"
    starts = Place.search_name.like(prefix, escape="\\")
    # Incorporated places, then townships and towns, then CDPs.
    tier = case(
        (Place.kind == "CDP", 2),
        (Place.level == PlaceLevel.COUNTY_SUBDIVISION, 1),
        else_=0,
    )
    statement = (
        select(Place)
        .where(or_(starts, Place.search_name.op("%")(query)))
        .order_by(
            (Place.search_name == query).desc(),
            starts.desc(),
            func.similarity(Place.search_name, query).desc(),
            tier,
            Place.land_area.desc(),
            Place.geoid,
        )
        .limit(limit)
    )
    states = _states(state_part)
    if states is not None:
        if not states:
            return []
        statement = statement.where(Place.state.in_(states))
    return list(await db.scalars(statement))
