"""Cut, activate and retire municipality basemaps."""

import asyncio
import json
import tempfile
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import utc_now
from app.jobs import job_session
from app.models.municipality import Municipality, MunicipalityTileFile, TilesStatus
from app.storage import Storage, get_storage
from app.tiles.basemap import BBox, archive_path, configured_build, extract, merge, upload_archive
from app.tiles.estimate import CONTEXT_MAX_ZOOM, context_bounds, polygon_boxes

GENERATION_TIME_LIMIT = 2 * 60 * 60 + 30 * 60
STALE_AFTER = timedelta(hours=3)
FILE_GRACE = timedelta(days=1)


def municipality_tiles_url(storage: Storage, municipality: Municipality) -> str | None:
    if municipality.tiles_path is None:
        return None
    return storage.namespace(municipality.storage_key).public_url(municipality.tiles_path)


def cut_tiles(source: str, output: Path, settings: Settings, areas: dict[str, Any]) -> None:
    """Give the surrounding region low zooms and the drawn polygons detailed zooms."""
    region = BBox(*context_bounds(polygon_boxes(areas)))
    if settings.tiles_max_zoom <= CONTEXT_MAX_ZOOM:
        extract(source, output, settings, bbox=region, max_zoom=settings.tiles_max_zoom)
        return

    context = output.with_name("context.pmtiles")
    detail = output.with_name("detail.pmtiles")
    extract(source, context, settings, bbox=region, max_zoom=CONTEXT_MAX_ZOOM)
    extract(
        source,
        detail,
        settings,
        region=areas,
        min_zoom=CONTEXT_MAX_ZOOM + 1,
        max_zoom=settings.tiles_max_zoom,
    )
    merge((context, detail), output, settings)


def generation_due(now: datetime, refresh_days: int) -> ColumnElement[bool]:
    status = Municipality.tiles_status
    started = Municipality.tiles_started_at
    due = or_(
        status == TilesStatus.PENDING,
        and_(status == TilesStatus.RUNNING, or_(started.is_(None), started < now - STALE_AFTER)),
    )
    if refresh_days:
        due = or_(
            due,
            and_(
                status.in_([TilesStatus.READY, TilesStatus.FAILED]),
                or_(started.is_(None), started <= now - timedelta(days=refresh_days)),
            ),
        )
    return and_(Municipality.tile_areas.is_not(None), due)


@dataclass(frozen=True)
class Generation:
    municipality_id: uuid.UUID
    started_at: datetime
    areas: dict[str, Any]
    previous_build: date | None

    async def current(self, db: AsyncSession) -> Municipality | None:
        """Lock the row if this attempt still owns it after any edits or retries."""
        municipality = await db.get(
            Municipality, self.municipality_id, with_for_update=True, populate_existing=True
        )
        if (
            municipality is not None
            and municipality.tiles_status == TilesStatus.RUNNING
            and municipality.tiles_started_at == self.started_at
        ):
            return municipality
        return None


async def _begin(municipality_id: uuid.UUID, settings: Settings) -> Generation | None:
    now = utc_now()
    async with job_session() as db:
        row = (
            await db.execute(
                select(Municipality, func.ST_AsGeoJSON(Municipality.tile_areas, 15))
                .where(
                    Municipality.id == municipality_id,
                    Municipality.tile_areas.is_not(None),
                    or_(
                        generation_due(now, settings.tiles_refresh_days),
                        Municipality.tiles_status == TilesStatus.FAILED,
                    ),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            return None
        municipality, geojson = row
        # Only a pending area build may reuse the same source. Failed and stale
        # attempts inherit the decision made before the status became running.
        if municipality.tiles_status in (TilesStatus.PENDING, TilesStatus.READY):
            municipality.tiles_rebuilding = municipality.tiles_status == TilesStatus.PENDING
        previous_build = None if municipality.tiles_rebuilding else municipality.tiles_build_day
        generation = Generation(municipality_id, utc_now(), json.loads(geojson), previous_build)
        municipality.tiles_started_at = generation.started_at
        municipality.tiles_status = TilesStatus.RUNNING
        await db.commit()
        return generation


async def _set_status(generation: Generation, status: TilesStatus) -> None:
    async with job_session() as db:
        if municipality := await generation.current(db):
            municipality.tiles_status = status
            await db.commit()


async def _keep_for_grace(db: AsyncSession, municipality_id: uuid.UUID, path: str) -> None:
    expiry = utc_now() + FILE_GRACE
    await db.execute(
        insert(MunicipalityTileFile)
        .values(municipality_id=municipality_id, path=path, delete_after=expiry)
        .on_conflict_do_update(
            index_elements=[MunicipalityTileFile.municipality_id, MunicipalityTileFile.path],
            set_={"delete_after": expiry},
        )
    )


async def _activate(generation: Generation, storage: Storage, file: Path, build_day: date) -> None:
    path = await archive_path(file, "tiles/basemap-")

    # Register the candidate first so a crash after upload leaves it collectible.
    # Cleanup and activation both lock the municipality before touching a file.
    async with job_session() as db:
        municipality = await generation.current(db)
        if municipality is None:
            return
        if path != municipality.tiles_path:
            await _keep_for_grace(db, generation.municipality_id, path)
        await db.commit()

    async with job_session() as db:
        municipality = await generation.current(db)
        if municipality is None:
            return
        namespace = storage.namespace(municipality.storage_key)
        if not await namespace.exists(path):
            await upload_archive(namespace, path, file)

        previous = municipality.tiles_path
        if previous is not None and previous != path:
            await _keep_for_grace(db, generation.municipality_id, previous)
        if candidate := await db.get(MunicipalityTileFile, (generation.municipality_id, path)):
            await db.delete(candidate)
        municipality.tiles_path = path
        municipality.tiles_build_day = build_day
        municipality.tiles_generated_at = utc_now()
        municipality.tiles_rebuilding = False
        municipality.tiles_status = TilesStatus.READY
        await db.commit()


async def generate_tiles(municipality_id: uuid.UUID, settings: Settings) -> None:
    generation = await _begin(municipality_id, settings)
    if generation is None:
        return
    try:
        build = await configured_build(settings)
        if generation.previous_build is not None and build.day <= generation.previous_build:
            await _set_status(generation, TilesStatus.READY)
            return

        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "basemap.pmtiles"
            await asyncio.to_thread(cut_tiles, build.source, file, settings, generation.areas)
            await _activate(generation, get_storage(settings), file, build.day)
    except Exception:
        await _set_status(generation, TilesStatus.FAILED)
        raise


async def purge_inactive_tiles(storage: Storage, now: datetime) -> None:
    async with job_session() as db:
        candidates = (
            await db.execute(
                select(MunicipalityTileFile.municipality_id, MunicipalityTileFile.path).where(
                    MunicipalityTileFile.delete_after <= now
                )
            )
        ).all()

    for municipality_id, path in candidates:
        async with job_session() as db:
            municipality = await db.get(Municipality, municipality_id, with_for_update=True)
            record = await db.get(MunicipalityTileFile, (municipality_id, path))
            if record is None or record.delete_after > now:
                continue
            if municipality is not None and municipality.tiles_path != path:
                await storage.namespace(municipality.storage_key).delete(path)
            await db.delete(record)
            await db.commit()
