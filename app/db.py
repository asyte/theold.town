"""Database engine, sessions and the declarative base for every model.

PostgreSQL with PostGIS, reached through SQLAlchemy 2 (async, asyncpg driver).
Geometry columns use GeoAlchemy2 and are stored in SRID 4326 (WGS 84); distance
queries cast to `geography` so they are in metres.

Adding a model needs no change here:

1. Define it in a module under `app/models/`, subclassing `Base` and the mixins it
   needs (usually `UUIDPrimaryKeyMixin` and `TimestampMixin`).
2. Import that module in `app/models/__init__.py`, so Alembic sees it.
3. Run `alembic revision --autogenerate -m "..."`, check the result, then
   `alembic upgrade head`.

Routes get a session with the `get_session` dependency and commit it themselves.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated
from weakref import WeakKeyDictionary

from fastapi import Depends
from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.engine.default import DefaultExecutionContext
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import Settings, get_settings

SRID = 4326
"""WGS 84 longitude and latitude, the SRID of every geometry column."""

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
"""Constraint and index names, so migrations can refer to them by a known name.

A check constraint needs a name of its own: `CheckConstraint(..., name="positive")`
becomes `ck_<table>_positive`.
"""


class Base(DeclarativeBase):
    """The base class of every model. Alembic autogenerates from `Base.metadata`."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utc_now() -> datetime:
    """The current time, timezone-aware, in UTC."""
    return datetime.now(UTC)


def _insert_time(context: DefaultExecutionContext) -> datetime:
    """One time for both timestamps of a new row, so `created_at == updated_at`.

    Calling `utc_now` once per column gives times microseconds apart where the clock
    is that precise (Linux). Whichever column is filled first sets the time; the
    other copies it. A `created_at` given explicitly (an import) is copied as well.
    """
    # SQLAlchemy leaves this method untyped; it returns the row's parameters as a dict.
    params: dict[str, object] = context.get_current_parameters()  # type: ignore[no-untyped-call]
    for key in ("created_at", "updated_at"):
        if isinstance(value := params.get(key), datetime):
            return value
    return utc_now()


class UUIDPrimaryKeyMixin:
    """A random UUID primary key named `id`, set in Python or by the database."""

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
        sort_order=-100,  # first column of the table
    )


class TimestampMixin:
    """`created_at` and `updated_at`, timezone-aware and in UTC.

    Both are set in Python, so they are readable right after a flush, and are equal
    on a new row; the database defaults cover rows written by plain SQL. `updated_at`
    changes on every ORM update.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_insert_time, server_default=func.now(), sort_order=100
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_insert_time,
        onupdate=utc_now,
        server_default=func.now(),
        sort_order=100,  # last columns of the table
    )


class _Database:
    def __init__(self, url: str) -> None:
        # Hide SQLAlchemy's bound parameters. The driver can still repeat values
        # in its own messages, so app.logs handles database exceptions separately.
        self.engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)


# asyncpg connections belong to the loop that opened them. Two live servers can
# use the same URL, but must never check out or dispose each other's connections.
_databases: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, _Database]] = WeakKeyDictionary()


def _database(settings: Settings) -> _Database:
    databases = _databases.setdefault(asyncio.get_running_loop(), {})
    url = settings.database_url
    if url not in databases:
        databases[url] = _Database(url)
    return databases[url]


def get_engine(settings: Settings) -> AsyncEngine:
    """The running loop's engine for `settings.database_url`, created on first use."""
    return _database(settings).engine


def get_sessionmaker(settings: Settings) -> async_sessionmaker[AsyncSession]:
    """The running loop's session factory for `settings.database_url`.

    Objects keep their loaded values after a commit (`expire_on_commit=False`), since
    async code cannot load them again lazily.
    """
    return _database(settings).sessions


async def get_session(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a session for one request, closed afterwards.

    Nothing is committed automatically: call `await session.commit()`. Whatever is
    not committed is rolled back when the session closes.
    """
    async with get_sessionmaker(settings)() as session:
        yield session


async def dispose_engines() -> None:
    """Close the running loop's pools before the loop shuts down."""
    databases = _databases.pop(asyncio.get_running_loop(), {})
    for database in databases.values():
        await database.engine.dispose()
