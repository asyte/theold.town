"""Helpers for tests against the PostgreSQL test database (see `conftest.py`).

`Landmark` is a test-only table in its own `test_support` schema. It is not on
`app.db.Base.metadata`, so Alembic's autogenerate never sees it.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from geoalchemy2 import Geometry, WKBElement
from sqlalchemy import MetaData, String
from sqlalchemy.engine import Connection
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db import NAMING_CONVENTION, SRID, TimestampMixin, UUIDPrimaryKeyMixin

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SUPPORT_SCHEMA = "test_support"


class SupportBase(DeclarativeBase):
    metadata = MetaData(schema=SUPPORT_SCHEMA, naming_convention=NAMING_CONVENTION)


class Landmark(UUIDPrimaryKeyMixin, TimestampMixin, SupportBase):
    __tablename__ = "landmark"

    name: Mapped[str] = mapped_column(String(100))
    location: Mapped[WKBElement] = mapped_column(Geometry("POINT", srid=SRID))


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
