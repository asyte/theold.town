"""The municipality pages: the list (`GET /municipalities`), a new municipality
(`/municipalities/new`), editing one (`/municipalities/{municipality_id}`), and
changing its publication status.

- **Who.** The list shows the municipalities the user may open (`scope_to_user`).
  Creating and changing status are the admin's (`require_admin`). The edit
  page is open to the municipality's representative too
  (`require_municipality_access`), but only the admin changes the subdomain and the
  plan: a representative's form has no such fields, and any posted are ignored.
  Refusals are 404.
- **Checks.** The form shows its own translated messages next to each field, with
  status 400; the model's checks (`app/models/municipality.py`) back them up. The
  subdomain may not be reserved, the admin host's or another municipality's.
  Languages are the complete interface languages (`languages.toml`), and the default
  is one of those chosen.
- **Finding the place** (M1.037). `/municipalities/new` starts with a search: the
  admin types the name and picks the place. In the US the suggestions come from
  the local Census list as they type (`/places/search`, `app/admin/places.py`), or
  from the Search button without JavaScript; elsewhere the Search button asks
  OpenStreetMap's Nominatim once. Picking one (`?place=census:2665440` or
  `?place=osm:R134564`) fetches its official outline (`app/places/outlines.py`)
  and shows it on the overview map, with the form prefilled. With no outline, the
  form says so and the tile area is drawn by hand later (M1.026). `?manual=1` is
  the form with nothing looked up.
- **Creating** saves the municipality with a storage key (`free_storage_key`), makes
  its storage folders (`ensure_namespace`, quick on both backends: a few folders on
  disk, nothing on S3) and records `CREATED`, all before the one commit. With an
  outline, it also stores it (`boundary`), makes it plus `OUTLINE_BUFFER_METRES` the
  first tile area, fits the default view to it (`app/places/boundary.py`) and
  queues tile generation and local address extraction for after the
  commit. The outline travels in the form as GeoJSON and is checked and cleaned
  again when posted.
- **Renaming the subdomain** of a municipality that was ever published breaks its
  old links, so the form warns and asks for a tick to confirm; the old subdomain
  then redirects (301) to the new one for `SUBDOMAIN_REDIRECT_DAYS`
  (`SubdomainRedirect`, followed by `app/hosts.py`).
- **Publishing** checks the saved draft again at submission, including the current
  tile job status. Unpublishing asks for confirmation and returns it to draft
  without losing the date it was last published.
- **Archiving** hides a municipality from the public (its site answers 410, "no
  longer available") and keeps everything. It asks for confirmation first.
  Unarchiving makes it a draft again.
- **Preview** (`/municipalities/{municipality_id}/preview`) sends the user to the
  municipality's site with a preview token (`app/hosts.py`), so a draft can be seen
  before it is published. Open to whoever may edit the municipality.

After each commit the public sites' cache of municipalities is cleared
(`forget_municipality_hosts`), so a change shows on the municipality's site at once.

Every change is recorded in the activity log before its commit (`app/activity.py`).
"""

import hashlib
import json
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Annotated, Any

import httpx
from asyncpg.exceptions import UniqueViolationError
from babel import Locale, UnknownLocaleError
from babel.numbers import format_decimal
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin.nav import NavItem, navigation
from app.admin.places import CENSUS_PREFIX, OSM_PREFIX, SEARCH_PATH
from app.admin.shell import confirmation_page, flash
from app.auth.authorization import (
    require_admin,
    require_municipality_access,
    require_user,
    scope_to_user,
)
from app.auth.middleware import MAX_FORM_BYTES
from app.config import Settings, get_settings
from app.db import get_session, utc_now
from app.geocoding.jobs import refresh_municipality_addresses
from app.hosts import (
    PREVIEW_PARAM,
    SiteKind,
    forget_municipality_hosts,
    preview_token,
    site_route,
)
from app.i18n import N_, current_language, gettext
from app.i18n.catalogs import Catalogs
from app.jobs import enqueue
from app.models.activity import ActivityAction
from app.models.municipality import (
    COUNTRIES,
    NAME_MAX_LENGTH,
    REGION_MAX_LENGTH,
    RESERVED_SUBDOMAINS,
    SUBDOMAIN_MAX_LENGTH,
    SUBDOMAIN_MIN_LENGTH,
    BoundarySource,
    InvalidMunicipalityError,
    Municipality,
    MunicipalityPlan,
    MunicipalityStatus,
    TilesStatus,
    check_subdomain,
    free_storage_key,
    keep_old_subdomain,
    release_subdomain,
)
from app.models.photo import Photograph
from app.models.place import Place
from app.models.user import User, UserRole
from app.places import outlines
from app.places.boundary import MAX_OUTLINE_LENGTH, CleanOutline, clean_outline, fit_view
from app.places.gazetteer import fold
from app.places.search import MAX_QUERY_LENGTH, search_places
from app.security_headers import map_page_headers
from app.storage import Storage, StorageDep
from app.templating import templates
from app.tiles.basemap import current_overview, overview_url
from app.tiles.jobs import generate_municipality_tiles

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

MUNICIPALITIES_PATH = "/municipalities"
NEW_PATH = MUNICIPALITIES_PATH + "/new"

