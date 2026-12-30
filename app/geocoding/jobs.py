"""Background jobs for local address search."""

from app.config import get_settings
from app.geocoding import osm
from app.jobs import job


@job(name="app.geocoding.refresh_osm_extract", max_retries=2, time_limit=60 * 60)
async def refresh_osm_extract() -> str:
    """Download and verify the regional OpenStreetMap extract each month."""
    return str(await osm.refresh_extract(get_settings()))
