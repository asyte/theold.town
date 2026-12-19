"""The record of jobs that failed for good, kept in PostgreSQL for the dashboard."""

from datetime import timedelta
from typing import Any

from sqlalchemy import delete

from app.config import get_settings
from app.db import get_sessionmaker, utc_now
from app.logs import database_error_summary
from app.models.job import FailedJob

FAILED_JOB_RETENTION_DAYS = 90
"""Failure records are kept as long as the logs (docs/privacy-engineering.md)."""

MAX_MESSAGE_LENGTH = 2000
MAX_TRACEBACK_LENGTH = 20000


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def record_failure(
    *,
    task_name: str,
    task_id: str,
    args: list[Any] | None,
    kwargs: dict[str, Any] | None,
    attempts: int,
    exc: BaseException,
    traceback: str,
) -> None:
    # Celery's preformatted traceback can repeat the driver's private details.
    summary = database_error_summary(exc)
    async with get_sessionmaker(get_settings())() as session:
        session.add(
            FailedJob(
                task_name=task_name,
                task_id=task_id,
                args=args,
                kwargs=kwargs,
                attempts=attempts,
                error_type=_truncate(type(exc).__qualname__, 200),
                error_message=_truncate(summary or str(exc), MAX_MESSAGE_LENGTH),
                traceback="" if summary else _truncate(traceback, MAX_TRACEBACK_LENGTH),
            )
        )
        await session.commit()


async def purge_failures(older_than_days: int = FAILED_JOB_RETENTION_DAYS) -> int:
    """Delete failure records older than `older_than_days`; how many were deleted."""
    cutoff = utc_now() - timedelta(days=older_than_days)
    async with get_sessionmaker(get_settings())() as session:
        result = await session.execute(delete(FailedJob).where(FailedJob.failed_at < cutoff))
        await session.commit()
    return int(result.rowcount)  # type: ignore[attr-defined]
