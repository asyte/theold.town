"""A municipality's map settings against PostgreSQL (M1.026,
app/admin/map_settings.py): saving the default view and the tile areas, repairing
and refusing areas, the view's check, the activity log, and the tile job queued
once per change."""

import json
import uuid
from collections.abc import AsyncIterator
from html import unescape
from typing import Any

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_municipalities import (
    ADMIN_ORIGIN,
    add_user,
    admin,
    csrf_token,
    entries,
    field_errors,
    settings,
    sign_in,
)

from app.admin import map_settings
from app.config import Settings
from app.db import get_session
from app.main import create_app
from app.models.activity import ActivityAction
from app.models.municipality import Municipality, TilesStatus
from app.models.user import User, UserRole
from app.tiles.jobs import generate_municipality_tiles

pytestmark = pytest.mark.asyncio

__all__ = ["admin", "settings"]  # fixtures used by name

# Downtown Pontiac, Illinois: about 1.7 by 1.7 km.
DOWNTOWN = {
    "type": "Polygon",
    "coordinates": [
        [[-88.64, 40.87], [-88.62, 40.87], [-88.62, 40.886], [-88.64, 40.886], [-88.64, 40.87]]
    ],
}
# Rooks Creek, an outlying village to the north-east.
VILLAGE = {
    "type": "Polygon",
    "coordinates": [
        [[-88.55, 40.92], [-88.54, 40.92], [-88.54, 40.93], [-88.55, 40.93], [-88.55, 40.92]]
    ],
}
# A bow tie: one ring that crosses itself in the middle.
BOW_TIE = {
    "type": "Polygon",
    "coordinates": [
        [[-88.64, 40.87], [-88.62, 40.886], [-88.62, 40.87], [-88.64, 40.886], [-88.64, 40.87]]
    ],
}
VIEW = {"latitude": "40.878", "longitude": "-88.63", "zoom": "14"}


@pytest_asyncio.fixture
async def client(db_session: AsyncSession, settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings)
    app.dependency_overrides[get_session] = lambda: db_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url=ADMIN_ORIGIN) as found:
        yield found


@pytest_asyncio.fixture
async def pontiac(db_session: AsyncSession) -> Municipality:
    found = await add_municipality(db_session, "pontiac")
    await db_session.commit()
    return found


@pytest_asyncio.fixture
async def signed_in(client: AsyncClient, admin: User) -> AsyncClient:
    await sign_in(client, admin)
    return client


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """The jobs the page queues, instead of sending them to Redis."""
    found: list[tuple[Any, ...]] = []

    def record(task: Any, *args: Any, **kwargs: Any) -> None:
        found.append((task, args, kwargs.get("dedupe_key")))

    monkeypatch.setattr(map_settings, "enqueue", record)
    return found


def page_of(municipality: Municipality) -> str:
    return f"/municipalities/{municipality.id}/map"


async def save(
    client: AsyncClient, municipality: Municipality, areas: Any, **view: str
) -> Response:
    """Post the map settings form: `areas` as GeoJSON (a dict, or text as is)."""
    page = page_of(municipality)
    token = csrf_token((await client.get(page)).text)
    tile_areas = areas if isinstance(areas, str) else json.dumps(areas)
    form = {"csrf_token": token, **VIEW, **view, "tile_areas": tile_areas}
    return await client.post(page, data=form)


async def geometry(db: AsyncSession, municipality_id: uuid.UUID) -> dict[str, Any]:
    row = (
        await db.execute(
            text(
                "SELECT ST_AsText(default_center) AS center, default_zoom AS zoom,"
                " ST_GeometryType(tile_areas) AS kind, ST_NumGeometries(tile_areas) AS parts,"
                " ST_Area(tile_areas::geography) AS area, tiles_status"
                " FROM municipality WHERE id = :id"
            ),
            {"id": municipality_id},
        )
    ).one()
    return dict(row._mapping)


async def same_shape(db: AsyncSession, municipality_id: uuid.UUID, shape: dict[str, Any]) -> bool:
    return bool(
        await db.scalar(
            text(
                "SELECT ST_Equals(tile_areas, ST_SetSRID(ST_GeomFromGeoJSON(:shape), 4326))"
                " FROM municipality WHERE id = :id"
            ),
            {"id": municipality_id, "shape": json.dumps(shape)},
        )
    )


