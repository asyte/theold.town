"""Map tile jobs."""

from app.config import get_settings
from app.jobs import job
from app.storage import get_storage
from app.tiles.basemap import refresh_overview


@job(name="app.tiles.refresh_overview_map", max_retries=2, time_limit=60 * 60)
async def refresh_overview_map() -> str:
    """Quarterly (celeryconfig.beat_schedule): cut a new overview map from the newest
    basemap build. Returns the new file's path in the site's namespace."""
    settings = get_settings()
    overview = await refresh_overview(get_storage(settings), settings)
    return overview.path
