"""Public search against the same local street and house data as geocoding."""

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_geocoding import geometry, pontiac

from app.config import get_settings
from app.db import get_session, utc_now
from app.main import create_app
from app.models.municipality import Municipality, MunicipalityStatus
from app.models.photo import GeographicLocation, Photograph, PhotoStatus

__all__ = ["pontiac"]
pytestmark = pytest.mark.asyncio
SITE = "https://pontiac.theold.town"
ADDRESS = "100 N Saginaw St"
EMPTY = {
    "point": None,
    "groups": [{"kind": "nearby", "photos": []}, {"kind": "text", "photos": []}],
}


@pytest_asyncio.fixture
async def client(db_session: AsyncSession, pontiac: Municipality) -> AsyncIterator[AsyncClient]:
    pontiac.status = MunicipalityStatus.PUBLISHED
    pontiac.published_at = utc_now()
    await db_session.flush()
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url=SITE) as client:
        yield client


async def photo(
    db: AsyncSession,
    town: Municipality,
    title: str | None,
    latitude: float | None = None,
    status: PhotoStatus = PhotoStatus.PUBLISHED,
    **fields: str,
) -> Photograph:
    item = Photograph(
        municipality_id=town.id, title=title, status=status, published_at=utc_now(), **fields
    )
    db.add(item)
    await db.flush()
    if latitude is not None:
        db.add(
            GeographicLocation(
                photograph_id=item.id,
                subject=geometry(f"POINT(-83.279 {latitude})"),
                camera=geometry("POINT(-83.279 42.62)"),
            )
        )
        await db.flush()
    return item


@pytest.mark.parametrize(
    ("minimum", "expected"),
    [(1, [111]), (2, [111, 222, 333]), (5, [111, 222, 333, 444])],
)
async def test_radius_stops_at_first_sufficient_step_or_cap(
    client: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    minimum: int,
    expected: list[int],
) -> None:
    settings = get_settings()
    settings.search_radius_metres = 200
    settings.search_max_radius_metres = 500
    settings.search_min_photos = minimum
    for offset in (5, 3, 4, 1, 2):
        await photo(db_session, pontiac, f"Depot {offset}", 42.62 + offset / 1000)
    response = await client.get("/search", params={"q": ADDRESS})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["point"] == [-83.279, 42.62]
    nearby, text = result["groups"]
    assert [p["distance_metres"] for p in nearby["photos"]] == expected
    assert [p["title"] for p in nearby["photos"]] == [
        f"Depot {n + 1}" for n in range(len(expected))
    ]
    assert text["photos"] == []


async def test_text_fields_and_ranking(
    client: AsyncClient, db_session: AsyncSession, pontiac: Municipality
) -> None:
    await photo(db_session, pontiac, None, text="Opening day at the new courthouse")
    await photo(db_session, pontiac, "Courthouse")
    await photo(db_session, pontiac, "Courthous")
    await photo(db_session, pontiac, "Iron bridge")
    await photo(
        db_session,
        pontiac,
        "Bridge",
        photographer="Mary Baker",
        current_address="42 Woodward Avenue",
        historical_address="15 Water Street",
    )
    for query, titles in [
        ("  COURTHOUSE  ", ["Courthouse", None, "Courthous"]),
        ("Baker", ["Bridge"]),
        ("Woodward", ["Bridge"]),
        ("Water", ["Bridge"]),
        ("Baker bridge", ["Bridge"]),
        ("openning", [None]),
        ("zeppelin", []),
    ]:
        data = (await client.get("/search", params={"q": query})).json()
        assert data["point"] is None
        assert data["groups"][0] == EMPTY["groups"][0]
        matches = data["groups"][1]["photos"]
        assert [p["title"] for p in matches] == titles
        assert all(p["point"] is None for p in matches)


