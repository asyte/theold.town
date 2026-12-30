"""Finding a municipality by name and creating it from its outline, against
PostgreSQL (M1.037): the Gazetteer import, the trigram search and its endpoint, and
the creation flow with TIGERweb and Nominatim mocked (app/places/,
app/admin/places.py, app/admin/municipalities.py)."""

import json
import math
import re
from collections.abc import AsyncIterator, Callable
from datetime import date
from html import unescape
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_municipalities import (
    ADMIN_ORIGIN,
    PONTIAC_FORM,
    add_user,
    admin,
    by_subdomain,
    csrf_token,
    entries,
    settings,
    sign_in,
)

from app.admin import map_settings, municipalities
from app.auth.middleware import MAX_FORM_BYTES
from app.config import Settings
from app.db import get_session, utc_now
from app.geocoding.jobs import refresh_municipality_addresses
from app.main import create_app
from app.models.activity import ActivityAction
from app.models.municipality import BoundarySource, TilesStatus
from app.models.place import Place
from app.models.user import User, UserRole
from app.places import boundary, gazetteer
from app.places.search import search_places
from app.tiles.basemap import Overview
from app.tiles.jobs import generate_municipality_tiles

pytestmark = pytest.mark.asyncio

__all__ = ["admin", "settings"]  # fixtures used by name

GAZETTEER = Path(__file__).resolve().parent.parent / "data" / "gazetteer"

# A square around Pontiac, Michigan: about 7 by 11 km.
PONTIAC_OUTLINE = {
    "type": "Polygon",
    "coordinates": [
        [
            [-83.335, 42.604],
            [-83.248, 42.604],
            [-83.248, 42.700],
            [-83.335, 42.700],
            [-83.335, 42.604],
        ]
    ],
}
ANNECY = {
    "osm_type": "relation",
    "osm_id": 6791758,
    "name": "Annecy",
    "display_name": "Annecy, Haute-Savoie, Auvergne-Rhône-Alpes, France",
    "addresstype": "city",
    "address": {"city": "Annecy", "state": "Auvergne-Rhône-Alpes", "country_code": "fr"},
}
ANNECY_OUTLINE = {
    "type": "Polygon",
    "coordinates": [[[6.05, 45.83], [6.20, 45.83], [6.20, 45.97], [6.05, 45.97], [6.05, 45.83]]],
}


async def load_fixture(db: AsyncSession) -> gazetteer.ImportResult:
    result = await gazetteer.load(db, gazetteer.parse(gazetteer.find_files(GAZETTEER)))
    await db.commit()
    return result


# --- The import ---------------------------------------------------------------------


async def test_the_import_loads_the_fixture_and_can_run_again(db_session: AsyncSession) -> None:
    db_session.add(
        Place(
            geoid="9999999",
            level="place",
            name="Gone",
            kind="city",
            county="",
            state="MI",
            search_name="gone",
            location="SRID=4326;POINT(0 0)",
            land_area=1,
        )
    )
    await db_session.flush()

    first = await load_fixture(db_session)
    assert first == gazetteer.ImportResult(places=8, subdivisions=4)
    second = await load_fixture(db_session)
    assert second == first
    assert await db_session.scalar(select(func.count()).select_from(Place)) == 12
    assert await db_session.get(Place, "9999999") is None  # no longer listed: gone

    pontiac = await db_session.get(Place, "2665440")
    assert pontiac is not None and pontiac.label == "Pontiac, Michigan (city)"
    point = await db_session.scalar(
        select(func.ST_AsText(Place.location)).filter_by(geoid="2665440")
    )
    assert point == "POINT(-83.287363 42.649228)"


# --- The search ---------------------------------------------------------------------


@pytest_asyncio.fixture
async def places(db_session: AsyncSession) -> None:
    await load_fixture(db_session)


async def labels(db: AsyncSession, text: str) -> list[str]:
    return [place.label for place in await search_places(db, text)]