# GeoJSON from PostGIS is ASCII. Each byte can become a three-byte %XX escape.
MAX_ENCODED_OUTLINE_BYTES = 3 * MAX_OUTLINE_LENGTH
MAX_OUTLINE_FORM_BYTES = MAX_FORM_BYTES + MAX_ENCODED_OUTLINE_BYTES

navigation.register(NavItem("municipalities", N_("Municipalities"), MUNICIPALITIES_PATH))

DESCRIPTION_MAX_LENGTH = 5000
SUBDOMAIN_TAKEN = N_("Another municipality already uses this subdomain.")
FIND_LIMIT = 20
"""The most places the search step lists."""

STATUS_LABELS = {
    MunicipalityStatus.DRAFT: N_("Draft"),
    MunicipalityStatus.PUBLISHED: N_("Published"),
    MunicipalityStatus.ARCHIVED: N_("Archived"),
}
PLAN_LABELS = {
    MunicipalityPlan.FREE: N_("Free"),
    MunicipalityPlan.PAID: N_("Paid"),
}


def edit_path(municipality_id: uuid.UUID) -> str:
    return f"{MUNICIPALITIES_PATH}/{municipality_id}"


@dataclass
class MunicipalityForm:
    """The form's values, as typed or as saved, and its problems by field."""

    name: str = ""
    state_or_region: str = ""
    country: str = ""
    subdomain: str = ""
    description: str = ""
    cover_photo_id: str = ""
    languages: list[str] = field(default_factory=list)
    default_language: str = ""
    plan: str = MunicipalityPlan.FREE.value
    plan_override: bool = False
    confirm_rename: bool = False
    # The place picked in the search step (M1.037), carried in hidden fields:
    # `place` is its ID (census:GEOID or osm:R123), `outline` its outline as GeoJSON
    # and `outline_source` a `BoundarySource`. Empty when nothing was picked.
    place: str = ""
    place_label: str = ""
    outline: str = ""
    outline_source: str = ""
    errors: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def of(cls, municipality: Municipality) -> "MunicipalityForm":
        return cls(
            name=municipality.name,
            state_or_region=municipality.state_or_region,
            country=municipality.country,
            subdomain=municipality.subdomain,
            description=municipality.description,
            cover_photo_id=str(municipality.cover_photo_id or ""),
            languages=list(municipality.languages),
            default_language=municipality.default_language,
            plan=municipality.plan.value,
            plan_override=municipality.plan_override,
        )

    def add(self, name: str, message: str) -> None:
        self.errors.setdefault(name, []).append(message)


def _catalogs(request: Request) -> Catalogs:
    catalogs: Catalogs = request.app.state.catalogs
    return catalogs


def page_locale(request: Request) -> Locale:
    try:
        return Locale.parse(current_language(request), sep="-")
    except (ValueError, UnknownLocaleError):
        return Locale("en")


def country_options(request: Request) -> list[tuple[str, str]]:
    """Every country as (code, name in the page's language), by name."""
    names = page_locale(request).territories
    found = [(code, str(names.get(code, code))) for code in COUNTRIES]
    return sorted(found, key=lambda option: option[1].casefold())


def language_options(request: Request) -> list[tuple[str, str]]:
    """The languages a municipality may offer: the complete ones, by their own names."""
    return [(language.code, language.name) for language in _catalogs(request).complete]


def _is_admin(user: User) -> bool:
    return user.role is UserRole.ADMIN


def _profile_revision(municipality: Municipality, *, admin: bool) -> str:
    """Only changes the editor could overwrite should invalidate the form."""
    state: list[object] = [
        str(municipality.id),
        municipality.name,
        municipality.state_or_region,
        municipality.country,
        municipality.description,
        str(municipality.cover_photo_id or ""),
        municipality.languages,
        municipality.default_language,
    ]
    if admin:
        state.extend([municipality.subdomain, municipality.plan.value, municipality.plan_override])
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


async def check_form(
    request: Request,
    db: AsyncSession,
    settings: Settings,
    form: MunicipalityForm,
    municipality: Municipality | None,
    *,
    admin: bool,
) -> None:
    """Tidy `form`'s values and add its problems, in the page's language.
    `municipality` is the one edited, None for a new one."""
    _ = gettext(request)
    form.name = form.name.strip()
    form.state_or_region = form.state_or_region.strip()
    form.country = form.country.strip().upper()
    form.description = form.description.strip()
    too_long = _("Use at most %(max)d characters.")

    if not form.name:
        form.add("name", _("Enter the municipality's name."))
    elif len(form.name) > NAME_MAX_LENGTH:
        form.add("name", too_long % {"max": NAME_MAX_LENGTH})
    if len(form.state_or_region) > REGION_MAX_LENGTH:
        form.add("state_or_region", too_long % {"max": REGION_MAX_LENGTH})
    if form.country not in COUNTRIES:
        form.add("country", _("Choose a country from the list."))
    if len(form.description) > DESCRIPTION_MAX_LENGTH:
        form.add("description", too_long % {"max": DESCRIPTION_MAX_LENGTH})

    offered = {code for code, _name in language_options(request)}
    if not form.languages:
        form.add("languages", _("Choose at least one language."))
    elif any(code not in offered for code in form.languages):
        form.add("languages", _("Choose languages from the list."))
    if form.default_language not in offered:
        form.add("default_language", _("Choose a language from the list."))
    elif form.languages and form.default_language not in form.languages:
        form.add("default_language", _("Choose one of the languages ticked above."))

    if admin:
        await _check_subdomain(request, db, settings, form, municipality)
        if form.plan not in {plan.value for plan in MunicipalityPlan}:
            form.add("plan", _("Choose a plan from the list."))


