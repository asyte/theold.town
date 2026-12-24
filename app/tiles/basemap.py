"""The basemap: OpenStreetMap vector tiles cut from the daily Protomaps world build.

Normally no large map files are kept (docs/ops/basemap.md). Protomaps publishes the whole
world, built daily from OpenStreetMap, as one PMTiles file at
`{BASEMAP_BUILDS_URL}/{YYYYMMDD}.pmtiles`. The `pmtiles` program
(`scripts/install-pmtiles.py`, found through `PMTILES_BIN`) cuts an area out of it
by reading only the parts it needs, with HTTP range requests: a town at full detail
is a few MB and takes seconds.

- `latest_build` finds the newest build: today's, or the day before, and so on
  back `BUILD_LOOKBACK_DAYS` (a day's build appears during that day, and old ones
  are taken down after a while, so never pin a date).
- `extract` cuts an area (a bounding box or a GeoJSON polygon) up to a zoom level
  into a local file, and checks the result with `pmtiles verify`.
- The overview map is the whole world up to `OVERVIEW_MAX_ZOOM` (about 45 MB): the
  only map kept before a municipality has its own tiles, for the admin panel and
  the homepage. `refresh_overview` makes a new one and stores it in the site's
  namespace as `_site/tiles/overview-{hash}.pmtiles`, a name that changes with
  the content so it can be cached for good; `_site/tiles/overview.json` says
  which file is current. The file before it is kept until the next refresh, for
  pages still open on it. It runs a few times a year
  (`app.tiles.refresh_overview_map`, scheduled in `app/jobs/celeryconfig.py`), or
  by hand: `theoldtown basemap overview`.

Every map shows "© OpenStreetMap contributors", as the data's license requires
(the style's source attribution, `app/static/map/style.json`).
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import subprocess
import tempfile
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text

from app.config import Settings
from app.db import get_engine
from app.storage import NotFoundError, Storage
from app.storage.base import IMMUTABLE, NamespaceStorage
from app.storage.keys import SITE_NAMESPACE

logger = logging.getLogger("app.tiles")

BUILD_LOOKBACK_DAYS = 10
"""How many days back to look for a build, today included."""
OVERVIEW_MAX_ZOOM = 6
EXTRACT_TIMEOUT = 60 * 60
"""Seconds an extraction may take before it is stopped."""
VERIFY_TIMEOUT = 5 * 60
HEAD_TIMEOUT = 30.0

OVERVIEW_MANIFEST = "tiles/overview.json"
OVERVIEW_PREFIX = "tiles/overview-"
MANIFEST_CACHE = "public, max-age=300"
PMTILES_TYPE = "application/vnd.pmtiles"
PMTILES_MAGIC = b"PMTiles\x03"  # spec version 3
_CHUNK = 1024 * 1024


class BasemapError(Exception):
    """A build could not be found, or an area could not be cut. The message says why."""


@dataclass(frozen=True)
class Build:
    """One daily world build."""

    day: date
    source: str


def build_url(builds_url: str, day: date) -> str:
    return f"{builds_url.rstrip('/')}/{day:%Y%m%d}.pmtiles"


async def latest_build(
    client: httpx.AsyncClient,
    builds_url: str,
    today: date | None = None,
    lookback: int = BUILD_LOOKBACK_DAYS,
) -> Build:
    """The newest build published, asking for today's first, then each day before.
    Raises `BasemapError` if none of the last `lookback` days has one, or the
    server cannot be reached."""
    if today is None:
        today = datetime.now(UTC).date()
    for days_back in range(lookback):
        day = today - timedelta(days=days_back)
        url = build_url(builds_url, day)
        try:
            response = await client.head(url, follow_redirects=True, timeout=HEAD_TIMEOUT)
        except httpx.HTTPError as exc:
            raise BasemapError(f"cannot reach {url}: {exc}") from exc
        if response.status_code == 200:
            return Build(day, url)
        if response.status_code not in (403, 404):
            raise BasemapError(f"{url} answered {response.status_code}")
        logger.info("No basemap build for %s yet (%s)", day, response.status_code)
    raise BasemapError(f"no basemap build at {builds_url} in the last {lookback} days")


@dataclass(frozen=True)
class BBox:
    """An area by its edges, in degrees (WGS 84)."""

    west: float
    south: float
    east: float
    north: float

    def __post_init__(self) -> None:
        if not (-180 <= self.west < self.east <= 180 and -90 <= self.south < self.north <= 90):
            raise ValueError(f"not a bounding box: {self}")

    def as_argument(self) -> str:
        return f"{self.west},{self.south},{self.east},{self.north}"


def _region_file(region: Mapping[str, Any], folder: Path) -> Path:
    """`region`, a GeoJSON Polygon or MultiPolygon (or a Feature of one), as a file."""
    geometry = region.get("geometry", region) if region.get("type") == "Feature" else region
    if geometry.get("type") not in ("Polygon", "MultiPolygon"):
        raise ValueError("the region must be a GeoJSON Polygon or MultiPolygon")
    path = folder / "region.geojson"
    path.write_text(json.dumps(geometry), encoding="utf-8")
    return path


def _run(command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    try:
        # The program is the configured PMTILES_BIN; the arguments are a list, never a shell.
        return subprocess.run(  # noqa: S603
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError as exc:
        raise BasemapError(
            f"{command[0]!r} was not found: run `python scripts/install-pmtiles.py` "
            "or set PMTILES_BIN"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise BasemapError(f"{' '.join(command[:2])} took longer than {timeout:.0f}s") from exc


def _failure(result: subprocess.CompletedProcess[str]) -> str:
    lines = (result.stderr or result.stdout).strip().splitlines()
    return lines[-1] if lines else f"exit status {result.returncode}"


def extract(
    source: str,
    output: Path,
    settings: Settings,
    *,
    max_zoom: int,
    bbox: BBox | None = None,
    region: Mapping[str, Any] | None = None,
    min_zoom: int | None = None,
    timeout: float = EXTRACT_TIMEOUT,
) -> None:
    """Cut the area (`bbox` or `region`; the whole world if neither) from zoom
    `min_zoom` (default 0) to `max_zoom` out of `source`, a build's URL or a local
    PMTiles file. Replace `output` only after verification succeeds. Raises `BasemapError`.

    Blocks while `pmtiles` runs: from async code use `asyncio.to_thread`."""
    if bbox is not None and region is not None:
        raise ValueError("give a bounding box or a region, not both")
    if not 0 <= max_zoom <= 15 or (min_zoom is not None and not 0 <= min_zoom <= max_zoom):
        raise ValueError(f"bad zoom levels: {min_zoom} to {max_zoom}")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Keep the temporary archive on the same filesystem for an atomic replacement.
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        archive = Path(folder) / "extract.pmtiles"
        command = [settings.pmtiles_bin, "extract", source, str(archive), "--quiet"]
        command.append(f"--maxzoom={max_zoom}")
        if min_zoom is not None:
            command.append(f"--minzoom={min_zoom}")
        if bbox is not None:
            command.append(f"--bbox={bbox.as_argument()}")
        if region is not None:
            command.append(f"--region={_region_file(region, Path(folder))}")
        result = _run(command, timeout)
        if result.returncode != 0:
            raise BasemapError(f"pmtiles extract failed: {_failure(result)}")
        verify(archive, settings)
        try:
            archive.replace(output)
        except OSError as exc:
            raise BasemapError(f"cannot replace {output}: {exc}") from exc


def verify(path: Path, settings: Settings) -> None:
    """Check that `path` is a well-formed PMTiles (version 3) archive."""
    with path.open("rb") as file:
        if file.read(len(PMTILES_MAGIC)) != PMTILES_MAGIC:
            raise BasemapError(f"{path.name} is not a PMTiles version 3 file")
    result = _run([settings.pmtiles_bin, "verify", str(path)], VERIFY_TIMEOUT)
    if result.returncode != 0:
        raise BasemapError(f"pmtiles verify failed for {path.name}: {_failure(result)}")


def merge(inputs: tuple[Path, Path], output: Path, settings: Settings) -> None:
    """Combine two extracts with disjoint zoom levels and verify the archive."""
    result = _run(
        [settings.pmtiles_bin, "merge", *(str(path) for path in inputs), str(output), "--quiet"],
        VERIFY_TIMEOUT,
    )
    if result.returncode != 0:
        raise BasemapError(f"pmtiles merge failed: {_failure(result)}")
    verify(output, settings)


def _source_build_day(source: str) -> date | None:
    """Recognize only Protomaps' YYYYMMDD.pmtiles name in a local path or URL."""
    name = urlsplit(source).path.rsplit("/", 1)[-1] if "://" in source else Path(source).name
    match = re.fullmatch(r"([0-9]{8})\.pmtiles", name)
    if not match:
        return None
    try:
        return date.fromisoformat(match[1])
    except ValueError:
        return None


