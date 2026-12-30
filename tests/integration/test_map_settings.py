"""A municipality's map settings against PostgreSQL (M1.026,
app/admin/map_settings.py): saving the default view and the tile areas, repairing
and refusing areas, the view's check, the activity log, and both jobs queued
once per change."""

import json
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from html import unescape
from inspect import unwrap
from pathlib import Path
from typing import Any

import dbsupport
import pytest
import pytest_asyncio
from dbsupport import add_municipality
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select, text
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
from app.db import get_session, utc_now
from app.geocoding.jobs import refresh_municipality_addresses
from app.main import create_app
from app.models.activity import ActivityAction
from app.models.municipality import Municipality, MunicipalityTileFile, TilesStatus
from app.models.user import User, UserRole
from app.storage import IMMUTABLE, get_storage
from app.tiles import basemap, jobs
from app.tiles import municipality as tile_generation
from app.tiles.basemap import PMTILES_TYPE, BasemapError, Build, verify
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
BASEMAP = Path(__file__).resolve().parent.parent / "data" / "basemap-pontiac.pmtiles"
BUILD = Build(date(2026, 12, 15), str(BASEMAP))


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


def shown_areas(page: Response) -> str:
    return unescape(page.text.split('name="tile_areas"', 1)[1].split(">", 1)[1].split("<")[0])


def map_fields(page: Response) -> dict[str, str]:
    revision = re.search(r'name="map_revision" value="([^"]+)"', page.text)
    assert revision
    return {"csrf_token": csrf_token(page.text), "map_revision": revision.group(1)}


async def save(
    client: AsyncClient, municipality: Municipality, areas: Any, **view: str
) -> Response:
    """Post the map settings form: `areas` as GeoJSON (a dict, or text as is)."""
    page = page_of(municipality)
    hidden = map_fields(await client.get(page))
    tile_areas = areas if isinstance(areas, str) else json.dumps(areas)
    form = {**hidden, **VIEW, **view, "tile_areas": tile_areas}
    return await client.post(page, data=form)