async def _check_subdomain(
    request: Request,
    db: AsyncSession,
    settings: Settings,
    form: MunicipalityForm,
    municipality: Municipality | None,
) -> None:
    _ = gettext(request)
    form.subdomain = form.subdomain.strip().lower()
    subdomain = form.subdomain
    if not subdomain:
        form.add("subdomain", _("Enter a subdomain."))
        return
    if not SUBDOMAIN_MIN_LENGTH <= len(subdomain) <= SUBDOMAIN_MAX_LENGTH:
        form.add(
            "subdomain",
            _("Use %(min)d to %(max)d characters.")
            % {"min": SUBDOMAIN_MIN_LENGTH, "max": SUBDOMAIN_MAX_LENGTH},
        )
        return
    if subdomain in RESERVED_SUBDOMAINS or subdomain == settings.admin_subdomain:
        form.add("subdomain", _("This subdomain is reserved for the site. Choose another."))
        return
    try:
        check_subdomain(subdomain)
    except InvalidMunicipalityError:
        form.add(
            "subdomain",
            _("Use only letters, digits and hyphens, with no hyphen first or last."),
        )
        return
    taken = select(Municipality.id).where(Municipality.subdomain == subdomain)
    if municipality is not None:
        taken = taken.where(Municipality.id != municipality.id)
    if await db.scalar(taken) is not None:
        form.add("subdomain", _(SUBDOMAIN_TAKEN))
        return
    if (
        municipality is not None
        and subdomain != municipality.subdomain
        and was_published(municipality)
        and not form.confirm_rename
    ):
        form.add("confirm_rename", _("Tick the box to confirm the new subdomain."))


def was_published(municipality: Municipality) -> bool:
    """Whether the municipality was ever published, so has public links to keep."""
    return municipality.published_at is not None


def publication_problems(request: Request, municipality: Municipality) -> dict[str, str]:
    """The outstanding items on the saved draft's publication checklist."""
    _ = gettext(request)
    problems = {}
    if municipality.default_center is None or municipality.default_zoom is None:
        problems["view"] = _("Set the default map view.")
    if municipality.tiles_status is not TilesStatus.READY:
        problems["tiles"] = _("Map tiles are not ready. Check tile generation.")
    if not municipality.languages:
        problems["languages"] = _("Choose at least one language.")
    if not municipality.description.strip():
        problems["description"] = _("Add a description.")
    return problems


@dataclass(frozen=True)
class OutlineView:
    """The outline shown on the creation form: the place, its area, the map."""

    area: str  # "52.5 km² (20.3 sq mi)", in the page's language
    geojson: str
    map_url: str | None  # the overview map; None if none is made yet


def _page(
    request: Request,
    settings: Settings,
    user: User,
    form: MunicipalityForm,
    municipality: Municipality | None,
    status_code: int = 200,
    *,
    outline: OutlineView | None = None,
    outline_problem: str | None = None,
    covers: list[tuple[str, str]] | None = None,
    revision: str | None = None,
) -> HTMLResponse:
    _ = gettext(request)
    headers = {"Cache-Control": "no-store"}
    if outline is not None and outline.map_url is not None:
        headers.update(map_page_headers(settings))
    return templates.TemplateResponse(
        request,
        "admin/municipality_form.html",
        {
            "form": form,
            "errors": form.errors,
            "covers": covers,
            "revision": revision,
            "municipality": municipality,
            "action": edit_path(municipality.id) if municipality else NEW_PATH,
            "is_admin": _is_admin(user),
            "status": _(STATUS_LABELS[municipality.status]) if municipality else None,
            "was_published": municipality is not None and was_published(municipality),
            "public_url": site_url(request, settings, municipality.subdomain)
            if municipality and municipality.status is MunicipalityStatus.PUBLISHED
            else None,
            "publish_problems": publication_problems(request, municipality)
            if municipality and _is_admin(user) and municipality.status is MunicipalityStatus.DRAFT
            else {},
            "base_domain": settings.base_domain,
            "redirect_days": settings.subdomain_redirect_days,
            "country_options": country_options(request),
            "language_options": language_options(request),
            "plan_options": [(plan.value, _(label)) for plan, label in PLAN_LABELS.items()],
            "name_max": NAME_MAX_LENGTH,
            "region_max": REGION_MAX_LENGTH,
            "subdomain_max": SUBDOMAIN_MAX_LENGTH,
            "description_max": DESCRIPTION_MAX_LENGTH,
            "outline": outline,
            "outline_problem": outline_problem,
            "buffer_metres": settings.outline_buffer_metres,
            "new_path": NEW_PATH,
        },
        status_code=status_code,
        headers=headers,
    )


