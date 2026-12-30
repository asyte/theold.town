"""A municipality's map settings (`/municipalities/{municipality_id}/map`): its default
map view and its tile areas (docs/design.md, Admin panel: Municipalities).

Usually both come from the municipality's official outline when it is created
(M1.037). This page adjusts them (adding an outlying village, trimming an area), or
sets them by hand when no outline was found. The admin's only, until
representatives get it (M5.004).

- **The map** is the municipality's own tiles once they are made (M1.027), or the
  overview map before that (`app/tiles/basemap.py`). It shows the official outline
  if there is one, the saved default view as a dashed frame, and the tile areas in
  Terra Draw (`app/static/js/map-settings.js`, vendored by `scripts/mapvendor.py`),
  which adds, reshapes and deletes them.
- **The default view** is typed as a centre (latitude, longitude) and a zoom, or
  taken from the map ("Use the map's view"). It must show some of a tile area.
- **The tile areas** travel as a GeoJSON MultiPolygon in one field, which the
  drawing tools fill in (and anyone may edit by hand). Each save checks them with
  `clean_outline` (`app/places/boundary.py`): a shape that crosses itself is split
  where it crosses; one with no surface is refused, as are areas larger than
  `TILE_AREAS_MAX_KM2` in all. The page estimates the tiles' size up to
  `TILES_MAX_ZOOM` (`app/tiles/estimate.py`).
- **Saving** changed tile areas sets `tiles_status` to `pending` and queues tile
  generation and address extraction after commit. Each job is deduplicated by
  municipality ID. Unchanged areas are left as they are: the
  form sends back the text it was given, so rounding to 6 decimals changes nothing.
  Every change is recorded in the activity log.
"""

import hashlib
import json
import math
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any

from babel.numbers import format_decimal
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from geoalchemy2 import WKTElement
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin.municipalities import MAX_OUTLINE_FORM_BYTES, edit_path, page_locale
from app.admin.shell import flash
from app.auth.authorization import require_admin
from app.config import Settings, get_settings
from app.db import SRID, get_session
from app.geocoding.jobs import refresh_municipality_addresses
from app.hosts import SiteKind, forget_municipality_hosts, site_route
from app.i18n import gettext
from app.jobs import enqueue
from app.models.activity import ActivityAction
from app.models.municipality import MIN_ZOOM, Municipality, TilesStatus
from app.models.user import User
from app.places.boundary import (
    MAX_OUTLINE_LENGTH,
    VIEW_MAX_ZOOM,
    clean_outline,
    is_outline,
    polygon_geometry,
    view_bounds,
    view_meets_areas,
)
from app.security_headers import map_page_headers
from app.storage import Storage, StorageDep
from app.templating import templates
from app.tiles.basemap import current_overview, overview_url
from app.tiles.estimate import estimate_bytes
from app.tiles.jobs import generate_municipality_tiles
from app.tiles.municipality import municipality_tiles_url

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

MAP_PATH = "/municipalities/{municipality_id}/map"

MAX_LATITUDE = 85.0511
"""The map's edge (Web Mercator's), north and south."""
COORDINATE_DECIMALS = 6
"""Decimals kept of a typed centre: about 10 cm."""


def map_path(municipality_id: uuid.UUID) -> str:
    return f"{edit_path(municipality_id)}/map"


@dataclass(frozen=True)
class Saved:
    """What the municipality has now, as the page shows it."""

    tile_areas: str  # GeoJSON MultiPolygon with 6 decimals; "" if none
    tile_areas_ewkt: str  # the same at full precision, as extended WKT; "" if none
    boundary: str  # the official outline, the same way; "" if none
    longitude: float | None
    latitude: float | None
    zoom: int | None

    def revision(self, municipality_id: uuid.UUID) -> str:
        """Only the editable map state, independent of tile generation and profile edits."""
        state = (
            str(municipality_id),
            self.longitude,
            self.latitude,
            self.zoom,
            self.tile_areas_ewkt,
        )
        return hashlib.sha256(json.dumps(state).encode()).hexdigest()