async def test_search_ranks_by_start_then_kind_then_size(
    db_session: AsyncSession, places: None
) -> None:
    assert await labels(db_session, "Pont") == [
        "Pontiac, Michigan (city)",
        "Pontiac, Illinois (city)",
        "Pontiac Township, Livingston County, Illinois",
        "Pontiac Township, Cass County, North Dakota",
        "Pontiac, Missouri (CDP)",
    ]


async def test_search_forgives_typos_and_accents(db_session: AsyncSession, places: None) -> None:
    assert (await labels(db_session, "Pontaic"))[:2] == [
        "Pontiac, Michigan (city)",
        "Pontiac, Illinois (city)",
    ]
    assert (await labels(db_session, "springfeild"))[0] == "Springfield, Massachusetts (city)"
    assert await labels(db_session, "canon city") == ["Cañon City, Colorado (city)"]
    assert await labels(db_session, "coeur dalene") == ["Coeur d'Alene, Idaho (city)"]


async def test_search_narrows_by_state(db_session: AsyncSession, places: None) -> None:
    assert await labels(db_session, "Pontiac, IL") == [
        "Pontiac, Illinois (city)",
        "Pontiac Township, Livingston County, Illinois",
    ]
    assert await labels(db_session, "Pontiac, MI") == ["Pontiac, Michigan (city)"]
    assert await labels(db_session, "Pontiac, mi") == ["Pontiac, Michigan (city)"]
    assert await labels(db_session, "Pontiac, Mich") == ["Pontiac, Michigan (city)"]
    assert await labels(db_session, "Pontiac, M") == [
        "Pontiac, Michigan (city)",
        "Pontiac, Missouri (CDP)",
    ]
    assert await labels(db_session, "Pontiac, Atlantis") == []


async def test_search_ignores_short_and_odd_text(db_session: AsyncSession, places: None) -> None:
    assert await labels(db_session, "P") == []
    assert await labels(db_session, "%%") == []
    assert await labels(db_session, "__") == []


async def test_search_uses_the_trigram_index(db_session: AsyncSession, places: None) -> None:
    from sqlalchemy import text

    await db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(
        row[0]
        for row in await db_session.execute(
            text(
                "EXPLAIN SELECT * FROM place WHERE search_name LIKE 'pont%' OR search_name % 'pont'"
            )
        )
    )
    assert "ix_place_search_name_trgm" in plan


# --- The web pages ------------------------------------------------------------------

Handler = Callable[[httpx.Request], httpx.Response]


