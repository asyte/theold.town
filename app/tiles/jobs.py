"""Map tile jobs."""

import logging

from app.config import get_settings
from app.jobs import job
from app.storage import get_storage
from app.tiles.basemap import refresh_overview

logger = logging.getLogger(__name__)


@job(name="app.tiles.refresh_overview_map", max_retries=2, time_limit=60 * 60)
async def refresh_overview_map() -> str:
    """Quarterly (celeryconfig.beat_schedule): cut a new overview map from the newest
    basemap build. Returns the new file's path in the site's namespace."""
    settings = get_settings()
    overview = await refresh_overview(get_storage(settings), settings)
    return overview.path


@job(name="app.tiles.generate_municipality_tiles", max_retries=2, time_limit=60 * 60)
async def generate_municipality_tiles(municipality_id: str) -> None:
    """Make a municipality's map tiles for its tile areas. Queued when the areas are
    set or change, with the municipality's ID as the dedupe key, so several changes
    in a row make one run.

    A placeholder until M1.027 writes it: it only logs, and the municipality's
    `tiles_status` stays `pending`.
    """
    logger.info("Tile generation is not built yet (M1.027): %s left pending", municipality_id)