async def _find(
    db: AsyncSession, municipality_id: uuid.UUID, *, lock: bool = False
) -> Municipality:
    municipality = await db.get(
        Municipality, municipality_id, with_for_update=lock, populate_existing=lock
    )
    if municipality is None:
        raise HTTPException(status_code=404)
    return municipality


# The list


@router.get(MUNICIPALITIES_PATH, response_class=HTMLResponse)
async def municipality_list(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_user)],
) -> HTMLResponse:
    _ = gettext(request)
    locale = page_locale(request)
    # Count photographs in every status, keeping municipalities with no photos.
    statement = (
        select(
            Municipality.id,
            Municipality.name,
            Municipality.subdomain,
            Municipality.status,
            Municipality.plan,
            Municipality.plan_override,
            func.count(Photograph.id).label("photo_count"),
        )
        .outerjoin(Photograph, Photograph.municipality_id == Municipality.id)
        .group_by(Municipality.id)
        .order_by(Municipality.name, Municipality.id)
    )
    found = await db.execute(scope_to_user(statement, user, Municipality.id))
    rows: list[dict[str, Any]] = [
        {
            "id": municipality.id,
            "name": municipality.name,
            "subdomain": municipality.subdomain,
            "status": _(STATUS_LABELS[municipality.status]),
            "status_key": municipality.status.value,
            "photo_count": format_decimal(municipality.photo_count, locale=locale),
            "plan": _(PLAN_LABELS[municipality.plan]),
            "plan_override": municipality.plan_override,
        }
        for municipality in found
    ]
    return templates.TemplateResponse(
        request,
        "admin/municipalities.html",
        {"rows": rows, "is_admin": _is_admin(user), "base_domain": settings.base_domain},
        headers={"Cache-Control": "no-store"},
    )


# Creating


async def lookup_client() -> AsyncIterator[httpx.AsyncClient]:
    """FastAPI dependency: the HTTP client for outline lookups. Tests override it."""
    async with outlines.client() as http:
        yield http


LookupClient = Annotated[httpx.AsyncClient, Depends(lookup_client)]


def _default_form(request: Request) -> MunicipalityForm:
    default = MunicipalityForm(country="US")
    offered = language_options(request)
    if offered:
        default.languages = [offered[0][0]]
        default.default_language = offered[0][0]
    return default


def suggest_subdomain(name: str) -> str:
    """A subdomain for a place named `name`: "St. Louis" gives "st-louis". Empty if
    the name gives none (too short, or no Latin letters or digits)."""
    slug = re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")[:SUBDOMAIN_MAX_LENGTH].strip("-")
    try:
        return check_subdomain(slug)
    except InvalidMunicipalityError:
        return ""


def _area(request: Request, square_metres: float) -> str:
    _ = gettext(request)
    locale = page_locale(request)
    return _("%(km2)s km² (%(mi2)s sq mi)") % {
        "km2": format_decimal(square_metres / 1e6, "#,##0.0", locale=locale),
        "mi2": format_decimal(square_metres / 2_589_988.110336, "#,##0.0", locale=locale),
    }


async def _outline_view(request: Request, storage: Storage, cleaned: CleanOutline) -> OutlineView:
    overview = await current_overview(storage)
    return OutlineView(
        area=_area(request, cleaned.area_m2),
        geojson=cleaned.geojson,
        map_url=overview_url(storage, overview) if overview else None,
    )


def _outline_problem(
    request: Request, settings: Settings, cleaned: CleanOutline, place: str
) -> str | None:
    """Check both the official outline and the first tile area on preview and submit."""
    _ = gettext(request)
    if not cleaned.fits_forms:
        return _(
            "The outline for %(place)s is too detailed to use. Create the municipality "
            "anyway, then draw its tile area by hand on its map settings page."
        ) % {"place": place}
    if cleaned.area_m2 > settings.outline_max_km2 * 1e6:
        return _(
            "The outline found for %(place)s is larger than %(max)s km², so it is "
            "probably not the municipality's. Create it anyway, then draw its tile "
            "area by hand on its map settings page."
        ) % {
            "place": place,
            "max": format_decimal(settings.outline_max_km2, locale=page_locale(request)),
        }
    if cleaned.tile_areas_m2 > settings.tile_areas_max_km2 * 1e6:
        return _(
            "Using this outline would exceed the tile area limit of %(max)s km². "
            "Create the municipality anyway, then draw its tile area by hand on its "
            "map settings page."
        ) % {"max": format_decimal(settings.tile_areas_max_km2, locale=page_locale(request))}
    return None