_SAVED = text(
    """
    SELECT ST_AsGeoJSON(tile_areas, 6) AS tile_areas, ST_AsEWKT(tile_areas) AS tile_areas_ewkt,
           ST_AsGeoJSON(boundary, 6) AS boundary,
           ST_X(default_center) AS longitude, ST_Y(default_center) AS latitude, default_zoom
    FROM municipality WHERE id = :id
    """
)


async def _saved(db: AsyncSession, municipality_id: uuid.UUID) -> Saved:
    row = (await db.execute(_SAVED, {"id": municipality_id})).one()
    return Saved(
        tile_areas=row.tile_areas or "",
        tile_areas_ewkt=row.tile_areas_ewkt or "",
        boundary=row.boundary or "",
        longitude=row.longitude,
        latitude=row.latitude,
        zoom=row.default_zoom,
    )


@dataclass
class MapForm:
    """The form's values, as typed or as saved, and its problems by field."""

    latitude: str = ""
    longitude: str = ""
    zoom: str = ""
    tile_areas: str = ""
    errors: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def of(cls, saved: Saved) -> "MapForm":
        def number(value: float | None) -> str:
            return "" if value is None else f"{value:.{COORDINATE_DECIMALS}f}"

        return cls(
            latitude=number(saved.latitude),
            longitude=number(saved.longitude),
            zoom="" if saved.zoom is None else str(saved.zoom),
            tile_areas=saved.tile_areas,
        )

    def add(self, name: str, message: str) -> None:
        self.errors.setdefault(name, []).append(message)


def _parse(geojson: str) -> dict[str, Any] | None:
    """`geojson` read as a geometry (just its type and coordinates), or None."""
    try:
        value = json.loads(geojson)
    except ValueError:
        return None
    if not isinstance(value, dict) or "coordinates" not in value:
        return None
    return {"type": value.get("type"), "coordinates": value["coordinates"]}


def _estimate(request: Request, settings: Settings, geojson: str) -> str | None:
    """The estimated size of the tiles for `geojson`, in the page's language."""
    geometry = _parse(geojson) if geojson else None
    # An error page can still contain the rejected coordinates for correction.
    if not is_outline(geometry, allow_repair=True):
        return None
    _tiles, size = estimate_bytes(geometry, settings.tiles_max_zoom)
    return format_decimal(size / 1e6, "#,##0.0", locale=page_locale(request))


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, COORDINATE_DECIMALS)


def _number(text_value: str, low: float, high: float) -> float | None:
    try:
        value = float(text_value.strip())
    except ValueError:
        return None
    return value if math.isfinite(value) and low <= value <= high else None


def _page(
    request: Request,
    settings: Settings,
    municipality: Municipality,
    saved: Saved,
    form: MapForm,
    tiles_url: str | None,
    *,
    conflict: bool = False,
) -> HTMLResponse:
    headers = {"Cache-Control": "no-store"}
    if tiles_url is not None:
        headers.update(map_page_headers(settings))
    view: dict[str, Any] | None = None
    if saved.zoom is not None and saved.longitude is not None and saved.latitude is not None:
        west, south, east, north = view_bounds(saved.longitude, saved.latitude, saved.zoom)
        frame = [[west, south], [east, south], [east, north], [west, north], [west, south]]
        view = {"type": "Polygon", "coordinates": [frame]}
    return templates.TemplateResponse(
        request,
        "admin/municipality_map.html",
        {
            "municipality": municipality,
            "form": form,
            "revision": None if conflict else saved.revision(municipality.id),
            "errors": form.errors,
            "saved": saved,
            "saved_view": json.dumps(view) if view else "",
            "tiles_url": tiles_url,
            "estimate": None if conflict else _estimate(request, settings, form.tile_areas),
            "max_zoom": settings.tiles_max_zoom,
            "max_km2": format_decimal(settings.tile_areas_max_km2, locale=page_locale(request)),
            "view_max_zoom": VIEW_MAX_ZOOM,
            "edit_path": edit_path(municipality.id),
            "action": map_path(municipality.id),
        },
        status_code=409 if conflict else 400 if form.errors else 200,
        headers=headers,
    )