async def test_mixed_search_is_public_and_local_in_both_groups(
    client: AsyncClient, db_session: AsyncSession, pontiac: Municipality
) -> None:
    other = await add_municipality(db_session, "dwight")
    other.status = MunicipalityStatus.PUBLISHED
    other.published_at = utc_now()
    await photo(db_session, other, "Saginaw", 42.66)
    for status in PhotoStatus:
        if status != PhotoStatus.PUBLISHED:
            await photo(db_session, pontiac, "Saginaw", 42.66, status)
    local = await photo(db_session, pontiac, "Saginaw", 42.66, slug="saginaw")
    hit = {
        "id": str(local.id),
        "title": "Saginaw",
        "point": [-83.279, 42.66],
        "photo_url": f"/photos/{local.id}-saginaw",
    }
    result = (await client.get("/search?q=Saginaw")).json()
    assert result["point"] == pytest.approx([-83.28, 42.66], abs=1e-8)
    assert result["groups"] == [
        {"kind": "nearby", "photos": [hit | {"distance_metres": 82}]},
        {"kind": "text", "photos": [hit]},
    ]
    for host in ("theold.town", "admin.theold.town", "unknown.theold.town"):
        assert (await client.get(f"https://{host}/search?q=Saginaw")).status_code == 404


async def test_html_results_without_tiles(
    client: AsyncClient, db_session: AsyncSession, pontiac: Municipality
) -> None:
    near = await photo(db_session, pontiac, "Depot", 42.66)
    mention = await photo(db_session, pontiac, "Old Plank Road <east>")
    params = {"q": "Old Plank Road"}
    api = await client.get(
        "/search", params=params, headers={"Accept": "application/json, text/html;q=0.5"}
    )
    assert api.headers["vary"] == "Accept"
    nearby, text = api.json()["groups"]
    assert nearby["photos"][0]["id"] == str(near.id)
    assert text["photos"][0]["id"] == str(mention.id)
    page = await client.get("/search", params=params, headers={"Accept": "text/html"})
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert "Accept" in page.headers["vary"].split(", ")
    assert "The interactive map is unavailable." in page.text
    assert "Near Old Plank Road" in page.text
    assert "82 m away" in page.text
    assert "Old Plank Road &lt;east&gt;" in page.text
    assert page.text.index(nearby["photos"][0]["photo_url"]) < page.text.index(
        text["photos"][0]["photo_url"]
    )


async def test_query_bounds(client: AsyncClient) -> None:
    for query in ("", "?q=", "?q=%20%20", "?q=" + "a" * 256):
        assert (await client.get("/search" + query)).json() == EMPTY
    for query in ("a" * 257, "a" * 5000, "a\x00b"):
        response = await client.get("/search", params={"q": query})
        assert response.status_code == 422
        assert response.json() == {"detail": "q"}


async def test_requests_per_ip(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr("app.public.search.monotonic", lambda: now)
    first = {"X-Forwarded-For": "192.0.2.1"}
    second = {"X-Forwarded-For": "192.0.2.2"}
    for _ in range(get_settings().search_requests_per_minute - 1):
        assert (await client.get("/search", headers=first)).status_code == 200
    assert (await client.get("/search?q=one", headers=first)).status_code == 200
    now += 2.5
    api = await client.get("/search?q=two", headers=first | {"Accept": "application/json"})
    page = await client.get("/search?q=two", headers=first | {"Accept": "text/html"})
    for blocked in (api, page):
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"] == "58"
        assert blocked.headers["cache-control"] == "no-store"
        assert "Accept" in blocked.headers["vary"].split(", ")
    assert api.json() == {"detail": "Too Many Requests"}
    assert page.headers["content-type"].startswith("text/html")
    assert "Too many searches" in page.text
    assert "Try again in 58 seconds." in page.text
    assert 'href="/#map"' in page.text and 'href="/photos"' in page.text
    assert 'name="q"' in page.text and 'value="two"' in page.text
    assert (await client.get("/search?q=one", headers=second)).status_code == 200
    now += 57.5
    assert (await client.get("/search?q=one", headers=first)).status_code == 200