async def geometry(db: AsyncSession, municipality_id: uuid.UUID) -> dict[str, Any]:
    row = (
        await db.execute(
            text(
                "SELECT ST_AsText(default_center) AS center, default_zoom AS zoom,"
                " ST_GeometryType(tile_areas) AS kind, ST_NumGeometries(tile_areas) AS parts,"
                " ST_NDims(tile_areas) AS dimensions, ST_Area(tile_areas::geography) AS area,"
                " tiles_status"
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


@pytest.fixture
def tile_worker(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def latest(*args: Any) -> Build:
        return BUILD

    monkeypatch.setattr(tile_generation, "job_session", session)
    monkeypatch.setattr(jobs, "job_session", session)
    monkeypatch.setattr(basemap, "latest_build", latest)


async def test_generation_activates_only_uploaded_tiles_and_reuses_the_archive(
    signed_in: AsyncClient,
    pontiac: Municipality,
    db_session: AsyncSession,
    queued: list[Any],
    tile_worker: None,
    settings: Settings,
    pmtiles: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    pontiac.subdomain = "renamed-pontiac"
    await db_session.commit()
    upload_archive = tile_generation.upload_archive
    uploads = []

    async def upload(namespace: Any, path: str, file: Path) -> None:
        assert pontiac.tiles_status == TilesStatus.RUNNING
        assert pontiac.tiles_path is None
        assert namespace.name == "pontiac"
        uploads.append(path)
        await upload_archive(namespace, path, file)

    monkeypatch.setattr(tile_generation, "upload_archive", upload)
    generate = tile_generation.generate_tiles
    await generate(pontiac.id, settings)
    assert pontiac.tiles_status == TilesStatus.READY
    assert pontiac.tiles_build_day == BUILD.day
    assert pontiac.tiles_generated_at is not None
    path = pontiac.tiles_path
    assert path is not None and path.startswith("tiles/basemap-")
    namespace = get_storage(settings).namespace("pontiac")
    info = await namespace.head(path)
    assert (info.cache_control, info.content_type) == (IMMUTABLE, PMTILES_TYPE)
    archive = tmp_path / "generated.pmtiles"
    archive.write_bytes(await namespace.get(path))
    verify(archive, settings)
    page = await signed_in.get(page_of(pontiac))
    assert 'data-tiles-status="ready"' in page.text
    assert f'data-tiles="/media/pontiac/{path}"' in page.text

    generated_at = pontiac.tiles_generated_at
    await generate(pontiac.id, settings)
    assert pontiac.tiles_generated_at == generated_at
    pontiac.tiles_status = TilesStatus.PENDING
    await db_session.commit()
    await generate(pontiac.id, settings)
    assert pontiac.tiles_path == path
    assert uploads == [path]


async def test_worker_retries_a_failed_job_from_a_dated_local_build(
    signed_in: AsyncClient,
    pontiac: Municipality,
    queued: list[Any],
    tile_worker: None,
    settings: Settings,
    pmtiles: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    source = tmp_path / "20240229.pmtiles"
    settings.basemap_local_file = source

    async def offline(*args: Any) -> Build:
        pytest.fail("Local generation must skip online discovery")

    monkeypatch.setattr(basemap, "latest_build", offline)
    generate = unwrap(generate_municipality_tiles.run)
    with pytest.raises(BasemapError, match="BASEMAP_LOCAL_FILE"):
        await generate(str(pontiac.id))
    assert pontiac.tiles_status == TilesStatus.FAILED

    source.write_bytes(BASEMAP.read_bytes())
    await generate(str(pontiac.id))
    assert pontiac.tiles_status == TilesStatus.READY
    assert pontiac.tiles_build_day == date(2024, 2, 29)
    assert pontiac.tiles_path is not None
    assert await get_storage(settings).namespace(pontiac.storage_key).exists(pontiac.tiles_path)


async def test_failed_extraction_keeps_active_tiles(
    signed_in: AsyncClient,
    pontiac: Municipality,
    db_session: AsyncSession,
    queued: list[Any],
    tile_worker: None,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    previous = "tiles/basemap-previous.pmtiles"
    generated_at = utc_now()
    pontiac.tiles_path = previous
    pontiac.tiles_generated_at = generated_at
    await db_session.commit()

    def fail(*args: Any) -> None:
        raise BasemapError("failed extraction")

    monkeypatch.setattr(tile_generation, "cut_tiles", fail)
    with pytest.raises(BasemapError, match="failed extraction"):
        await tile_generation.generate_tiles(pontiac.id, settings)
    assert pontiac.tiles_status == TilesStatus.FAILED
    assert (pontiac.tiles_path, pontiac.tiles_generated_at) == (previous, generated_at)
    page = await signed_in.get(page_of(pontiac))
    assert 'data-tiles-status="failed"' in page.text
    assert f'data-tiles="/media/pontiac/{previous}"' in page.text


async def test_region_edit_during_extraction_supersedes_the_running_job(
    signed_in: AsyncClient,
    pontiac: Municipality,
    queued: list[Any],
    tile_worker: None,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303

    async def edit_during_generation(*args: Any) -> Build:
        assert pontiac.tiles_status == TilesStatus.RUNNING
        assert (await save(signed_in, pontiac, BOW_TIE)).status_code == 303
        return BUILD

    def copy_fixture(source: str, output: Path, *_args: Any) -> None:
        output.write_bytes(Path(source).read_bytes())

    monkeypatch.setattr(basemap, "latest_build", edit_during_generation)
    monkeypatch.setattr(tile_generation, "cut_tiles", copy_fixture)
    await tile_generation.generate_tiles(pontiac.id, settings)
    assert pontiac.tiles_status == TilesStatus.PENDING
    assert pontiac.tiles_path is None
    assert len(queued) == 4


@pytest.mark.parametrize("interrupted", [False, True], ids=["failed", "interrupted"])
@pytest.mark.parametrize("days", [-1, 0, 1], ids=["older", "same", "newer"])
async def test_refresh_retry_requires_a_newer_build(
    signed_in: AsyncClient,
    pontiac: Municipality,
    db_session: AsyncSession,
    queued: list[Any],
    tile_worker: None,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupted: bool,
    days: int,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    old = "tiles/basemap-old.pmtiles"
    generated = utc_now() - timedelta(days=settings.tiles_refresh_days)
    pontiac.tiles_status = TilesStatus.READY
    pontiac.tiles_path = old
    pontiac.tiles_build_day = BUILD.day
    pontiac.tiles_generated_at = pontiac.tiles_started_at = generated
    await db_session.commit()

    day = BUILD.day + timedelta(days=days)
    source = tmp_path / f"{day:%Y%m%d}.pmtiles"
    settings.basemap_local_file = source
    generate = tile_generation.generate_tiles
    if interrupted:
        assert await tile_generation._begin(pontiac.id, settings) is not None
        pontiac.tiles_started_at = utc_now() - tile_generation.STALE_AFTER
        await db_session.commit()
    else:
        with pytest.raises(BasemapError, match="BASEMAP_LOCAL_FILE"):
            await generate(pontiac.id, settings)
        assert pontiac.tiles_status == TilesStatus.FAILED

    def copy_fixture(source: str, output: Path, *_args: Any) -> None:
        assert days > 0, "An unchanged map needs a newer source before extraction"
        output.write_bytes(Path(source).read_bytes())

    monkeypatch.setattr(tile_generation, "cut_tiles", copy_fixture)
    source.write_bytes(BASEMAP.read_bytes())
    await generate(pontiac.id, settings)
    assert pontiac.tiles_status == TilesStatus.READY
    retired = await db_session.get(MunicipalityTileFile, (pontiac.id, old))
    if days > 0:
        assert pontiac.tiles_build_day == day
        assert pontiac.tiles_path != old and retired is not None
    else:
        assert (pontiac.tiles_build_day, pontiac.tiles_path) == (BUILD.day, old)
        assert pontiac.tiles_generated_at == generated
        assert retired is None


async def test_area_edit_retry_rebuilds_from_the_same_build(
    signed_in: AsyncClient,
    pontiac: Municipality,
    queued: list[Any],
    tile_worker: None,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def cut(source: str, output: Path, settings: Settings, areas: dict[str, Any]) -> None:
        output.write_text(json.dumps(areas), encoding="utf-8")

    monkeypatch.setattr(tile_generation, "cut_tiles", cut)
    generate = tile_generation.generate_tiles
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    await generate(pontiac.id, settings)
    previous = pontiac.tiles_path
    assert previous is not None

    assert (await save(signed_in, pontiac, multi(DOWNTOWN, VILLAGE))).status_code == 303
    settings.basemap_local_file = tmp_path / "20261215.pmtiles"
    with pytest.raises(BasemapError, match="BASEMAP_LOCAL_FILE"):
        await generate(pontiac.id, settings)
    assert pontiac.tiles_status == TilesStatus.FAILED and pontiac.tiles_path == previous
    settings.basemap_local_file = None
    await generate(pontiac.id, settings)
    assert pontiac.tiles_status == TilesStatus.READY
    assert pontiac.tiles_build_day == BUILD.day
    assert pontiac.tiles_path is not None and pontiac.tiles_path != previous
    assert not pontiac.tiles_rebuilding


@pytest.mark.parametrize("status", [TilesStatus.RUNNING, TilesStatus.FAILED])
async def test_migration_recognizes_area_edits_since_generation(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[Any],
    status: TilesStatus,
) -> None:
    other = await add_municipality(db_session, "dwight")
    for town in (pontiac, other):
        assert (await save(signed_in, town, DOWNTOWN)).status_code == 303
        town.tiles_build_day = BUILD.day
        town.tiles_generated_at = utc_now()
        town.tiles_status = TilesStatus.READY
        await db_session.commit()
    assert (await save(signed_in, pontiac, multi(DOWNTOWN, VILLAGE))).status_code == 303
    assert (await save(signed_in, other, DOWNTOWN, zoom="13")).status_code == 303
    pontiac.tiles_status = other.tiles_status = status
    await db_session.flush()

    conn = await db_session.connection()
    await conn.run_sync(dbsupport.downgrade, "0ef27ba2718f")
    await conn.run_sync(dbsupport.upgrade, "efca060c1543")
    await db_session.refresh(pontiac)
    await db_session.refresh(other)
    assert pontiac.tiles_rebuilding
    assert not other.tiles_rebuilding


async def test_refresh_preserves_an_old_archive_for_the_grace_period(
    signed_in: AsyncClient,
    pontiac: Municipality,
    db_session: AsyncSession,
    queued: list[Any],
    tile_worker: None,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    now = utc_now()
    old = "tiles/basemap-old.pmtiles"
    namespace = get_storage(settings).namespace(pontiac.storage_key)
    await namespace.put(old, b"old", content_type=PMTILES_TYPE)
    pontiac.tiles_path = old
    pontiac.tiles_status = TilesStatus.READY
    pontiac.tiles_started_at = now - timedelta(days=settings.tiles_refresh_days)
    pontiac.tiles_generated_at = pontiac.tiles_started_at
    pontiac.tiles_build_day = BUILD.day
    await db_session.commit()

    def copy_fixture(source: str, output: Path, *_args: Any) -> None:
        output.write_bytes(Path(source).read_bytes())

    def record(task: Any, key: str, *, dedupe_key: str) -> None:
        queued.append((task, (key,), dedupe_key))

    monkeypatch.setattr(jobs, "enqueue", record)
    monkeypatch.setattr(tile_generation, "cut_tiles", copy_fixture)
    await unwrap(jobs.maintain_municipality_tiles.run)()
    assert queued[-1] == (generate_municipality_tiles, (str(pontiac.id),), str(pontiac.id))
    await tile_generation.generate_tiles(pontiac.id, settings)
    assert pontiac.tiles_status == TilesStatus.READY and pontiac.tiles_path == old

    async def latest(*args: Any) -> Build:
        return Build(date(2026, 12, 16), BUILD.source)

    monkeypatch.setattr(basemap, "latest_build", latest)
    pontiac.tiles_started_at = now - timedelta(days=settings.tiles_refresh_days)
    await db_session.commit()
    await tile_generation.generate_tiles(pontiac.id, settings)
    assert (pontiac.tiles_status, pontiac.tiles_build_day) == (
        TilesStatus.READY,
        date(2026, 12, 16),
    )
    active = pontiac.tiles_path
    assert active is not None and active != old
    retired = await db_session.scalar(select(MunicipalityTileFile))
    assert retired is not None and retired.path == old
    await tile_generation.purge_inactive_tiles(get_storage(settings), now)
    assert await namespace.exists(old)
    await tile_generation.purge_inactive_tiles(get_storage(settings), retired.delete_after)
    assert not await namespace.exists(old)
    assert await namespace.exists(active)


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
    key = str(pontiac.id)
    assert queued == [
        (generate_municipality_tiles, (key,), key),
        (refresh_municipality_addresses, (key,), key),
    ]

    entry = (await entries(db_session, pontiac.id))[-1]
    assert entry.action is ActivityAction.UPDATED
    assert entry.after is not None
    assert {"default_center", "default_zoom", "tile_areas", "tiles_status"} <= entry.after.keys()

    page = await signed_in.get(page_of(pontiac))
    assert "The map settings of Pontiac are saved. Its map tiles are made again." in page.text
    assert "About 1.4 MB of map tiles, up to zoom 15." in page.text


@pytest.mark.parametrize("change", [{"zoom": "13"}, {"latitude": "40.88"}, {"longitude": "-88.62"}])
async def test_an_old_area_edit_cannot_revert_a_new_view(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[Any],
    change: dict[str, str],
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    path = page_of(pontiac)
    older = await signed_in.get(path)
    assert (await save(signed_in, pontiac, shown_areas(older), **change)).status_code == 303
    before = await geometry(db_session, pontiac.id)
    activity = await entries(db_session, pontiac.id)

    areas = json.dumps(multi(DOWNTOWN, VILLAGE))
    form = {**map_fields(older), **VIEW, "tile_areas": areas}
    response = await signed_in.post(path, data=form)
    assert response.status_code == 409
    assert shown_areas(response) == areas
    assert 'name="map_revision"' not in response.text
    assert await geometry(db_session, pontiac.id) == before
    assert await entries(db_session, pontiac.id) == activity
    assert len(queued) == 2


async def test_missing_revision_cannot_save_even_the_first_map(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    path = page_of(pontiac)
    token = csrf_token((await signed_in.get(path)).text)
    form = {"csrf_token": token, **VIEW, "tile_areas": json.dumps(DOWNTOWN)}
    response = await signed_in.post(path, data=form)
    assert response.status_code == 409
    assert 'name="map_revision"' not in response.text
    assert (await geometry(db_session, pontiac.id))["kind"] is None
    assert queued == []


async def test_worker_and_profile_changes_allow_a_corrected_zoom(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    invalid = await save(signed_in, pontiac, DOWNTOWN, zoom="16")
    assert invalid.status_code == 400
    pontiac.tiles_status = TilesStatus.RUNNING
    pontiac.description = "New description"
    await db_session.commit()

    form = {**map_fields(invalid), **VIEW, "zoom": "13", "tile_areas": shown_areas(invalid)}
    response = await signed_in.post(page_of(pontiac), data=form)
    assert response.status_code == 303
    await db_session.refresh(pontiac)
    assert pontiac.default_zoom == 13
    assert pontiac.tiles_status == TilesStatus.RUNNING
    assert pontiac.description == "New description"
    assert len(queued) == 2


async def test_one_polygon_is_saved_as_a_multipolygon(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    found = await geometry(db_session, pontiac.id)
    assert (found["kind"], found["parts"]) == ("ST_MultiPolygon", 1)


@pytest.mark.parametrize("kind", ["Polygon", "MultiPolygon"])
async def test_tile_areas_with_elevation_are_saved_in_two_dimensions(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[Any],
    kind: str,
) -> None:
    ring = [[-88.64, 40.87], [-88.62, 40.87], [-88.62, 40.89], [-88.64, 40.87]]
    elevated = [[x, y, 2] for x, y in ring]
    areas = {"type": kind, "coordinates": [elevated] if kind == "Polygon" else [[elevated]]}

    response = await save(signed_in, pontiac, areas, latitude="40.88", zoom="12")
    assert response.status_code == 303
    assert (await geometry(db_session, pontiac.id))["dimensions"] == 2
    assert await same_shape(db_session, pontiac.id, {"type": "Polygon", "coordinates": [ring]})


async def test_overlapping_areas_are_saved_as_their_union(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    northeast = {
        "type": "Polygon",
        "coordinates": [
            [[-88.63, 40.88], [-88.61, 40.88], [-88.61, 40.90], [-88.63, 40.90], [-88.63, 40.88]]
        ],
    }
    expected = {
        "type": "Polygon",
        "coordinates": [
            [
                [-88.64, 40.87],
                [-88.62, 40.87],
                [-88.62, 40.88],
                [-88.61, 40.88],
                [-88.61, 40.90],
                [-88.63, 40.90],
                [-88.63, 40.886],
                [-88.64, 40.886],
                [-88.64, 40.87],
            ]
        ],
    }
    assert (await save(signed_in, pontiac, multi(DOWNTOWN, northeast))).status_code == 303
    assert await same_shape(db_session, pontiac.id, expected)
    page = await signed_in.get(page_of(pontiac))
    assert "A tile area crossed itself" not in page.text


async def test_only_an_explicit_interior_ring_leaves_a_hole(
    signed_in: AsyncClient, db_session: AsyncSession, pontiac: Municipality, queued: list[Any]
) -> None:
    inner = [
        [-88.635, 40.875],
        [-88.635, 40.88],
        [-88.625, 40.88],
        [-88.625, 40.875],
        [-88.635, 40.875],
    ]
    nested = multi(DOWNTOWN, {"type": "Polygon", "coordinates": [inner]})
    assert (await save(signed_in, pontiac, nested)).status_code == 303
    assert await same_shape(db_session, pontiac.id, DOWNTOWN)

    with_hole = {"type": "Polygon", "coordinates": [*DOWNTOWN["coordinates"], inner]}
    assert (await save(signed_in, pontiac, with_hole)).status_code == 303
    assert await same_shape(db_session, pontiac.id, with_hole)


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
    shown = shown_areas(page)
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


async def test_changing_the_areas_twice_queues_one_job_of_each_kind(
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
    imports: list[Any] = []
    monkeypatch.setattr(
        refresh_municipality_addresses, "apply_async", lambda args, **options: imports.append(args)
    )
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    assert (await save(signed_in, pontiac, multi(DOWNTOWN, VILLAGE))).status_code == 303
    assert sent == [(str(pontiac.id),)]
    assert imports == [(str(pontiac.id),)]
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


@pytest.mark.parametrize(
    "longitude", ["1e309", "9" * 320, "181"], ids=["infinity", "large-integer", "out-of-range"]
)
async def test_invalid_longitude_keeps_the_text_without_estimating_tiles(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[Any],
    longitude: str,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    before = await geometry(db_session, pontiac.id)
    activity = await entries(db_session, pontiac.id)
    queued.clear()

    # Paste the number literally so 1e309 reaches the form as valid JSON.
    areas = json.dumps(DOWNTOWN).replace("-88.62", longitude)
    response = await save(signed_in, pontiac, areas, zoom="12")
    assert response.status_code == 400
    assert field_errors(response.text, "tile-areas")
    assert shown_areas(response) == areas
    assert ">About " not in response.text
    assert await geometry(db_session, pontiac.id) == before
    assert await entries(db_session, pontiac.id) == activity
    assert queued == []


@pytest.mark.parametrize("kind", [[], {}])
async def test_invalid_geojson_type_redisplays_the_saved_map(
    signed_in: AsyncClient,
    db_session: AsyncSession,
    pontiac: Municipality,
    queued: list[Any],
    kind: Any,
) -> None:
    assert (await save(signed_in, pontiac, DOWNTOWN)).status_code == 303
    pontiac.tiles_path = "tiles/basemap-previous.pmtiles"
    await db_session.commit()
    queued.clear()

    response = await save(signed_in, pontiac, {"type": kind, "coordinates": []})
    assert response.status_code == 400
    assert field_errors(response.text, "tile-areas")
    assert 'data-tiles="/media/pontiac/tiles/basemap-previous.pmtiles"' in response.text
    assert json.loads(shown_areas(response)) == multi(DOWNTOWN)
    assert await same_shape(db_session, pontiac.id, DOWNTOWN)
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
