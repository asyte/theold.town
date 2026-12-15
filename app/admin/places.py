"""The place search behind the "new municipality" autocomplete (M1.037):
`GET /places/search?q=Pont` on the admin host, for the admin only.

Answers JSON, best match first, from the local Census list (`app/places/search.py`):

    {"results": [{"id": "census:2665440", "label": "Pontiac, Michigan (city)"}]}

Nothing is sent to any other service. The homepage's public search (M5.013) calls
the same `search_places`, with its own route and limits.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.authorization import require_admin
from app.db import get_session
from app.hosts import SiteKind, site_route
from app.models.user import User
from app.places.search import DEFAULT_LIMIT, MAX_LIMIT, MAX_QUERY_LENGTH, search_places

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

SEARCH_PATH = "/places/search"
CENSUS_PREFIX = "census:"
OSM_PREFIX = "osm:"


@router.get(SEARCH_PATH)
async def place_search(
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
    q: Annotated[str, Query(max_length=MAX_QUERY_LENGTH)] = "",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> JSONResponse:
    places = await search_places(db, q, limit)
    return JSONResponse(
        {"results": [{"id": CENSUS_PREFIX + p.geoid, "label": p.label} for p in places]},
        headers={"Cache-Control": "no-store"},
    )
