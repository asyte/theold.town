"""`/healthz`: is the app up, and can it reach its database? Answers on every host."""

import asyncio
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.auth.public import PUBLIC
from app.config import Settings, get_settings
from app.db import get_sessionmaker

DATABASE_TIMEOUT = 3.0
"""Seconds to wait for the database before calling it down."""

router = APIRouter(dependencies=[PUBLIC])  # a monitor does not sign in


def app_version() -> str:
    try:
        return version("theold-town")
    except PackageNotFoundError:
        return "unknown"


async def database_ok(settings: Settings) -> bool:
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT), get_sessionmaker(settings)() as session:
            await session.execute(text("SELECT 1"))
    except (OSError, SQLAlchemyError, TimeoutError):
        return False
    return True


@router.get("/healthz", include_in_schema=False)
async def healthz(settings: Annotated[Settings, Depends(get_settings)]) -> JSONResponse:
    """200 when the database answers, otherwise 503. Never cached."""
    ok = await database_ok(settings)
    return JSONResponse(
        {"status": "ok" if ok else "unavailable", "version": app_version(), "database": ok},
        status_code=200 if ok else 503,
        headers={"Cache-Control": "no-store"},
    )
