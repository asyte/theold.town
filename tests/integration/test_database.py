"""The database layer against PostgreSQL with PostGIS: migrations, geometry, isolation."""

import asyncio
from datetime import UTC
from typing import Annotated

import dbsupport
import pytest
from alembic.runtime.migration import MigrationContext
from dbsupport import Landmark
from fastapi import Depends
from fastapi.testclient import TestClient
from geoalchemy2 import Geography, WKTElement
from httpx import ASGITransport, AsyncClient
from sqlalchemy import NullPool, cast, func, inspect, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.config import get_settings
from app.db import SRID, dispose_engines, get_session, get_sessionmaker
from app.main import create_app

# Two points in Pontiac, Michigan, about 1.1 km apart.
CITY_HALL = "POINT(-83.291 42.6389)"
TRAIN_STATION = "POINT(-83.2815 42.6326)"
EXTENSION_TABLES = {"spatial_ref_sys"}


def _current_revision(connection: Connection) -> str | None:
    return MigrationContext.configure(connection).get_current_revision()


def _app_tables(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names()) - EXTENSION_TABLES - {"alembic_version"}


def test_pooled_connections_stay_on_their_event_loop(database_url: str) -> None:
    """B001: a second server can start before the first has disposed its pool."""
    settings = get_settings()

    async def backend_pid() -> int:
        async with get_sessionmaker(settings)() as session:
            return await session.scalar(select(func.pg_backend_pid()))

    with asyncio.Runner() as first, asyncio.Runner() as second:
        try:
            pid = first.run(backend_pid())
            try:
                assert second.run(backend_pid()) != pid
            finally:
                second.run(dispose_engines())
            # Shutting down the second server leaves the first connection usable.
            assert first.run(backend_pid()) == pid
        finally:
            first.run(dispose_engines())


@pytest.mark.asyncio
async def test_migrations_downgrade_to_base_and_upgrade_to_head(database_url: str) -> None:
    head = dbsupport.head_revision()
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            # One transaction, rolled back at the end: the test database stays migrated.
            await conn.begin()
            await conn.run_sync(dbsupport.drop_support_tables)
            assert await conn.run_sync(_current_revision) == head

            await conn.run_sync(dbsupport.downgrade, "base")
            assert await conn.run_sync(_current_revision) is None
            assert await conn.run_sync(_app_tables) == set()

            await conn.run_sync(dbsupport.upgrade, "head")
            assert await conn.run_sync(_current_revision) == head
            extensions = await conn.scalars(text("SELECT extname FROM pg_extension"))
            assert {"postgis", "pg_trgm"} <= set(extensions)
            # The models and the migrations describe the same schema.
            await conn.run_sync(dbsupport.check)
            await conn.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_migration_repairs_only_missing_activity_snapshots(db_session: AsyncSession) -> None:
    conn = await db_session.connection()
    await conn.run_sync(dbsupport.downgrade, "81e2a2efcf13")
    await conn.execute(
        text("""
            INSERT INTO activity_entry (created_at, action, entity_type, entity_id, before, after)
            VALUES
                (now(), 'uploaded', 'photo', gen_random_uuid(), 'null', '{"note": null}'),
                (now(), 'deleted', 'photo', gen_random_uuid(), '{"note": null}', 'null')
        """)
    )

    await conn.run_sync(dbsupport.upgrade, "0ef27ba2718f")
    rows = await conn.execute(
        text("""
            SELECT action, before IS NULL, after IS NULL, before, after
            FROM activity_entry ORDER BY action
        """)
    )
    assert rows.all() == [
        ("deleted", False, True, {"note": None}, None),
        ("uploaded", True, False, None, {"note": None}),
    ]