async def configured_build(settings: Settings) -> Build:
    """Use the operator's dated local archive or discover the newest online build."""
    path = settings.basemap_local_file
    if path is not None:
        day = _source_build_day(path.name)
        if not path.is_absolute() or day is None:
            raise BasemapError("BASEMAP_LOCAL_FILE must be an absolute path to YYYYMMDD.pmtiles")
        if not path.is_file():
            raise BasemapError(f"BASEMAP_LOCAL_FILE is missing or not a file: {path}")
        return Build(day, str(path))
    async with httpx.AsyncClient(headers={"User-Agent": "theold.town"}) as client:
        return await latest_build(client, settings.basemap_builds_url)


# The overview map


@dataclass(frozen=True)
class Overview:
    """The current overview map: its file in the site's namespace (`tiles/...`), the
    build it was cut from, and the file it replaced (kept until the next refresh)."""

    path: str
    build_day: date | None
    max_zoom: int
    made_at: datetime
    previous: str | None = None
    pending_deletions: tuple[str, ...] = ()

    def to_json(self) -> bytes:
        return json.dumps(
            {
                "path": self.path,
                "build_day": self.build_day.isoformat() if self.build_day else None,
                "max_zoom": self.max_zoom,
                "made_at": self.made_at.isoformat(),
                "previous": self.previous,
                "pending_deletions": self.pending_deletions,
            }
        ).encode()

    @classmethod
    def from_json(cls, data: bytes) -> "Overview":
        found = json.loads(data)
        return cls(
            path=found["path"],
            build_day=date.fromisoformat(found["build_day"]) if found["build_day"] else None,
            max_zoom=found["max_zoom"],
            made_at=datetime.fromisoformat(found["made_at"]),
            previous=found.get("previous"),
            pending_deletions=tuple(found.get("pending_deletions", ())),
        )


