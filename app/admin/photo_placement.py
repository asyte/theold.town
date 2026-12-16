"""Place a draft using the same coordinate fields with or without the map."""

import math
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from geoalchemy2 import WKTElement
from sqlalchemy import ColumnElement, func, select
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin.map_settings import editor_tiles_url
from app.admin.photos import Config, Database, Editor
from app.admin.shell import flash
from app.auth.authorization import scope_to_user
from app.db import SRID
from app.hosts import SiteKind, site_route
from app.i18n import gettext
from app.models.activity import ActivityAction
from app.models.municipality import Municipality
from app.models.photo import GeographicLocation, Photograph, PhotoStatus
from app.security_headers import map_page_headers
from app.storage import PRIVATE_DEFAULT, StorageDep
from app.templating import templates

router = APIRouter(prefix="/photos/{photo_id}", route_class=site_route(SiteKind.ADMIN))
POINTS = ("subject", "camera", "viewing_spot")
NUMBERS = ("bearing", "field_of_view", "tilt", "accuracy_metres")
FLAGS = ("location_is_estimate", "direction_is_estimate", "same_as_camera")


async def _initial(db: Database, location: GeographicLocation | None) -> dict[str, str]:
    if location is None:
        return {"tilt": "0", "same_as_camera": "1"}
    # Read the coordinates at full precision, including zeroes on either axis.
    coordinates: list[ColumnElement[float]] = []
    for name in POINTS:
        point = getattr(GeographicLocation, name)
        coordinates.extend(
            (func.ST_Y(point).label(name + "_lat"), func.ST_X(point).label(name + "_lng"))
        )
    row = await db.execute(
        select(*coordinates).where(GeographicLocation.photograph_id == location.photograph_id)
    )
    form = {k: str(v) for k, v in row.mappings().one().items() if v is not None}
    for name in NUMBERS:
        if (value := getattr(location, name)) is not None:
            form[name] = str(value)
    if location.camera == location.viewing_spot:
        form["same_as_camera"] = "1"
    if location.location_is_estimate:
        form["location_is_estimate"] = "1"
    if location.direction_is_estimate:
        form["direction_is_estimate"] = "1"
    return form


def _parse(
    request: Request, form: dict[str, str], errors: dict[str, str]
) -> dict[str, float | None]:
    _ = gettext(request)
    values: dict[str, float | None] = {}

    def number(key: str, low: float, high: float, error: str) -> None:
        values[key] = None
        if raw := form.get(key):
            try:
                value = float(raw)
            except ValueError:
                value = math.nan
            if math.isfinite(value) and low <= value <= high:
                values[key] = value
            else:
                errors[key] = error

    if form.get("same_as_camera") and (form.get("camera_lat") or form.get("camera_lng")):
        for axis in ("lat", "lng"):
            form["viewing_spot_" + axis] = form.get("camera_" + axis, "")
    for name in POINTS:
        lat, lng = name + "_lat", name + "_lng"
        number(lat, -90, 90, _("Enter a latitude from -90 to 90."))
        number(lng, -180, 180, _("Enter a longitude from -180 to 180."))
        if bool(form.get(lat)) != bool(form.get(lng)):
            errors[lng if form.get(lat) else lat] = _("Enter both coordinates or leave both blank.")

    number("bearing", -math.inf, math.inf, _("Enter a bearing in degrees."))
    # A very small negative remainder can round up to exactly 360.
    if (bearing := values["bearing"]) is not None:
        values["bearing"] = bearing % 360 % 360
    number("field_of_view", 10, 120, _("Enter a field of view from 10 to 120 degrees."))
    number("tilt", -90, 90, _("Enter a tilt from -90 to 90 degrees."))
    number("accuracy_metres", 0, math.inf, _("Enter an accuracy of zero metres or more."))
    return values


async def _save(
    db: Database,
    user: Editor,
    photo: Photograph,
    location: GeographicLocation | None,
    form: dict[str, str],
    values: dict[str, float | None],
) -> None:
    before = snapshot(location) if location else None
    if location is None:
        location = GeographicLocation(photograph_id=photo.id)
        db.add(location)
    for name in POINTS:
        lat, lng = values[name + "_lat"], values[name + "_lng"]
        point = None if lat is None else WKTElement(f"POINT({lng} {lat})", srid=SRID)
        setattr(location, name, point)
    location.bearing = values["bearing"]
    location.field_of_view = values["field_of_view"]
    location.tilt = values["tilt"] or 0
    location.accuracy_metres = values["accuracy_metres"]
    location.location_is_estimate = bool(form.get("location_is_estimate"))
    location.direction_is_estimate = bool(form.get("direction_is_estimate"))
    # Compare WKB with WKB so re-saving coordinates creates no spurious activity.
    await db.flush()
    await db.refresh(location)
    await record_activity(
        db,
        ActivityAction.UPDATED if before else ActivityAction.CREATED,
        location,
        actor=user,
        municipality_id=photo.municipality_id,
        before=before,
    )


@router.api_route("/placement", methods=["GET", "POST"])
async def placement(
    request: Request,
    photo_id: uuid.UUID,
    db: Database,
    user: Editor,
    settings: Config,
    storage: StorageDep,
) -> Response:
    _ = gettext(request)
    query = select(Photograph).where(
        Photograph.id == photo_id, Photograph.status == PhotoStatus.DRAFT
    )
    if request.method == "POST":
        # Serialize initial placement and edits with moves and publication.
        query = query.with_for_update()
    photo = await db.scalar(scope_to_user(query, user, Photograph.municipality_id))
    if photo is None:
        raise HTTPException(404)
    location = await db.get(GeographicLocation, photo.id)
    errors: dict[str, str] = {}
    if request.method == "POST":
        data = await request.form()
        form = {k: v.strip() for k, v in data.items() if isinstance(v, str)}
        for key in FLAGS:
            form[key] = "1" if data.get(key) == "1" else ""
        if "viewing_spot_lat" not in data and "viewing_spot_lng" not in data:
            form["same_as_camera"] = "1"
        values = _parse(request, form, errors)
        if not errors:
            await _save(db, user, photo, location, form, values)
            flash(request, _("Placement saved."))
            await db.commit()
            return RedirectResponse(f"/photos/{photo.id}/placement", status_code=303)
    else:
        form = await _initial(db, location)

    town, lat, lng = (
        await db.execute(
            select(
                Municipality,
                func.ST_Y(Municipality.default_center),
                func.ST_X(Municipality.default_center),
            ).where(Municipality.id == photo.municipality_id)
        )
    ).one()
    tiles_url = await editor_tiles_url(storage, town)
    headers = {"Cache-Control": PRIVATE_DEFAULT}
    if tiles_url:
        headers.update(map_page_headers(settings))
    return templates.TemplateResponse(
        request,
        "admin/photo_placement.html",
        {
            "photo": photo,
            "town": town,
            "latitude": lat,
            "longitude": lng,
            "tiles_url": tiles_url,
            "form": form,
            "errors": errors,
        },
        headers=headers,
        status_code=422 if errors else 200,
    )
