"""Jobs that belong to the job runner itself."""

import logging

from app.jobs.failures import purge_failures
from app.jobs.runner import job

logger = logging.getLogger("app.jobs")


@job(name="app.jobs.ping")
async def ping(message: str = "pong") -> str:
    """Log `message`: shows that the worker runs jobs (`python -m app.jobs ping`)."""
    logger.info("ping: %s", message)
    return message


@job(name="app.jobs.purge_old_failed_jobs")
async def purge_old_failed_jobs() -> int:
    """Daily (celeryconfig.beat_schedule): drop old failed-job records."""
    count = await purge_failures()
    logger.info("Deleted %d old failed-job record(s)", count)
    return count
