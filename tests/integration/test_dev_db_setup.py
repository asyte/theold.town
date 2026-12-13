"""`scripts/dev-db-setup.py` against the local PostgreSQL, on throwaway names.

Needs a PostgreSQL superuser: set PGPASSWORD (and PGUSER if it is not `postgres`),
or keep the password in your pgpass file. Skipped when no superuser connection can be
made.
"""

import os
import secrets
from collections.abc import AsyncIterator

import asyncpg
import pytest
import pytest_asyncio

from devdb import DbTarget, DevDbError, admin_connector, drop, quote_ident, setup

ADMIN_USER = os.environ.get("PGUSER", "postgres")


@pytest_asyncio.fixture
async def target() -> AsyncIterator[DbTarget]:
    name = "theoldtown_setupcheck"
    target = DbTarget(
        host=os.environ.get("PGHOST", "localhost"),
        port=int(os.environ.get("PGPORT", "5432")),
        user=name,
        password=secrets.token_urlsafe(16) + "'quote",
        database=name,
    )
    connect = admin_connector(target, ADMIN_USER, None)
    try:
        conn = await connect("postgres")
    except DevDbError as exc:
        pytest.skip(f"no PostgreSQL superuser connection: {exc}")
    await conn.close()
    yield target
    await drop(target, connect, log=lambda _: None)
    conn = await connect("postgres")
    try:
        await conn.execute(f"DROP ROLE IF EXISTS {quote_ident(target.user)}")
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_setup_is_idempotent(target: DbTarget) -> None:
    connect = admin_connector(target, ADMIN_USER, None)
    messages: list[str] = []
    await setup(target, connect, log=messages.append)
    await setup(target, connect, log=messages.append)

    assert f"Role {target.user}: created" in messages
    assert f"Role {target.user}: password updated" in messages
    assert f"Database {target.database}_test: already there" in messages

    for database in target.databases:
        conn = await asyncpg.connect(
            host=target.host,
            port=target.port,
            user=target.user,
            password=target.password,
            database=database,
        )
        try:
            owner = await conn.fetchval(
                "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1", database
            )
            extensions = {
                r["extname"] for r in await conn.fetch("SELECT extname FROM pg_extension")
            }
            point = await conn.fetchval("SELECT ST_AsText(ST_MakePoint(-83.29, 42.64))")
        finally:
            await conn.close()
        assert owner == target.user
        assert {"postgis", "pg_trgm"} <= extensions
        assert point == "POINT(-83.29 42.64)"