async def editor_tiles_url(storage: Storage, municipality: Municipality) -> str | None:
    """Use the active tiles if present, even while a replacement is being made."""
    if url := municipality_tiles_url(storage, municipality):
        return url
    overview = await current_overview(storage)
    return overview_url(storage, overview) if overview else None


async def _find(
    db: AsyncSession, municipality_id: uuid.UUID, *, lock: bool = False
) -> Municipality:
    # Every column loaded fresh, so the activity snapshot sees the map fields.
    municipality = await db.get(
        Municipality, municipality_id, populate_existing=True, with_for_update=lock
    )
    if municipality is None:
        raise HTTPException(status_code=404)
    return municipality


@router.get(MAP_PATH, response_class=HTMLResponse)
async def map_settings(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: StorageDep,
    _user: Annotated[User, Depends(require_admin)],
) -> HTMLResponse:
    municipality = await _find(db, municipality_id)
    saved = await _saved(db, municipality.id)
    return _page(
        request,
        settings,
        municipality,
        saved,
        MapForm.of(saved),
        await editor_tiles_url(storage, municipality),
    )


@dataclass(frozen=True)
class Checked:
    """A form that passed its checks: the view, and the tile areas to keep."""

    latitude: float
    longitude: float
    zoom: int
    areas: WKTElement
    unchanged: bool  # the tile areas sent back as they were given
    repaired: bool  # an area crossed itself and was split


def _whole_number(text_value: str, low: int, high: int) -> int | None:
    value = _number(text_value, low, high)
    return int(value) if value is not None and value == int(value) else None


async def check_map_form(
    request: Request, db: AsyncSession, settings: Settings, form: MapForm, saved: Saved
) -> Checked | None:
    """Tidy `form` and check it, adding its problems in the page's language. The
    values to save, or None if it has problems."""
    _ = gettext(request)
    form.tile_areas = form.tile_areas.strip()

    # The default view.
    lat = _number(form.latitude, -MAX_LATITUDE, MAX_LATITUDE)
    if lat is None:
        form.add("latitude", _("Enter a latitude from -85 to 85, such as 40.88."))
    lng = _number(form.longitude, -180, 180)
    if lng is None:
        form.add("longitude", _("Enter a longitude from -180 to 180, such as -88.63."))
    zoom = _whole_number(form.zoom, MIN_ZOOM, VIEW_MAX_ZOOM)
    if zoom is None:
        form.add(
            "zoom",
            _("Enter a whole number from %(min)d to %(max)d.")
            % {"min": MIN_ZOOM, "max": VIEW_MAX_ZOOM},
        )

    # The tile areas: as they were, or drawn anew.
    unchanged = bool(saved.tile_areas) and _parse(form.tile_areas) == _parse(saved.tile_areas)
    areas: WKTElement | None = None
    repaired = False
    if not form.tile_areas:
        form.add("tile_areas", _("Draw at least one tile area on the map."))
    elif unchanged:
        areas = WKTElement(saved.tile_areas_ewkt, extended=True)
    elif len(form.tile_areas) > MAX_OUTLINE_LENGTH or _parse(form.tile_areas) is None:
        form.add("tile_areas", _("The tile areas could not be read. Draw them again."))
    else:
        cleaned = await clean_outline(db, form.tile_areas, 0)
        locale = page_locale(request)
        if cleaned is None or not cleaned.fits_forms:
            form.add(
                "tile_areas",
                _(
                    "The tile areas are not shapes that can be used: each needs at "
                    "least three corners and some surface. Draw them again."
                ),
            )
        elif cleaned.tile_areas_m2 > settings.tile_areas_max_km2 * 1e6:
            form.add(
                "tile_areas",
                _(
                    "The tile areas cover %(area)s km², more than the %(max)s km² "
                    "allowed. Draw smaller areas."
                )
                % {
                    "area": format_decimal(cleaned.tile_areas_m2 / 1e6, "#,##0.0", locale=locale),
                    "max": format_decimal(settings.tile_areas_max_km2, locale=locale),
                },
            )
        else:
            areas = cleaned.tile_areas
            repaired = cleaned.repaired
            form.tile_areas = cleaned.tile_areas_geojson

    if lat is None or lng is None or zoom is None or areas is None:
        return None
    if not await view_meets_areas(db, areas, view_bounds(lng, lat, zoom)):
        form.add(
            "view",
            _(
                "The default view shows none of the tile areas. Move the view, or draw "
                "an area where it is."
            ),
        )
        return None
    return Checked(
        latitude=round(lat, COORDINATE_DECIMALS),
        longitude=round(lng, COORDINATE_DECIMALS),
        zoom=zoom,
        areas=areas,
        unchanged=unchanged,
        repaired=repaired,
    )