def _find_page(
    request: Request,
    country: str,
    query: str,
    results: list[tuple[str, str]] | None,
    problem: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """The search step: a name to type, and the places found for it."""
    return templates.TemplateResponse(
        request,
        "admin/municipality_find.html",
        {
            "query": query,
            "country": country,
            "results": results,
            "problem": problem,
            "country_options": country_options(request),
            "new_path": NEW_PATH,
            "search_path": SEARCH_PATH,
            "query_max": MAX_QUERY_LENGTH,
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


@router.get(NEW_PATH, response_class=HTMLResponse)
async def new_municipality(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: StorageDep,
    http: LookupClient,
    user: Annotated[User, Depends(require_admin)],
    q: Annotated[str, Query(max_length=MAX_QUERY_LENGTH)] = "",
    country: Annotated[str, Query(max_length=2)] = "US",
    place: Annotated[str, Query(max_length=40)] = "",
    manual: str = "",
) -> HTMLResponse:
    """The search step; with `place`, the form for the place picked; with `manual`,
    the form with nothing looked up."""
    country = country.strip().upper()
    if country not in COUNTRIES:
        country = "US"
    if place:
        return await _picked_page(request, db, settings, storage, http, user, place)
    if manual:
        return _page(request, settings, user, _default_form(request), None)
    query = q.strip()
    if not query:
        return _find_page(request, country, "", None)
    _ = gettext(request)
    if country == "US":
        places = await search_places(db, query, FIND_LIMIT)
        results = [(f"{NEW_PATH}?place={CENSUS_PREFIX}{p.geoid}", p.label) for p in places]
        return _find_page(request, country, query, results)
    try:
        found = await outlines.nominatim_search(
            http, settings, query, country, current_language(request)
        )
    except outlines.LookupFailed:
        problem = _("OpenStreetMap's search did not answer. Try again in a minute.")
        return _find_page(request, country, query, None, problem, status_code=502)
    results = [
        (f"{NEW_PATH}?place={OSM_PREFIX}{item.osm_id}", f"{item.label} ({item.kind})")
        for item in found
    ]
    return _find_page(request, country, query, results)


async def _picked_page(
    request: Request,
    db: AsyncSession,
    settings: Settings,
    storage: Storage,
    http: httpx.AsyncClient,
    user: User,
    place: str,
) -> HTMLResponse:
    """The form for the place picked, prefilled, with its outline if one is found."""
    _ = gettext(request)
    language = current_language(request)
    form = _default_form(request)
    outline: outlines.Outline | None = None
    failed = False
    if place.startswith(CENSUS_PREFIX) and outlines.is_geoid(geoid := place[len(CENSUS_PREFIX) :]):
        found_place = await db.get(Place, geoid)
        if found_place is None:
            problem = _("That place is not in the list. Search for it again.")
            return _find_page(request, "US", "", None, problem, status_code=404)
        form.name = found_place.name[:NAME_MAX_LENGTH]
        form.state_or_region = found_place.state_name
        form.place_label = found_place.label
        try:
            outline = await outlines.place_outline(http, settings, found_place, language)
        except outlines.LookupFailed:
            failed = True
    elif place.startswith(OSM_PREFIX) and outlines.is_osm_id(osm_id := place[len(OSM_PREFIX) :]):
        try:
            result = await outlines.nominatim_lookup(http, settings, osm_id, language)
        except outlines.LookupFailed:
            problem = _("OpenStreetMap did not answer. Try again in a minute.")
            return _find_page(request, "US", "", None, problem, status_code=502)
        if result is None:
            problem = _("OpenStreetMap no longer knows that place. Search for it again.")
            return _find_page(request, "US", "", None, problem, status_code=404)
        found, outline = result
        form.name = found.name[:NAME_MAX_LENGTH]
        form.state_or_region = found.state_or_region[:REGION_MAX_LENGTH]
        form.country = found.country if found.country in COUNTRIES else ""
        form.place_label = f"{found.label} ({found.kind})" if found.kind else found.label
    else:
        problem = _("Pick the place from the search results.")
        return _find_page(request, "US", "", None, problem, status_code=404)

    form.place = place
    form.subdomain = suggest_subdomain(form.name)
    outline_problem: str | None = None
    if outline is not None:
        cleaned = await clean_outline(db, outline.geometry, settings.outline_buffer_metres)
        if cleaned is not None:
            outline_problem = _outline_problem(request, settings, cleaned, form.place_label)
            if outline_problem is None:
                form.outline = cleaned.geojson
                form.outline_source = outline.source.value
                view = await _outline_view(request, storage, cleaned)
                return _page(request, settings, user, form, None, outline=view)
    if outline_problem is None:
        if failed:
            outline_problem = _(
                "The outline could not be fetched: the lookup service did not answer. "
                "Pick the place again in a minute, or create the municipality now and "
                "draw its tile area by hand on its map settings page."
            )
        else:
            outline_problem = _(
                "No official outline was found for %(place)s. Create the municipality "
                "anyway, then draw its tile area by hand on its map settings page."
            ) % {"place": form.place_label}
    return _page(request, settings, user, form, None, outline_problem=outline_problem)


@router.post(
    NEW_PATH,
    response_class=HTMLResponse,
    max_body_size=MAX_OUTLINE_FORM_BYTES,
    form_limits={"max_part_size": MAX_OUTLINE_FORM_BYTES},
)
async def create_municipality(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: StorageDep,
    user: Annotated[User, Depends(require_admin)],
    name: Annotated[str, Form()] = "",
    state_or_region: Annotated[str, Form()] = "",
    country: Annotated[str, Form()] = "",
    subdomain: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    languages: Annotated[list[str] | None, Form()] = None,
    default_language: Annotated[str, Form()] = "",
    plan: Annotated[str, Form()] = MunicipalityPlan.FREE.value,
    plan_override: Annotated[str, Form()] = "",
    place: Annotated[str, Form()] = "",
    place_label: Annotated[str, Form()] = "",
    outline: Annotated[str, Form()] = "",
    outline_source: Annotated[str, Form()] = "",
) -> Response:
    form = MunicipalityForm(
        name=name,
        state_or_region=state_or_region,
        country=country,
        subdomain=subdomain,
        description=description,
        languages=languages or [],
        default_language=default_language,
        plan=plan,
        plan_override=bool(plan_override),
        place=place.strip(),
        place_label=place_label.strip(),
        outline=outline,
        outline_source=outline_source,
    )
    await check_form(request, db, settings, form, None, admin=True)
    _ = gettext(request)
    cleaned: CleanOutline | None = None
    source: BoundarySource | None = None
    if form.outline:
        cleaned = await clean_outline(db, form.outline, settings.outline_buffer_metres)
        if form.outline_source in {member.value for member in BoundarySource}:
            source = BoundarySource(form.outline_source)
        problem: str | None
        if cleaned is None or source is None:
            problem = _("The outline could not be used. Search for the place again.")
        else:
            problem = _outline_problem(request, settings, cleaned, form.place_label)
        if problem is not None:
            form.add("place", problem)
            form.outline = form.outline_source = ""
            cleaned = None
    municipality = None
    if not form.errors:
        municipality = await _insert_municipality(db, form, cleaned, source)
        if municipality is None:
            form.add("subdomain", _(SUBDOMAIN_TAKEN))
    if municipality is None:
        view = await _outline_view(request, storage, cleaned) if cleaned else None
        return _page(request, settings, user, form, None, status_code=400, outline=view)

    await release_subdomain(db, form.subdomain)
    await storage.namespace(municipality.storage_key).ensure()
    await record_activity(db, ActivityAction.CREATED, municipality, actor=user)
    if municipality.tile_areas is not None:
        key = str(municipality.id)
        enqueue(generate_municipality_tiles, key, dedupe_key=key, session=db)
        enqueue(refresh_municipality_addresses, key, dedupe_key=key, session=db)
        flash(
            request,
            _("%(name)s is created, as a draft. Its map tiles are made from its outline.")
            % {"name": municipality.name},
        )
    else:
        flash(request, _("%(name)s is created, as a draft.") % {"name": municipality.name})
    await db.commit()
    forget_municipality_hosts(request)
    return RedirectResponse(edit_path(municipality.id), status_code=303)


async def _insert_municipality(
    db: AsyncSession,
    form: MunicipalityForm,
    cleaned: CleanOutline | None,
    source: BoundarySource | None,
) -> Municipality | None:
    """Return None if another request claimed the subdomain after validation."""
    geoid = form.place.removeprefix(CENSUS_PREFIX)
    map_fields: dict[str, Any] = {}
    if cleaned is not None and source is not None:
        center, zoom = fit_view(cleaned.bounds)
        map_fields = {
            "boundary": cleaned.outline,
            "boundary_source": source,
            "tile_areas": cleaned.tile_areas,
            "default_center": center,
            "default_zoom": zoom,
            "tiles_status": TilesStatus.PENDING,
        }
    key = await free_storage_key(db, form.subdomain)
    while True:
        municipality = Municipality(
            name=form.name,
            state_or_region=form.state_or_region,
            country=form.country,
            subdomain=form.subdomain,
            description=form.description,
            languages=form.languages,
            default_language=form.default_language,
            plan=MunicipalityPlan(form.plan),
            plan_override=form.plan_override,
            storage_key=key,
            census_geoid=(
                geoid if form.place.startswith(CENSUS_PREFIX) and outlines.is_geoid(geoid) else None
            ),
            **map_fields,
        )
        try:
            # Roll back just the insert, keeping the signed-in user loaded for the form.
            async with db.begin_nested():
                db.add(municipality)
                await db.flush()
            return municipality
        except IntegrityError as exc:
            driver = exc.orig.__cause__ if exc.orig is not None else None
            if not isinstance(driver, UniqueViolationError):
                raise
            if driver.constraint_name == "uq_municipality_subdomain":
                return None
            if driver.constraint_name != "uq_municipality_storage_key":
                raise
            # PostgreSQL can report the key first when both values collided.
            taken = select(Municipality.id).where(Municipality.subdomain == form.subdomain)
            if await db.scalar(taken) is not None:
                return None
            key = await free_storage_key(db, form.subdomain)
            if key == municipality.storage_key:
                raise  # Never retry an insert with the same conflicting key.


# Editing


async def _edit_page(
    request: Request,
    db: AsyncSession,
    settings: Settings,
    user: User,
    form: MunicipalityForm,
    municipality: Municipality,
    *,
    conflict: bool = False,
) -> HTMLResponse:
    _ = gettext(request)
    photos = await db.execute(
        select(Photograph.id, Photograph.title)
        .where(Photograph.municipality_id == municipality.id, Photograph.is_public)
        .order_by(Photograph.title, Photograph.id)
    )
    covers = [("", _("No cover photo"))]
    for photo_id, title in photos:
        # Titles are optional and need not be unique.
        covers.append((str(photo_id), f"{title or _('Untitled photo')} · {str(photo_id)[:8]}"))
    return _page(
        request,
        settings,
        user,
        form,
        municipality,
        status_code=409 if conflict else 400 if form.errors else 200,
        covers=covers,
        revision=None if conflict else _profile_revision(municipality, admin=_is_admin(user)),
    )


@router.get(MUNICIPALITIES_PATH + "/{municipality_id}", response_class=HTMLResponse)
async def edit_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_municipality_access)],
) -> HTMLResponse:
    municipality = await _find(db, municipality_id)
    return await _edit_page(
        request, db, settings, user, MunicipalityForm.of(municipality), municipality
    )