def multi(*polygons: dict[str, Any]) -> dict[str, Any]:
    return {"type": "MultiPolygon", "coordinates": [p["coordinates"] for p in polygons]}


# The page


async def test_the_edit_page_links_to_the_map_settings(
    signed_in: AsyncClient, pontiac: Municipality
) -> None:
    edit_page = await signed_in.get(f"/municipalities/{pontiac.id}")
    assert f'href="{page_of(pontiac)}"' in edit_page.text
    page = await signed_in.get(page_of(pontiac))
    assert page.status_code == 200
    assert "Map settings of Pontiac" in page.text
    assert "Draw a tile area to see how large its map tiles will be." in page.text


async def test_only_the_admin_opens_the_map_settings(
    client: AsyncClient, db_session: AsyncSession, pontiac: Municipality
) -> None:
    here = await add_user(db_session, "here", UserRole.REPRESENTATIVE, pontiac.id)
    await sign_in(client, here)
    assert (await client.get(page_of(pontiac))).status_code == 404
    assert (await client.get(f"/municipalities/{uuid.uuid4()}/map")).status_code == 404


# Saving


async def test_the_view_and_the_areas_are_saved_and_tiles_queued(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[tuple[Any, ...]],
) -> None:
    response = await save(signed_in, pontiac, multi(DOWNTOWN, VILLAGE))
    assert response.status_code == 303
    assert response.headers["location"] == page_of(pontiac)

    found = await geometry(db_session, pontiac.id)
    assert found["center"] == "POINT(-88.63 40.878)"
    assert found["zoom"] == 14
    assert (found["kind"], found["parts"]) == ("ST_MultiPolygon", 2)
    assert 3.0e6 < found["area"] < 4.5e6
    assert found["tiles_status"] == TilesStatus.PENDING.value
    assert await same_shape(db_session, pontiac.id, multi(DOWNTOWN, VILLAGE))
    assert queued == [(generate_municipality_tiles, (str(pontiac.id),), str(pontiac.id))]

    entry = (await entries(db_session, pontiac.id))[-1]
    assert entry.action is ActivityAction.UPDATED
    assert entry.after is not None
    assert {"default_center", "default_zoom", "tile_areas", "tiles_status"} <= entry.after.keys()

    page = await signed_in.get(page_of(pontiac))
    assert "The map settings of Pontiac are saved. Its map tiles are made again." in page.text
    assert "About 0.5 MB of map tiles, up to zoom 15." in page.text  # 51 tiles


