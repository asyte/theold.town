"""Map tile jobs."""

import uuid

from sqlalchemy import select

from app.config import get_settings
from app.db import utc_now
from app.jobs import enqueue, job, job_session
from app.models.municipality import Municipality
from app.storage import get_storage
from app.tiles.basemap import refresh_overview
from app.tiles.municipality import (
    GENERATION_TIME_LIMIT,
    generate_tiles,
    generation_due,
    purge_inactive_tiles,
)


@job(name="app.tiles.refresh_overview_map", max_retries=2, time_limit=60 * 60)
async def refresh_overview_map() -> str:
    """Quarterly (celeryconfig.beat_schedule): cut a new overview map from the configured
    basemap build. Returns the new file's path in the site's namespace."""
    settings = get_settings()
    overview = await refresh_overview(get_storage(settings), settings)
    return overview.path


@job(name="app.tiles.generate_municipality_tiles", max_retries=2, time_limit=GENERATION_TIME_LIMIT)
async def generate_municipality_tiles(municipality_id: str) -> None:
    """Generate or refresh a single municipality's map."""
    await generate_tiles(uuid.UUID(municipality_id), get_settings())


@job(name="app.tiles.maintain_municipality_tiles")
async def maintain_municipality_tiles() -> None:
    """Recover unfinished jobs, queue due refreshes and remove expired files."""
    settings = get_settings()
    now = utc_now()
    async with job_session() as db:
        ids = (
            await db.scalars(
                select(Municipality.id).where(generation_due(now, settings.tiles_refresh_days))
            )
        ).all()
    for municipality_id in ids:
        key = str(municipality_id)
        enqueue(generate_municipality_tiles, key, dedupe_key=key)
    await purge_inactive_tiles(get_storage(settings), now)