@router.post(MUNICIPALITIES_PATH + "/{municipality_id}", response_class=HTMLResponse)
async def save_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_municipality_access)],
    name: Annotated[str, Form()] = "",
    state_or_region: Annotated[str, Form()] = "",
    country: Annotated[str, Form()] = "",
    subdomain: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    languages: Annotated[list[str] | None, Form()] = None,
    default_language: Annotated[str, Form()] = "",
    plan: Annotated[str, Form()] = "",
    plan_override: Annotated[str, Form()] = "",
    confirm_rename: Annotated[str, Form()] = "",
    cover_photo_id: Annotated[str, Form()] = "",
    profile_revision: Annotated[str, Form()] = "",
) -> Response:
    # Take the photo lock before the municipality lock, just like unpublishing.
    # A photo taken down since the form was opened cannot become the cover.
    cover = None
    if cover_photo_id:
        try:
            candidate = uuid.UUID(cover_photo_id)
        except ValueError:
            pass
        else:
            cover = await db.scalar(
                select(Photograph.id)
                .where(
                    Photograph.id == candidate,
                    Photograph.municipality_id == municipality_id,
                    Photograph.is_public,
                )
                .with_for_update()
            )
    municipality = await _find(db, municipality_id, lock=True)
    admin = _is_admin(user)
    form = MunicipalityForm(
        name=name,
        state_or_region=state_or_region,
        country=country,
        subdomain=subdomain if admin else municipality.subdomain,
        description=description,
        languages=languages or [],
        default_language=default_language,
        plan=plan if admin else municipality.plan.value,
        plan_override=bool(plan_override) if admin else municipality.plan_override,
        confirm_rename=bool(confirm_rename),
        cover_photo_id=cover_photo_id,
    )
    if profile_revision != _profile_revision(municipality, admin=admin):
        # Keep the submitted values for copying, without authorizing a retry.
        return await _edit_page(request, db, settings, user, form, municipality, conflict=True)
    if cover_photo_id and cover is None:
        _ = gettext(request)
        form.add("cover_photo_id", _("Choose a published photo of this municipality."))
    await check_form(request, db, settings, form, municipality, admin=admin)
    if form.errors:
        return await _edit_page(request, db, settings, user, form, municipality)

    before = snapshot(municipality)
    old_subdomain = municipality.subdomain
    municipality.name = form.name
    municipality.state_or_region = form.state_or_region
    municipality.country = form.country
    municipality.description = form.description
    municipality.cover_photo_id = cover
    municipality.languages = form.languages
    municipality.default_language = form.default_language
    if admin:
        municipality.plan = MunicipalityPlan(form.plan)
        municipality.plan_override = form.plan_override
        if form.subdomain != old_subdomain:
            await release_subdomain(db, form.subdomain)
            municipality.subdomain = form.subdomain
            if was_published(municipality):
                until = utc_now() + timedelta(days=settings.subdomain_redirect_days)
                await keep_old_subdomain(db, municipality, old_subdomain, until)

    entry = await record_activity(
        db, ActivityAction.UPDATED, municipality, actor=user, before=before
    )
    _ = gettext(request)
    if entry is None:
        flash(request, _("Nothing was changed."), kind="info")
    else:
        flash(request, _("Your changes to %(name)s are saved.") % {"name": municipality.name})
    await db.commit()
    forget_municipality_hosts(request)
    return RedirectResponse(edit_path(municipality.id), status_code=303)


