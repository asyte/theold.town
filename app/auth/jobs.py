"""Background jobs for sign-in: removing sessions that have ended."""

import logging

from app.auth.sessions import purge_expired
from app.config import get_settings
from app.jobs import job, job_session

logger = logging.getLogger("app.auth")


@job(name="app.auth.purge_expired_sessions")
async def purge_expired_sessions() -> int:
    """Daily (celeryconfig.beat_schedule): delete expired and idle sessions, which
    would otherwise stay until their user next visited."""
    async with job_session() as session:
        count = await purge_expired(session, get_settings())
    logger.info("Deleted %d ended session(s)", count)
    return count