@router.post(
    MAP_PATH,
    response_class=HTMLResponse,
    max_body_size=MAX_OUTLINE_FORM_BYTES,
    form_limits={"max_part_size": MAX_OUTLINE_FORM_BYTES},
)
async def save_map_settings(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: StorageDep,
    user: Annotated[User, Depends(require_admin)],
    latitude: Annotated[str, Form()] = "",
    longitude: Annotated[str, Form()] = "",
    zoom: Annotated[str, Form()] = "",
    tile_areas: Annotated[str, Form()] = "",
    map_revision: Annotated[str, Form()] = "",
) -> Response:
    municipality = await _find(db, municipality_id, lock=True)
    saved = await _saved(db, municipality.id)
    form = MapForm(latitude=latitude, longitude=longitude, zoom=zoom, tile_areas=tile_areas)
    if map_revision != saved.revision(municipality.id):
        return _page(request, settings, municipality, saved, form, tiles_url=None, conflict=True)

    checked = await check_map_form(request, db, settings, form, saved)
    if checked is None:
        if polygon_geometry(_parse(form.tile_areas)) is None:
            form.tile_areas = saved.tile_areas  # the map cannot show what it cannot read
        tiles_url = await editor_tiles_url(storage, municipality)
        return _page(request, settings, municipality, saved, form, tiles_url)

    before = snapshot(municipality)
    view = (checked.latitude, checked.longitude, checked.zoom)
    if (_rounded(saved.latitude), _rounded(saved.longitude), saved.zoom) != view:
        point = f"POINT({checked.longitude} {checked.latitude})"
        # GeoAlchemy binds WKT as well as WKB (the column is typed for what it reads).
        municipality.default_center = WKTElement(point, srid=SRID)  # type: ignore[assignment]
        municipality.default_zoom = checked.zoom
    areas_changed = not checked.unchanged and not await _same_areas(
        db, municipality.id, checked.areas
    )
    if areas_changed:
        municipality.tile_areas = checked.areas  # type: ignore[assignment]
        municipality.tiles_status = TilesStatus.PENDING
        key = str(municipality.id)
        enqueue(generate_municipality_tiles, key, dedupe_key=key, session=db)
        enqueue(refresh_municipality_addresses, key, dedupe_key=key, session=db)

    entry = await record_activity(
        db, ActivityAction.UPDATED, municipality, actor=user, before=before
    )
    _ = gettext(request)
    if entry is None:
        flash(request, _("Nothing was changed."), kind="info")
    elif areas_changed:
        flash(
            request,
            _("The map settings of %(name)s are saved. Its map tiles are made again.")
            % {"name": municipality.name},
        )
    else:
        flash(request, _("The map settings of %(name)s are saved.") % {"name": municipality.name})
    if checked.repaired:
        flash(
            request,
            _("A tile area crossed itself, so it was split where it crossed. Check it on the map."),
            kind="info",
        )
    await db.commit()
    forget_municipality_hosts(request)
    return RedirectResponse(map_path(municipality.id), status_code=303)


_SAME = text(
    """
    SELECT tile_areas IS NOT NULL AND ST_Equals(tile_areas, ST_GeomFromEWKT(:areas))
    FROM municipality WHERE id = :id
    """
)


async def _same_areas(db: AsyncSession, municipality_id: uuid.UUID, areas: WKTElement) -> bool:
    """Whether `areas` is the same shape as the municipality's tile areas now."""
    return bool(await db.scalar(_SAME, {"id": municipality_id, "areas": areas.desc}))