# Publication and archiving


async def _change_status(
    request: Request,
    db: AsyncSession,
    user: User,
    municipality: Municipality,
    status: MunicipalityStatus,
    action: ActivityAction,
    message: str,
) -> RedirectResponse:
    """Change a locked municipality, keeping the last publication and archive dates."""
    before = snapshot(municipality)
    municipality.status = status
    if status is MunicipalityStatus.PUBLISHED:
        municipality.published_at = utc_now()
    elif status is MunicipalityStatus.ARCHIVED:
        municipality.archived_at = utc_now()
    await record_activity(db, action, municipality, actor=user, before=before)
    flash(request, message % {"name": municipality.name})
    await db.commit()
    forget_municipality_hosts(request)
    return RedirectResponse(edit_path(municipality.id), status_code=303)


@router.post(MUNICIPALITIES_PATH + "/{municipality_id}/publish")
async def publish_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_admin)],
) -> Response:
    municipality = await _find(db, municipality_id, lock=True)
    if municipality.status is not MunicipalityStatus.DRAFT:
        return RedirectResponse(edit_path(municipality.id), status_code=303)
    if problems := publication_problems(request, municipality):
        form = MunicipalityForm.of(municipality)
        for field_name, message in problems.items():
            form.add(field_name, message)
        return await _edit_page(request, db, settings, user, form, municipality)
    _ = gettext(request)
    return await _change_status(
        request,
        db,
        user,
        municipality,
        MunicipalityStatus.PUBLISHED,
        ActivityAction.PUBLISHED,
        _("%(name)s is published."),
    )