class Services:
    """Mocked TIGERweb and Nominatim; `requests` records what was asked."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.tigerweb: dict[str, dict[str, Any]] = {"2665440": PONTIAC_OUTLINE}
        self.lookup_properties: object = ANNECY
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            return httpx.Response(503)
        path = request.url.path
        if "/MapServer/" in path:
            geoid = request.url.params["where"].split("'")[1]
            outline = self.tigerweb.get(geoid) if path.endswith(("/4/query", "/1/query")) else None
            features = (
                [{"type": "Feature", "geometry": outline, "properties": {}}] if outline else []
            )
            return httpx.Response(200, json={"type": "FeatureCollection", "features": features})
        if path == "/search":
            found = [ANNECY] if "Annecy" in request.url.params["q"] else []
            return httpx.Response(200, json=found)
        if path == "/lookup" and request.url.params["osm_ids"] == "R6791758":
            feature = {
                "type": "Feature",
                "properties": self.lookup_properties,
                "geometry": ANNECY_OUTLINE,
            }
            return httpx.Response(200, json={"type": "FeatureCollection", "features": [feature]})
        return httpx.Response(200, json={"type": "FeatureCollection", "features": []})


@pytest.fixture
def services() -> Services:
    return Services()


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """The jobs the creation route queues, instead of sending them to Redis."""
    found: list[tuple[Any, ...]] = []

    def record(task: Any, *args: Any, **kwargs: Any) -> None:
        found.append((task, args, kwargs.get("dedupe_key")))

    monkeypatch.setattr(municipalities, "enqueue", record)
    monkeypatch.setattr(map_settings, "enqueue", record)
    return found


@pytest_asyncio.fixture
async def client(
    db_session: AsyncSession, settings: Settings, services: Services, places: None
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    app.dependency_overrides[get_session] = lambda: db_session

    async def lookups() -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(services)) as http:
            yield http

    app.dependency_overrides[municipalities.lookup_client] = lookups
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=ADMIN_ORIGIN) as admin_client:
        yield admin_client


def hidden(html: str, name: str) -> str:
    found = re.search(rf'<input type="hidden" name="{name}" value="([^"]*)"', html)
    assert found is not None, name
    return unescape(found.group(1))


def field(html: str, name: str) -> str:
    found = re.search(rf'name="{name}"[^>]* type="text" value="([^"]*)"', html)
    assert found is not None, name
    return unescape(found.group(1))


async def confirm(
    client: httpx.AsyncClient, page: httpx.Response, **changes: str
) -> httpx.Response:
    """Post the creation form as the page filled it in."""
    form = {
        "csrf_token": csrf_token(page.text),
        **{
            key: value
            for key, value in PONTIAC_FORM.items()
            if key not in {"name", "state_or_region", "subdomain"}
        },
        "name": field(page.text, "name"),
        "state_or_region": field(page.text, "state_or_region"),
        "country": changes.pop("country", "US"),
        "subdomain": field(page.text, "subdomain"),
    }
    for name in ("place", "place_label", "outline", "outline_source"):
        if f'name="{name}"' in page.text:
            form[name] = hidden(page.text, name)
    return await client.post("/municipalities/new", data=form | changes)


async def test_search_endpoint_answers_the_admin_with_json(
    client: httpx.AsyncClient, admin: User, services: Services
) -> None:
    await sign_in(client, admin)
    response = await client.get("/places/search", params={"q": "Pont", "limit": 2})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "results": [
            {"id": "census:2665440", "label": "Pontiac, Michigan (city)"},
            {"id": "census:1761015", "label": "Pontiac, Illinois (city)"},
        ]
    }
    assert services.requests == []  # nothing leaves the server while typing


async def test_search_endpoint_is_for_the_admin_only(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    from dbsupport import add_municipality

    pontiac = await add_municipality(db_session, "pontiac")
    here = await add_user(db_session, "here", UserRole.REPRESENTATIVE, pontiac.id)
    await sign_in(client, here)
    assert (await client.get("/places/search", params={"q": "Pont"})).status_code == 404
    assert (await client.get("/municipalities/new", params={"q": "Pont"})).status_code == 404


async def test_the_search_step_lists_places_without_javascript(
    client: httpx.AsyncClient, admin: User, services: Services
) -> None:
    await sign_in(client, admin)
    page = await client.get("/municipalities/new")
    assert page.status_code == 200
    assert 'data-place-search="/places/search"' in page.text
    results = await client.get("/municipalities/new", params={"q": "Pont"})
    assert '<a href="/municipalities/new?place=census:2665440">Pontiac, Michigan (city)</a>' in (
        results.text
    )
    none = await client.get("/municipalities/new", params={"q": "Atlantis"})
    assert "No place matches" in none.text
    assert services.requests == []


async def test_creating_pontiac_from_its_outline(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    admin: User,
    services: Services,
    settings: Settings,
    queued: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    overview = Overview("tiles/overview-test.pmtiles", date(2026, 12, 1), 6, utc_now())

    async def current(storage: Any) -> Overview:
        return overview

    monkeypatch.setattr(municipalities, "current_overview", current)
    await sign_in(client, admin)
    page = await client.get("/municipalities/new", params={"place": "census:2665440"})
    assert page.status_code == 200
    # Only the Census ID was sent, to TIGERweb's places layer.
    assert [str(r.url.params["where"]) for r in services.requests] == ["GEOID='2665440'"]
    assert '<h2 id="place-heading" tabindex="-1">Pontiac, Michigan (city)</h2>' in page.text
    assert "76.1 km² (29.4 sq mi)" in page.text  # the square's area
    assert re.search(r'data-tiles="[^"]*/tiles/overview-test.pmtiles"', page.text)
    assert "data-outline=" in page.text  # drawn on the overview map
    assert "blob:" in page.headers["content-security-policy"]  # the map's policy
    assert (field(page.text, "name"), field(page.text, "state_or_region")) == (
        "Pontiac",
        "Michigan",
    )
    assert field(page.text, "subdomain") == "pontiac"
    assert hidden(page.text, "outline_source") == "tigerweb"
    assert json.loads(hidden(page.text, "outline"))["type"] == "MultiPolygon"

    response = await confirm(client, page)
    assert response.status_code == 303, response.text
    pontiac = await by_subdomain(db_session, "pontiac")
    assert pontiac is not None
    assert (pontiac.boundary_source, pontiac.census_geoid) == (BoundarySource.TIGERWEB, "2665440")
    assert (pontiac.state_or_region, pontiac.country) == ("Michigan", "US")
    assert pontiac.tiles_status is TilesStatus.PENDING

    def scalar(expression: Any) -> Any:
        return db_session.scalar(
            select(expression).where(municipalities.Municipality.id == pontiac.id)
        )

    m = municipalities.Municipality
    outline_area = await scalar(func.ST_Area(func.Geography(m.boundary)))
    tile_area = await scalar(func.ST_Area(func.Geography(m.tile_areas)))
    assert 75.5e6 < outline_area < 76.5e6
    # The tile area is the outline plus 200 m all round: perimeter about 35.6 km.
    assert tile_area > outline_area + 0.95 * 35_600 * settings.outline_buffer_metres
    assert await scalar(func.ST_Contains(m.tile_areas, m.boundary))
    assert not await scalar(
        func.ST_Contains(
            m.tile_areas, func.Geometry(func.ST_Buffer(func.Geography(m.boundary), 300))
        )
    )
    # The default view: inside the outline, at the zoom that fits it.
    assert await scalar(func.ST_Contains(m.boundary, m.default_center))
    assert pontiac.default_zoom == 11

    key = str(pontiac.id)
    assert queued == [
        (generate_municipality_tiles, (key,), key),
        (refresh_municipality_addresses, (key,), key),
    ]
    (created,) = await entries(db_session, pontiac.id)
    assert created.action is ActivityAction.CREATED
    assert created.after is not None and created.after["boundary_source"] == "tigerweb"
    edit_page = await client.get(response.headers["location"])
    assert "Its map tiles are made from its outline." in edit_page.text


async def test_large_outline_survives_creation_and_map_save(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    admin: User,
    services: Services,
    settings: Settings,
    queued: list[tuple[Any, ...]],
) -> None:
    # B018: URL encoding alone pushes this 73.5 km² circle over 1 MiB. Keep
    # the same vertices in the map editor regardless of PostGIS buffer behaviour.
    settings.outline_buffer_metres = 0
    angles = (math.tau * i / 40_000 for i in range(40_000))
    ring = [
        [round(-88.63 + 0.05 * math.cos(a), 6), round(40.88 + 0.05 * math.sin(a), 6)]
        for a in angles
    ]
    ring.append(ring[0])
    services.tigerweb["1761015"] = {"type": "Polygon", "coordinates": [ring]}
    await sign_in(client, admin)
    page = await client.get("/municipalities/new", params={"place": "census:1761015"})
    assert 0 < len(hidden(page.text, "outline")) < MAX_FORM_BYTES
    created = await confirm(client, page)
    assert len(created.request.content) > MAX_FORM_BYTES
    assert created.status_code == 303
    town = await by_subdomain(db_session, "pontiac")
    assert town is not None and town.boundary is not None
    assert len(queued) == 2

    path = map_settings.map_path(town.id)
    editor = await client.get(path)
    match = re.search(r'<textarea [^>]*name="tile_areas"[^>]*>(.*?)</textarea>', editor.text, re.S)
    assert match
    areas = unescape(match.group(1)).strip()
    assert json.loads(areas)["coordinates"] == [[ring]]
    saved = await client.post(
        path,
        data={
            "csrf_token": csrf_token(editor.text),
            "map_revision": hidden(editor.text, "map_revision"),
            "tile_areas": areas,
            "latitude": "40.88",
            "longitude": "-88.63",
            "zoom": "13",
        },
    )
    assert len(saved.request.content) > MAX_FORM_BYTES
    assert saved.status_code == 303
    await db_session.refresh(town)
    assert town.default_zoom == 13
    assert len(queued) == 2


@pytest.mark.parametrize("limit", [50, 250])
async def test_excess_detail_offers_manual_creation_before_submit(
    client: httpx.AsyncClient,
    admin: User,
    queued: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
    limit: int,
) -> None:
    # The square exceeds 50 characters. Only its buffered tile area exceeds 250.
    monkeypatch.setattr(boundary, "MAX_OUTLINE_LENGTH", limit)
    await sign_in(client, admin)
    page = await client.get("/municipalities/new", params={"place": "census:2665440"})
    assert "too detailed to use" in page.text
    assert "draw its tile area by hand" in page.text
    assert hidden(page.text, "outline") == ""
    assert (await confirm(client, page)).status_code == 303
    assert queued == []


async def test_a_failed_lookup_leads_to_drawing_by_hand(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    admin: User,
    services: Services,
    queued: list[tuple[Any, ...]],
) -> None:
    await sign_in(client, admin)
    services.down = True
    page = await client.get("/municipalities/new", params={"place": "census:2665440"})
    assert page.status_code == 200
    assert "The outline could not be fetched" in page.text
    assert "draw its tile area by hand" in page.text
    assert "data-outline=" not in page.text
    assert hidden(page.text, "outline") == ""
    # TIGERweb, then Nominatim's search.
    assert [r.url.path.split("/")[-1] for r in services.requests] == ["query", "search"]

    response = await confirm(client, page)
    assert response.status_code == 303
    pontiac = await by_subdomain(db_session, "pontiac")
    assert pontiac is not None
    assert (pontiac.boundary, pontiac.tile_areas, pontiac.default_zoom) == (None, None, None)
    assert (pontiac.census_geoid, pontiac.tiles_status) == ("2665440", None)
    assert queued == []


async def test_a_place_without_an_outline_says_so(
    client: httpx.AsyncClient, admin: User, services: Services
) -> None:
    await sign_in(client, admin)
    page = await client.get("/municipalities/new", params={"place": "census:1761015"})
    assert "No official outline was found for Pontiac, Illinois (city)" in page.text
    # TIGERweb's places and CDPs, then Nominatim, by name only.
    assert services.requests[-1].url.params["q"] == "Pontiac, Illinois"


async def test_an_outline_too_large_to_be_a_town_is_not_used(
    client: httpx.AsyncClient, admin: User, services: Services, settings: Settings
) -> None:
    settings.outline_max_km2 = 50
    await sign_in(client, admin)
    page = await client.get("/municipalities/new", params={"place": "census:2665440"})
    assert "larger than 50 km²" in page.text
    assert hidden(page.text, "outline") == ""


@pytest.mark.parametrize(("buffer_metres", "tile_limit"), [(200, 10_000), (0, 9000)])
async def test_initial_tile_area_must_fit_the_map_limit(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    admin: User,
    services: Services,
    settings: Settings,
    queued: list[tuple[Any, ...]],
    buffer_metres: int,
    tile_limit: int,
) -> None:
    # B044: 9,974 km² before buffering, 10,054 km² with the default 200 m margin.
    ring = [[-89.20, 40.40], [-88.09, 40.40], [-88.09, 41.36], [-89.20, 41.36], [-89.20, 40.40]]
    outline = {"type": "Polygon", "coordinates": [ring]}
    services.tigerweb["1761015"] = outline
    settings.outline_buffer_metres = buffer_metres
    settings.tile_areas_max_km2 = tile_limit
    await sign_in(client, admin)
    page = await client.get("/municipalities/new", params={"place": "census:1761015"})
    assert f"tile area limit of {tile_limit:,} km²" in page.text
    assert "draw its tile area by hand" in page.text
    assert hidden(page.text, "outline") == ""

    # Posting the oversized outline directly cannot bypass the preview.
    rejected = await confirm(client, page, outline=json.dumps(outline), outline_source="tigerweb")
    assert rejected.status_code == 400
    assert f"tile area limit of {tile_limit:,} km²" in rejected.text
    assert hidden(rejected.text, "outline") == ""
    assert await by_subdomain(db_session, "pontiac") is None

    assert (await confirm(client, page)).status_code == 303
    town = await by_subdomain(db_session, "pontiac")
    assert town is not None and town.tile_areas is None and town.tiles_status is None
    assert queued == []


async def test_a_tampered_outline_is_refused(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    admin: User,
    queued: list[tuple[Any, ...]],
) -> None:
    await sign_in(client, admin)
    page = await client.get("/municipalities/new", params={"place": "census:2665440"})
    for outline, source in [("{not json", "tigerweb"), (hidden(page.text, "outline"), "google")]:
        response = await confirm(client, page, outline=outline, outline_source=source)
        assert response.status_code == 400
        assert "The outline could not be used" in response.text
    assert await by_subdomain(db_session, "pontiac") is None
    assert queued == []


async def test_unknown_places_go_back_to_the_search(client: httpx.AsyncClient, admin: User) -> None:
    await sign_in(client, admin)
    for place in ("census:1234567", "census:26'--", "osm:X1", "elsewhere"):
        page = await client.get("/municipalities/new", params={"place": place})
        assert page.status_code == 404, place
        assert 'data-place-search="/places/search"' in page.text


async def test_creating_outside_the_us_with_openstreetmap(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    admin: User,
    services: Services,
    queued: list[tuple[Any, ...]],
) -> None:
    await sign_in(client, admin)
    results = await client.get("/municipalities/new", params={"q": "Annecy", "country": "FR"})
    search = services.requests[-1].url.params
    assert (search["q"], search["countrycodes"]) == ("Annecy", "fr")
    link = "/municipalities/new?place=osm:R6791758"
    assert f'<a href="{link}">Annecy, Haute-Savoie, Auvergne-Rhône-Alpes, France (city)</a>' in (
        results.text
    )

    page = await client.get(link)
    assert services.requests[-1].url.params["osm_ids"] == "R6791758"
    assert hidden(page.text, "outline_source") == "nominatim"
    response = await confirm(client, page, country="FR", subdomain="annecy")
    assert response.status_code == 303, response.text
    annecy = await by_subdomain(db_session, "annecy")
    assert annecy is not None
    assert (annecy.country, annecy.state_or_region) == ("FR", "Auvergne-Rhône-Alpes")
    assert (annecy.boundary_source, annecy.census_geoid) == (BoundarySource.NOMINATIM, None)
    assert annecy.tile_areas is not None and len(queued) == 2


async def test_malformed_openstreetmap_lookup_returns_to_search(
    client: httpx.AsyncClient, admin: User, services: Services
) -> None:
    await sign_in(client, admin)
    services.lookup_properties = "invalid"
    page = await client.get("/municipalities/new", params={"place": "osm:R6791758"})
    assert page.status_code == 502
    assert "OpenStreetMap did not answer. Try again in a minute." in page.text
    assert 'data-place-search="/places/search"' in page.text


async def test_openstreetmap_being_down_is_explained(
    client: httpx.AsyncClient, admin: User, services: Services
) -> None:
    await sign_in(client, admin)
    services.down = True
    page = await client.get("/municipalities/new", params={"q": "Annecy", "country": "FR"})
    assert page.status_code == 502
    assert "OpenStreetMap's search did not answer" in unescape(page.text)