@pytest.mark.asyncio
async def test_point_is_stored_and_read_back(db_session: AsyncSession) -> None:
    db_session.add(Landmark(name="City Hall", location=WKTElement(CITY_HALL, srid=SRID)))
    await db_session.flush()
    db_session.expunge_all()

    landmark = (await db_session.scalars(select(Landmark))).one()
    wkt, srid = (
        await db_session.execute(
            select(func.ST_AsText(Landmark.location), func.ST_SRID(Landmark.location))
        )
    ).one()
    assert landmark.name == "City Hall"
    assert (wkt, srid) == (CITY_HALL, SRID)
    assert landmark.id is not None
    assert landmark.created_at.tzinfo is not None
    assert landmark.created_at.utcoffset() == UTC.utcoffset(None)


@pytest.mark.asyncio
async def test_distance_cast_to_geography_is_in_metres(db_session: AsyncSession) -> None:
    city_hall = WKTElement(CITY_HALL, srid=SRID)
    station = WKTElement(TRAIN_STATION, srid=SRID)
    metres = await db_session.scalar(
        select(func.ST_Distance(cast(city_hall, Geography), cast(station, Geography)))
    )
    assert metres is not None
    assert 1000 < metres < 1200


@pytest.mark.asyncio
async def test_updated_at_changes_on_update(db_session: AsyncSession) -> None:
    landmark = Landmark(name="Depot", location=WKTElement(TRAIN_STATION, srid=SRID))
    db_session.add(landmark)
    await db_session.flush()
    created = landmark.created_at
    assert landmark.updated_at == created  # one time for both on a new row

    landmark.name = "Grand Trunk Depot"
    await db_session.flush()
    assert landmark.updated_at > created
    assert landmark.created_at == created


# The next two tests run in this order: the first writes and commits, the second
# must not see it.
ISOLATION_NAME = "written by an earlier test"


@pytest.mark.asyncio
async def test_isolation_write(db_session: AsyncSession) -> None:
    db_session.add(Landmark(name=ISOLATION_NAME, location=WKTElement(CITY_HALL, srid=SRID)))
    await db_session.commit()
    count = await db_session.scalar(select(func.count()).select_from(Landmark))
    assert count == 1


@pytest.mark.asyncio
async def test_isolation_earlier_writes_are_gone(db_session: AsyncSession) -> None:
    count = await db_session.scalar(select(func.count()).select_from(Landmark))
    assert count == 0


@pytest.mark.asyncio
async def test_get_session_dependency(database_url: str) -> None:
    app = create_app()

    @app.get("/db-check")
    async def db_check(session: Annotated[AsyncSession, Depends(get_session)]) -> dict[str, str]:
        version = await session.scalar(text("SELECT postgis_lib_version()"))
        return {"postgis": str(version)}

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/db-check")
    finally:
        await dispose_engines()
    assert response.status_code == 200
    assert response.json()["postgis"].startswith("3.")


@pytest.mark.parametrize("log_format", ["json", "text"])
def test_database_error_logs_omit_conflicting_value(
    database_url: str, capsys: pytest.CaptureFixture[str], log_format: str
) -> None:
    """B046: PostgreSQL repeats the conflicting value in DETAIL even with hide_parameters."""
    marker = "private-log-probe@example.com"
    app = create_app(get_settings().model_copy(update={"log_format": log_format}))

    @app.get("/db-error")
    async def db_error(session: Annotated[AsyncSession, Depends(get_session)]) -> None:
        # Closing the failed request's session rolls back the temporary table too.
        await session.execute(
            text("CREATE TEMP TABLE log_probe (email text CONSTRAINT uq_log_probe_email UNIQUE)")
        )
        await session.execute(
            text("INSERT INTO log_probe VALUES (:email), (:email)"), {"email": marker}
        )

    with TestClient(app, base_url="http://theold.town") as client:
        response = client.get("/db-error")
    assert response.status_code == 500
    assert marker not in response.text
    err = capsys.readouterr().err
    assert marker not in err
    [error] = [line for line in err.splitlines() if "app.error" in line]
    assert response.headers["x-request-id"] in error
    assert "23505" in err
    assert "uq_log_probe_email" in err
