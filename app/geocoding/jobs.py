"""Background jobs for local address search."""

import uuid

from app.config import get_settings
from app.geocoding import osm
from app.geocoding.addresses import refresh_addresses
from app.jobs import job


@job(name="app.geocoding.refresh_osm_extract", max_retries=2, time_limit=60 * 60)
async def refresh_osm_extract() -> str:
    """Download and verify the regional OpenStreetMap extract each month."""
    return str(await osm.refresh_extract(get_settings()))


@job(name="app.geocoding.refresh_municipality_addresses", max_retries=2, time_limit=60 * 60)
async def refresh_municipality_addresses(municipality_id: str) -> None:
    """Rebuild the municipality's address points and streets from the local extract."""
    await refresh_addresses(uuid.UUID(municipality_id), get_settings().osm_extract_file)
