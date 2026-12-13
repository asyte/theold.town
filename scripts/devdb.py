"""Create and reset the development databases. Used by `dev-db-setup.py` and `dev-db-reset.py`.

The role, password, host, port and database name come from `DATABASE_URL` in `.env`.
Two databases are made: that name (for example `theoldtown`) and the same name with
`_test` added, which the tests use. Both are owned by the app's role and have the
`postgis` and `pg_trgm` extensions, which only a superuser can enable.

The scripts connect as a PostgreSQL superuser (`postgres` by default). Its password is
read from `PGPASSWORD`, then from the pgpass file, and is otherwise asked for.
These scripts are for a development machine only: they refuse a database that is not
on this computer.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import asyncpg

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
EXTENSIONS = ("postgis", "pg_trgm")
TEST_SUFFIX = "_test"


class DevDbError(Exception):
    """A problem the developer can fix; the message says how."""


@dataclass(frozen=True)
class DbTarget:
    """Where the app's database lives and the role it signs in as."""

    host: str
    port: int
    user: str
    password: str
    database: str

    @property
    def databases(self) -> tuple[str, str]:
        """The development database and the test database."""
        return (self.database, self.database + TEST_SUFFIX)


def parse_database_url(url: str) -> DbTarget:
    """Read a `postgresql[+driver]://user:password@host:port/name` URL."""
    parts = urlsplit(url)
    if parts.scheme.split("+")[0] not in ("postgresql", "postgres"):
        raise DevDbError(f"DATABASE_URL must start with postgresql://, not {parts.scheme}://")
    if not parts.username or not parts.password:
        raise DevDbError("DATABASE_URL must include the app's user name and password")
    database = parts.path.lstrip("/")
    if not database or "/" in database:
        raise DevDbError("DATABASE_URL must end with the database name, e.g. /theoldtown")
    host = parts.hostname or "localhost"
    if host not in LOCAL_HOSTS:
        raise DevDbError(
            f"DATABASE_URL points at {host}; these scripts only work on a local database"
        )
    return DbTarget(
        host=host,
        port=parts.port or 5432,
        user=unquote(parts.username),
        password=unquote(parts.password),
        database=unquote(database),
    )


def quote_ident(name: str) -> str:
    """Quote an SQL identifier (role or database name)."""
    return '"' + name.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    """Quote an SQL string literal (standard_conforming_strings is on by default)."""
    return "'" + value.replace("'", "''") + "'"


Connect = Callable[[str], Awaitable[asyncpg.Connection]]
"""Opens a superuser connection to the named database."""


def admin_connector(target: DbTarget, admin_user: str, password: str | None) -> Connect:
    """Return a function that opens superuser connections, asking once for a password if needed."""
    state = {"password": password}

    async def connect(database: str) -> asyncpg.Connection:
        try:
            return await _connect(target, admin_user, state["password"], database)
        except asyncpg.InvalidPasswordError:
            if state["password"] is not None or not sys.stdin.isatty():
                raise DevDbError(
                    f"PostgreSQL refused the password for {admin_user}. "
                    "Set PGPASSWORD or run the script in a terminal to be asked."
                ) from None
        state["password"] = getpass.getpass(f"Password for PostgreSQL user {admin_user}: ")
        try:
            return await _connect(target, admin_user, state["password"], database)
        except asyncpg.InvalidPasswordError:
            raise DevDbError(f"PostgreSQL refused the password for {admin_user}.") from None

    return connect


async def _connect(
    target: DbTarget, user: str, password: str | None, database: str
) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(
            host=target.host, port=target.port, user=user, password=password, database=database
        )
    except (TimeoutError, OSError) as exc:
        raise DevDbError(
            f"Cannot reach PostgreSQL at {target.host}:{target.port} ({exc}). "
            "Is the PostgreSQL service running? See docs/dev-setup.md."
        ) from None


async def setup(target: DbTarget, connect: Connect, log: Callable[[str], None] = print) -> None:
    """Create the role and both databases and enable the extensions. Safe to run again."""
    conn = await connect("postgres")
    try:
        await _ensure_role(conn, target, log)
        for name in target.databases:
            await _ensure_database(conn, name, target.user, log)
    finally:
        await conn.close()

    for name in target.databases:
        conn = await connect(name)
        try:
            await _ensure_extensions(conn, name, log)
        finally:
            await conn.close()


async def drop(target: DbTarget, connect: Connect, log: Callable[[str], None] = print) -> None:
    """Drop both databases, disconnecting anyone still using them. The role is kept."""
    conn = await connect("postgres")
    try:
        for name in target.databases:
            await conn.execute(f"DROP DATABASE IF EXISTS {quote_ident(name)} WITH (FORCE)")
            log(f"Dropped database {name}")
    finally:
        await conn.close()


async def _ensure_role(
    conn: asyncpg.Connection, target: DbTarget, log: Callable[[str], None]
) -> None:
    exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", target.user)
    verb = "ALTER" if exists else "CREATE"
    # The password comes from .env and may have changed, so it is set on every run.
    await conn.execute(
        f"{verb} ROLE {quote_ident(target.user)} "
        f"WITH LOGIN PASSWORD {quote_literal(target.password)}"
    )
    log(f"Role {target.user}: {'password updated' if exists else 'created'}")


async def _ensure_database(
    conn: asyncpg.Connection, name: str, owner: str, log: Callable[[str], None]
) -> None:
    exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name)
    if exists:
        await conn.execute(f"ALTER DATABASE {quote_ident(name)} OWNER TO {quote_ident(owner)}")
        log(f"Database {name}: already there")
    else:
        await conn.execute(
            f"CREATE DATABASE {quote_ident(name)} OWNER {quote_ident(owner)} "
            "ENCODING 'UTF8' TEMPLATE template0"
        )
        log(f"Database {name}: created")


async def _ensure_extensions(
    conn: asyncpg.Connection, database: str, log: Callable[[str], None]
) -> None:
    available = {
        row["name"]
        for row in await conn.fetch(
            "SELECT name FROM pg_available_extensions WHERE name = ANY($1::text[])",
            list(EXTENSIONS),
        )
    }
    missing = [name for name in EXTENSIONS if name not in available]
    if missing:
        raise DevDbError(
            f"PostgreSQL does not have {', '.join(missing)} installed. Install PostGIS "
            "for your PostgreSQL version with Stack Builder (see docs/dev-setup.md)."
        )
    for name in EXTENSIONS:
        await conn.execute(f"CREATE EXTENSION IF NOT EXISTS {quote_ident(name)}")
    log(f"Database {database}: extensions {', '.join(EXTENSIONS)} enabled")


def load_target(env_file: Path = REPO_ROOT / ".env") -> DbTarget:
    """Read DATABASE_URL the same way the app does."""
    from app.config import ConfigError, load_settings

    try:
        settings = load_settings(env_file)
    except ConfigError as exc:
        raise DevDbError(str(exc)) from None
    return parse_database_url(settings.database_url)


def argument_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--admin-user",
        default=os.environ.get("PGUSER", "postgres"),
        help="PostgreSQL superuser to connect as (default: PGUSER or postgres)",
    )
    return parser


def run(main: Callable[[], Coroutine[Any, Any, None]]) -> int:
    """Run an async script body, turning expected problems into a short message."""
    try:
        asyncio.run(main())
    except DevDbError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
