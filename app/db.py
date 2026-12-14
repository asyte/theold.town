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

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated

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


# One engine per database URL, made on first use, so importing this module or
# building the app never connects. Tests and scripts that pass other settings get
# their own engine.
_engines: dict[str, AsyncEngine] = {}
_sessionmakers: dict[str, async_sessionmaker[AsyncSession]] = {}


def get_engine(settings: Settings) -> AsyncEngine:
    """The engine for `settings.database_url`, created the first time it is asked for."""
    url = settings.database_url
    engine = _engines.get(url)
    if engine is None:
        # hide_parameters: database errors name the statement but not its values,
        # which can be personal data and would reach the error log in tracebacks.
        engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
        _engines[url] = engine
    return engine


def get_sessionmaker(settings: Settings) -> async_sessionmaker[AsyncSession]:
    """The session factory for `settings.database_url`.

    Objects keep their loaded values after a commit (`expire_on_commit=False`), since
    async code cannot load them again lazily.
    """
    url = settings.database_url
    factory = _sessionmakers.get(url)
    if factory is None:
        factory = async_sessionmaker(get_engine(settings), expire_on_commit=False)
        _sessionmakers[url] = factory
    return factory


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
    """Close every pooled connection. Called when the app shuts down."""
    engines = list(_engines.values())
    _engines.clear()
    _sessionmakers.clear()
    for engine in engines:
        await engine.dispose()