async def test_one_polygon_is_saved_as_a_multipolygon(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    found = await geometry(db_session, pontiac.id)
    assert (found["kind"], found["parts"]) == ("ST_MultiPolygon", 1)


async def test_an_area_that_crosses_itself_is_split_where_it_crosses(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    assert (await save(signed_in, pontiac, BOW_TIE)).status_code == 303
    found = await geometry(db_session, pontiac.id)
    assert (found["kind"], found["parts"]) == ("ST_MultiPolygon", 2)
    page = await signed_in.get(page_of(pontiac))
    assert "A tile area crossed itself, so it was split where it crossed." in page.text


async def test_unchanged_areas_are_kept_as_they_are_and_queue_nothing(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[tuple[Any, ...]],
) -> None:
    # Saved at full precision, as the outline lookup does; the page shows 6 decimals.
    await db_session.execute(
        text(
            "UPDATE municipality SET tile_areas = ST_Multi(ST_Buffer("
            "ST_SetSRID(ST_GeomFromGeoJSON(:shape), 4326)::geography, 123.456789)::geometry)"
            " WHERE id = :id"
        ),
        {"id": pontiac.id, "shape": json.dumps(DOWNTOWN)},
    )
    await db_session.commit()
    before = await db_session.scalar(
        text("SELECT ST_AsEWKB(tile_areas) FROM municipality WHERE id = :id"), {"id": pontiac.id}
    )
    page = await signed_in.get(page_of(pontiac))
    shown = unescape(page.text.split('name="tile_areas"', 1)[1].split(">", 1)[1].split("<")[0])
    assert shown.startswith('{"type":"MultiPolygon"')

    assert (await save(signed_in, pontiac, shown)).status_code == 303
    after = await db_session.scalar(
        text("SELECT ST_AsEWKB(tile_areas) FROM municipality WHERE id = :id"), {"id": pontiac.id}
    )
    assert after == before
    assert queued == []
    entry = (await entries(db_session, pontiac.id))[-1]
    assert entry.after is not None and "tile_areas" not in entry.after

    # The same view again changes nothing at all.
    assert (await save(signed_in, pontiac, shown)).status_code == 303
    page = await signed_in.get(page_of(pontiac))
    assert "Nothing was changed." in page.text


async def test_changing_the_areas_twice_queues_one_job(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    redis_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real `enqueue` and Redis: the second change finds the first job still
    waiting (its dedupe key), so queues nothing more."""
    sent: list[Any] = []
    monkeypatch.setattr(
        generate_municipality_tiles, "apply_async", lambda args, **options: sent.append(args)
    )
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    assert (await save(signed_in, pontiac, multi(DOWNTOWN, VILLAGE))).status_code == 303
    assert sent == [(str(pontiac.id),)]
    assert await same_shape(db_session, pontiac.id, multi(DOWNTOWN, VILLAGE))


# Refusals


@pytest.mark.parametrize(
    ("areas", "message"),
    [
        ("", "Draw at least one tile area on the map."),
        ("not GeoJSON", "The tile areas could not be read. Draw them again."),
        ({"type": "Point", "coordinates": [-88.63, 40.88]}, "are not shapes that can be used"),
        (
            {
                "type": "Polygon",
                "coordinates": [[[-88.64, 40.87], [-88.62, 40.87], [-88.64, 40.87]]],
            },
            "are not shapes that can be used",
        ),
        (  # all on one line: no surface
            {
                "type": "Polygon",
                "coordinates": [
                    [[-88.64, 40.87], [-88.63, 40.87], [-88.62, 40.87], [-88.64, 40.87]]
                ],
            },
            "are not shapes that can be used",
        ),
        (
            {"type": "Polygon", "coordinates": [[[200, 40], [201, 40], [201, 41], [200, 40]]]},
            "are not shapes that can be used",
        ),
    ],
)
async def test_unusable_areas_are_refused(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[Any],
    areas: Any,
    message: str,
) -> None:
    response = await save(signed_in, pontiac, areas)
    assert response.status_code == 400
    assert any(message in error for error in field_errors(response.text, "tile-areas"))
    found = await geometry(db_session, pontiac.id)
    assert (found["kind"], found["center"]) == (None, None)
    assert queued == []


async def test_areas_larger_than_allowed_are_refused(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    settings: Settings,
    queued: list[Any],
) -> None:
    settings.tile_areas_max_km2 = 2
    response = await save(signed_in, pontiac, multi(DOWNTOWN, VILLAGE))
    assert response.status_code == 400
    assert field_errors(response.text, "tile-areas") == [
        "The tile areas cover 3.9 km², more than the 2 km² allowed. Draw smaller areas."
    ]
    # The drawing comes back, to be trimmed.
    assert "-88.55" in response.text
    assert (await geometry(db_session, pontiac.id))["kind"] is None


async def test_the_view_must_show_a_tile_area(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    # Chicago, 130 km away, at a town's zoom.
    response = await save(signed_in, pontiac, DOWNTOWN, latitude="41.88", longitude="-87.63")
    assert response.status_code == 400
    assert "The default view shows none of the tile areas." in response.text
    # Zoomed out far enough, the same centre shows it.
    response = await save(
        signed_in, pontiac, DOWNTOWN, latitude="41.88", longitude="-87.63", zoom="7"
    )
    assert response.status_code == 303


@pytest.mark.parametrize(
    ("view", "field", "message"),
    [
        ({"latitude": "91"}, "latitude", "Enter a latitude from -85 to 85"),
        ({"latitude": ""}, "latitude", "Enter a latitude from -85 to 85"),
        ({"longitude": "west"}, "longitude", "Enter a longitude from -180 to 180"),
        ({"longitude": "nan"}, "longitude", "Enter a longitude from -180 to 180"),
        ({"zoom": "14.5"}, "zoom", "Enter a whole number from 0 to 15."),
        ({"zoom": "16"}, "zoom", "Enter a whole number from 0 to 15."),
    ],
)
async def test_a_bad_view_is_refused(
    signed_in: AsyncClient,
    pontiac: Municipality,
    queued: list[Any],
    view: dict[str, str],
    field: str,
    message: str,
) -> None:
    response = await save(signed_in, pontiac, DOWNTOWN, **view)
    assert response.status_code == 400
    assert any(message in error for error in field_errors(response.text, field))
