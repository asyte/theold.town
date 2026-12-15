"""Helpers for tests against the PostgreSQL test database (see `conftest.py`). The
browser tests (`tests/e2e/`) use them too.

`Landmark` is a test-only table in its own `test_support` schema. It is not on
`app.db.Base.metadata`, so Alembic's autogenerate never sees it.
"""

import asyncio
import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from geoalchemy2 import Geometry, WKBElement
from sqlalchemy import MetaData, NullPool, String
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db import NAMING_CONVENTION, SRID, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.municipality import Municipality

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SUPPORT_SCHEMA = "test_support"


class SupportBase(DeclarativeBase):
    metadata = MetaData(schema=SUPPORT_SCHEMA, naming_convention=NAMING_CONVENTION)


class Landmark(UUIDPrimaryKeyMixin, TimestampMixin, SupportBase):
    __tablename__ = "landmark"

    name: Mapped[str] = mapped_column(String(100))
    location: Mapped[WKBElement] = mapped_column(Geometry("POINT", srid=SRID))


async def add_municipality(
    db: AsyncSession, subdomain: str, municipality_id: uuid.UUID | None = None
) -> Municipality:
    """A draft municipality named after `subdomain`, flushed, with `municipality_id`
    as its ID if given (tests that keep municipality IDs in constants)."""
    municipality = Municipality(
        name=subdomain.replace("-", " ").title(),
        country="US",
        subdomain=subdomain,
        languages=["en"],
        default_language="en",
    )
    if municipality_id is not None:
        municipality.id = municipality_id
    db.add(municipality)
    await db.flush()
    return municipality


def alembic_config(connection: Connection) -> Config:
    """Alembic settings that run the migrations on `connection`, inside its transaction."""
    config = Config(REPO_ROOT / "alembic.ini")
    config.attributes["connection"] = connection
    return config


def head_revision() -> str | None:
    """The newest migration in `migrations/versions/`."""
    return ScriptDirectory.from_config(Config(REPO_ROOT / "alembic.ini")).get_current_head()


def upgrade(connection: Connection, revision: str = "head") -> None:
    command.upgrade(alembic_config(connection), revision)


def downgrade(connection: Connection, revision: str = "base") -> None:
    command.downgrade(alembic_config(connection), revision)


def check(connection: Connection) -> None:
    """Fail if the models in `app/models/` differ from what the migrations build."""
    command.check(alembic_config(connection))


def create_support_tables(connection: Connection) -> None:
    connection.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {SUPPORT_SCHEMA}")
    SupportBase.metadata.create_all(connection)


def drop_support_tables(connection: Connection) -> None:
    connection.exec_driver_sql(f"DROP SCHEMA IF EXISTS {SUPPORT_SCHEMA} CASCADE")


_prepared: set[str] = set()


async def _prepare(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        try:
            conn = await engine.connect()
        except (OSError, DBAPIError) as exc:
            message = f"no test database at {make_url(url)!r}: {exc}"
            if os.environ.get("CI"):
                pytest.fail(message)
            pytest.skip(f"{message}. Run scripts/dev-db-setup.py (see docs/dev-setup.md).")
        try:
            async with conn.begin():
                # Everything the app's role owns here: tables, types, the test schema
                # and the Alembic version table. Extensions the superuser created stay.
                await conn.exec_driver_sql("DROP OWNED BY CURRENT_USER")
                await conn.run_sync(upgrade)
                await conn.run_sync(create_support_tables)
        finally:
            await conn.close()
    finally:
        await engine.dispose()


def prepare_test_database(url: str, *, again: bool = False) -> None:
    """Empty the test database at `url` and run every migration, once per test run
    (the integration and browser tests share it), or `again` after tests that
    committed for real (the browser tests). Skips the test without the database,
    except in CI (when `CI` is set), where it fails."""
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        pytest.fail(f"refusing to empty {name!r}: the test database's name must end in _test")
    if url in _prepared and not again:
        return
    asyncio.run(_prepare(url))
    _prepared.add(url)