@router.get(MUNICIPALITIES_PATH + "/{municipality_id}/unpublish", response_class=HTMLResponse)
async def confirm_unpublish(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
) -> Response:
    municipality = await _find(db, municipality_id)
    if municipality.status is not MunicipalityStatus.PUBLISHED:
        return RedirectResponse(edit_path(municipality.id), status_code=303)
    _ = gettext(request)
    return confirmation_page(
        request,
        title=_("Unpublish %(name)s?") % {"name": municipality.name},
        message=_(
            "Visitors will see “Page not found” until you publish again. "
            "You can still edit and preview the draft."
        ),
        action=f"{edit_path(municipality.id)}/unpublish",
        confirm_label=_("Unpublish the municipality"),
        cancel_url=edit_path(municipality.id),
    )


@router.post(MUNICIPALITIES_PATH + "/{municipality_id}/unpublish")
async def unpublish_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
) -> Response:
    municipality = await _find(db, municipality_id, lock=True)
    if municipality.status is not MunicipalityStatus.PUBLISHED:
        return RedirectResponse(edit_path(municipality.id), status_code=303)
    _ = gettext(request)
    return await _change_status(
        request,
        db,
        user,
        municipality,
        MunicipalityStatus.DRAFT,
        ActivityAction.UNPUBLISHED,
        _("%(name)s is now a draft."),
    )


@router.get(MUNICIPALITIES_PATH + "/{municipality_id}/archive", response_class=HTMLResponse)
async def confirm_archive(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
) -> Response:
    municipality = await _find(db, municipality_id)
    if municipality.status is MunicipalityStatus.ARCHIVED:
        return RedirectResponse(edit_path(municipality.id), status_code=303)
    _ = gettext(request)
    return confirmation_page(
        request,
        title=_("Archive %(name)s?") % {"name": municipality.name},
        message=_("The municipality is taken off the public site. Nothing is deleted."),
        details=[
            _("Its site says that it is no longer available."),
            _("Its photos, settings and history are kept."),
            _("You can unarchive it later; it comes back as a draft."),
        ],
        action=f"{edit_path(municipality.id)}/archive",
        confirm_label=_("Archive the municipality"),
        cancel_url=edit_path(municipality.id),
    )


@router.post(MUNICIPALITIES_PATH + "/{municipality_id}/archive")
async def archive_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
) -> Response:
    municipality = await _find(db, municipality_id, lock=True)
    if municipality.status is MunicipalityStatus.ARCHIVED:
        return RedirectResponse(edit_path(municipality.id), status_code=303)
    _ = gettext(request)
    return await _change_status(
        request,
        db,
        user,
        municipality,
        MunicipalityStatus.ARCHIVED,
        ActivityAction.ARCHIVED,
        _("%(name)s is archived."),
    )


@router.post(MUNICIPALITIES_PATH + "/{municipality_id}/unarchive")
async def unarchive_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
) -> Response:
    """Make an archived municipality a draft again. Its `archived_at` stays, as when
    it was last archived."""
    municipality = await _find(db, municipality_id, lock=True)
    if municipality.status is not MunicipalityStatus.ARCHIVED:
        return RedirectResponse(edit_path(municipality.id), status_code=303)
    _ = gettext(request)
    return await _change_status(
        request,
        db,
        user,
        municipality,
        MunicipalityStatus.DRAFT,
        ActivityAction.UPDATED,
        _("%(name)s is unarchived. It is a draft until it is published again."),
    )


# Preview


@router.get(MUNICIPALITIES_PATH + "/{municipality_id}/preview")
async def preview_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_municipality_access)],
) -> Response:
    """Go to the municipality's site: a draft with a fresh preview token, a
    published one as the public sees it. An archived one has no site to show."""
    municipality = await _find(db, municipality_id)
    if municipality.status is MunicipalityStatus.ARCHIVED:
        return RedirectResponse(edit_path(municipality.id), status_code=303)
    url = site_url(request, settings, municipality.subdomain)
    if municipality.status is MunicipalityStatus.DRAFT:
        url += f"?{PREVIEW_PARAM}={preview_token(municipality.id, settings)}"
    return RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})


def site_url(request: Request, settings: Settings, subdomain: str) -> str:
    """The home page of the municipality site at `subdomain`, with this request's
    scheme and port (in development, `http://pontiac.localhost:8000/`)."""
    netloc = f"{subdomain}.{settings.base_domain}"
    if request.url.port is not None:
        netloc += f":{request.url.port}"
    return f"{request.url.scheme}://{netloc}/"
