"""app/db.py without a database: naming conventions, mixins and engine caching."""

from datetime import UTC

import pytest
from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import get_settings
from app.db import (
    NAMING_CONVENTION,
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    dispose_engines,
    get_engine,
    get_sessionmaker,
    utc_now,
)


class _Base(DeclarativeBase):
    metadata = Base.metadata.__class__(naming_convention=NAMING_CONVENTION)


class _Town(UUIDPrimaryKeyMixin, TimestampMixin, _Base):
    __tablename__ = "town"
    __table_args__ = (CheckConstraint("length(name) > 0", name="name_not_empty"),)

    name: Mapped[str] = mapped_column(String(100), unique=True)
    county: Mapped[str] = mapped_column(String(100), index=True)


class _Street(UUIDPrimaryKeyMixin, _Base):
    __tablename__ = "street"
    __table_args__ = (UniqueConstraint("town_id", "name"),)

    town_id: Mapped[object] = mapped_column(ForeignKey("town.id"))
    name: Mapped[str] = mapped_column(String(100))


def _constraint_names(table_name: str) -> set[str]:
    table = _Base.metadata.tables[table_name]
    names = {str(c.name) for c in table.constraints}
    names |= {str(i.name) for i in table.indexes}
    return names


def test_naming_convention() -> None:
    assert _constraint_names("town") == {
        "pk_town",
        "ck_town_name_not_empty",
        "uq_town_name",
        "ix_town_county",
    }
    assert _constraint_names("street") == {
        "pk_street",
        "uq_street_town_id_name",
        "fk_street_town_id_town",
    }


def test_base_uses_naming_convention() -> None:
    assert Base.metadata.naming_convention == NAMING_CONVENTION


def test_mixin_columns() -> None:
    columns = _Base.metadata.tables["town"].columns
    assert columns["id"].primary_key
    assert columns["id"].server_default is not None
    for name in ("created_at", "updated_at"):
        assert columns[name].type.timezone  # type: ignore[attr-defined]
        assert columns[name].server_default is not None
    assert columns["updated_at"].onupdate is not None


def test_utc_now_is_aware_utc() -> None:
    assert utc_now().tzinfo is UTC


@pytest.mark.asyncio
async def test_engine_and_sessionmaker_are_made_once_per_url_until_disposed() -> None:
    settings = get_settings()
    try:
        engine = get_engine(settings)
        factory = get_sessionmaker(settings)
        assert isinstance(engine, AsyncEngine)
        assert get_engine(settings) is engine
        assert get_sessionmaker(settings) is factory
        assert factory.kw["bind"] is engine
        assert factory.kw["expire_on_commit"] is False

        await dispose_engines()
        assert get_engine(settings) is not engine
        assert get_sessionmaker(settings) is not factory
    finally:
        await dispose_engines()


@pytest.mark.asyncio
async def test_database_errors_do_not_show_parameter_values() -> None:
    # Values can be personal data; tracebacks with them would reach the error log.
    try:
        assert get_engine(get_settings()).sync_engine.hide_parameters is True
    finally:
        await dispose_engines()