async def current_overview(storage: Storage) -> Overview | None:
    """The overview map now in use, or None if none has been made."""
    try:
        data = await storage.namespace(SITE_NAMESPACE).get(OVERVIEW_MANIFEST)
    except NotFoundError:
        return None
    return Overview.from_json(data)


def overview_url(storage: Storage, overview: Overview) -> str:
    """Where browsers read the overview map from (the CDN, or the app's /media/)."""
    return storage.namespace(SITE_NAMESPACE).public_url(overview.path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


async def _chunks(path: Path) -> AsyncIterator[bytes]:
    with path.open("rb") as file:
        while chunk := await asyncio.to_thread(file.read, _CHUNK):
            yield chunk


async def archive_path(file: Path, prefix: str) -> str:
    digest = await asyncio.to_thread(_sha256, file)
    return f"{prefix}{digest[:16]}.pmtiles"


async def upload_archive(namespace: NamespaceStorage, path: str, file: Path) -> None:
    await namespace.put(path, _chunks(file), content_type=PMTILES_TYPE, cache_control=IMMUTABLE)


@contextlib.asynccontextmanager
async def _overview_lock(settings: Settings) -> AsyncIterator[None]:
    """Serialize the CLI and worker across hosts, including when storage is on S3."""
    async with get_engine(settings).begin() as connection:
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('theold.town'), hashtext('overview'))")
        )
        yield


async def _write_manifest(site: NamespaceStorage, overview: Overview) -> None:
    await site.put(
        OVERVIEW_MANIFEST,
        overview.to_json(),
        content_type="application/json",
        cache_control=MANIFEST_CACHE,
    )


async def _publish_overview(site: NamespaceStorage, overview: Overview) -> Overview:
    """Under the publication lock, record expired files before trying to remove them."""
    await _write_manifest(site, overview)
    failed = []
    error = None
    for path in overview.pending_deletions:
        try:
            await site.delete(path)
        except NotFoundError:
            pass  # A previous attempt may have stopped before clearing the queue.
        except Exception as exc:  # Local or S3 failure. Still try the other archives.
            failed.append(path)
            error = exc

    if len(failed) != len(overview.pending_deletions):
        overview = replace(overview, pending_deletions=tuple(failed))
        await _write_manifest(site, overview)
    if error is not None:
        raise error  # Let the worker retry the refresh.
    return overview


async def refresh_overview(
    storage: Storage,
    settings: Settings,
    *,
    source: str | None = None,
    build_day: date | None = None,
    max_zoom: int = OVERVIEW_MAX_ZOOM,
) -> Overview:
    """Cut a new overview map from the configured build (or from `source`, made on
    `build_day`), store it and make it current. Returns the new `Overview`."""
    if source is None:
        build = await configured_build(settings)
        source, build_day = build.source, build.day
    elif build_day is None:
        build_day = _source_build_day(source)
    site = storage.namespace(SITE_NAMESPACE)
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "overview.pmtiles"
        logger.info("Cutting the overview map (zoom 0-%d) from %s", max_zoom, source)
        await asyncio.to_thread(extract, source, file, settings, max_zoom=max_zoom)
        path = await archive_path(file, OVERVIEW_PREFIX)
        # A rebuild can reuse the previous archive's path. Another publisher must
        # not retire it between our upload and the manifest switch, or vice versa.
        async with _overview_lock(settings):
            await upload_archive(site, path, file)
            old = await current_overview(storage)
            previous = None
            pending: set[str] = set()
            if old is not None:
                previous = old.previous if old.path == path else old.path
                pending.update(old.pending_deletions)
                if old.previous is not None:
                    pending.add(old.previous)
                # A later build can reuse even an archive queued for deletion.
                pending.difference_update((path, previous))
            overview = Overview(
                path=path,
                build_day=build_day,
                max_zoom=max_zoom,
                made_at=datetime.now(UTC),
                previous=previous,
                pending_deletions=tuple(sorted(pending)),
            )
            overview = await _publish_overview(site, overview)
    logger.info("The overview map is now %s (build date %s)", path, build_day or "unknown")
    return overview
