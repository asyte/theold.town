"""The municipality pages: the list (`GET /municipalities`), a new municipality
(`/municipalities/new`), editing one (`/municipalities/{municipality_id}`), and
archiving and unarchiving it.

- **Who.** The list shows the municipalities the user may open (`scope_to_user`).
  Creating, archiving and unarchiving are the admin's (`require_admin`). The edit
  page is open to the municipality's representative too
  (`require_municipality_access`), but only the admin changes the subdomain and the
  plan: a representative's form has no such fields, and any posted are ignored.
  Refusals are 404.
- **Checks.** The form shows its own translated messages next to each field, with
  status 400; the model's checks (`app/models/municipality.py`) back them up. The
  subdomain may not be reserved, the admin host's or another municipality's.
  Languages are the complete interface languages (`languages.toml`), and the default
  is one of those chosen.
- **Creating** saves the municipality with a storage key (`free_storage_key`), makes
  its storage folders (`ensure_namespace`, quick on both backends: a few folders on
  disk, nothing on S3) and records `CREATED`, all before the one commit.
- **Renaming the subdomain** of a municipality that was ever published breaks its
  old links, so the form warns and asks for a tick to confirm; the old subdomain
  then redirects (301) to the new one for `SUBDOMAIN_REDIRECT_DAYS`
  (`SubdomainRedirect`, followed by `app/hosts.py`).
- **Archiving** hides a municipality from the public (its site answers 410, "no
  longer available") and keeps everything. It asks for confirmation first.
  Unarchiving makes it a draft again; publishing is M1.028.
- **Preview** (`/municipalities/{municipality_id}/preview`) sends the user to the
  municipality's site with a preview token (`app/hosts.py`), so a draft can be seen
  before it is published. Open to whoever may edit the municipality.

After each commit the public sites' cache of municipalities is cleared
(`forget_municipality_hosts`), so a change shows on the municipality's site at once.

Every change is recorded in the activity log before its commit (`app/activity.py`).
"""

import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Annotated, Any

from babel import Locale, UnknownLocaleError
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin.nav import NavItem, navigation
from app.admin.shell import confirmation_page, flash
from app.auth.authorization import (
    require_admin,
    require_municipality_access,
    require_user,
    scope_to_user,
)
from app.config import Settings, get_settings
from app.db import get_session, utc_now
from app.hosts import (
    PREVIEW_PARAM,
    SiteKind,
    forget_municipality_hosts,
    preview_token,
    site_route,
)
from app.i18n import N_, current_language, gettext
from app.i18n.catalogs import Catalogs
from app.models.activity import ActivityAction
from app.models.municipality import (
    COUNTRIES,
    NAME_MAX_LENGTH,
    REGION_MAX_LENGTH,
    RESERVED_SUBDOMAINS,
    SUBDOMAIN_MAX_LENGTH,
    SUBDOMAIN_MIN_LENGTH,
    InvalidMunicipalityError,
    Municipality,
    MunicipalityPlan,
    MunicipalityStatus,
    check_subdomain,
    free_storage_key,
    keep_old_subdomain,
    release_subdomain,
)
from app.models.user import User, UserRole
from app.storage import StorageDep
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

MUNICIPALITIES_PATH = "/municipalities"
NEW_PATH = MUNICIPALITIES_PATH + "/new"

navigation.register(NavItem("municipalities", N_("Municipalities"), MUNICIPALITIES_PATH))

DESCRIPTION_MAX_LENGTH = 5000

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
    languages: list[str] = field(default_factory=list)
    default_language: str = ""
    plan: str = MunicipalityPlan.FREE.value
    plan_override: bool = False
    confirm_rename: bool = False
    errors: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def of(cls, municipality: Municipality) -> "MunicipalityForm":
        return cls(
            name=municipality.name,
            state_or_region=municipality.state_or_region,
            country=municipality.country,
            subdomain=municipality.subdomain,
            description=municipality.description,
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


def _locale(request: Request) -> Locale:
    try:
        return Locale.parse(current_language(request), sep="-")
    except (ValueError, UnknownLocaleError):
        return Locale("en")


def country_options(request: Request) -> list[tuple[str, str]]:
    """Every country as (code, name in the page's language), by name."""
    names = _locale(request).territories
    found = [(code, str(names.get(code, code))) for code in COUNTRIES]
    return sorted(found, key=lambda option: option[1].casefold())


def language_options(request: Request) -> list[tuple[str, str]]:
    """The languages a municipality may offer: the complete ones, by their own names."""
    return [(language.code, language.name) for language in _catalogs(request).complete]


def _is_admin(user: User) -> bool:
    return user.role is UserRole.ADMIN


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
        form.add("subdomain", _("Another municipality already uses this subdomain."))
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


def _page(
    request: Request,
    settings: Settings,
    user: User,
    form: MunicipalityForm,
    municipality: Municipality | None,
    status_code: int = 200,
) -> HTMLResponse:
    _ = gettext(request)
    return templates.TemplateResponse(
        request,
        "admin/municipality_form.html",
        {
            "form": form,
            "errors": form.errors,
            "municipality": municipality,
            "action": edit_path(municipality.id) if municipality else NEW_PATH,
            "is_admin": _is_admin(user),
            "status": _(STATUS_LABELS[municipality.status]) if municipality else None,
            "was_published": municipality is not None and was_published(municipality),
            "base_domain": settings.base_domain,
            "redirect_days": settings.subdomain_redirect_days,
            "country_options": country_options(request),
            "language_options": language_options(request),
            "plan_options": [(plan.value, _(label)) for plan, label in PLAN_LABELS.items()],
            "name_max": NAME_MAX_LENGTH,
            "region_max": REGION_MAX_LENGTH,
            "subdomain_max": SUBDOMAIN_MAX_LENGTH,
            "description_max": DESCRIPTION_MAX_LENGTH,
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


async def _find(db: AsyncSession, municipality_id: uuid.UUID) -> Municipality:
    municipality = await db.get(Municipality, municipality_id)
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
    found = await db.scalars(
        scope_to_user(select(Municipality), user, Municipality.id).order_by(
            Municipality.name, Municipality.id
        )
    )
    rows: list[dict[str, Any]] = [
        {
            "id": municipality.id,
            "name": municipality.name,
            "subdomain": municipality.subdomain,
            "status": _(STATUS_LABELS[municipality.status]),
            "status_key": municipality.status.value,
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


@router.get(NEW_PATH, response_class=HTMLResponse)
async def new_municipality(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_admin)],
) -> HTMLResponse:
    default = MunicipalityForm(country="US")
    offered = language_options(request)
    if offered:
        default.languages = [offered[0][0]]
        default.default_language = offered[0][0]
    return _page(request, settings, user, default, None)


@router.post(NEW_PATH, response_class=HTMLResponse)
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
    )
    await check_form(request, db, settings, form, None, admin=True)
    if form.errors:
        return _page(request, settings, user, form, None, status_code=400)

    await release_subdomain(db, form.subdomain)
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
        storage_key=await free_storage_key(db, form.subdomain),
    )
    db.add(municipality)
    await db.flush()
    await storage.namespace(municipality.storage_key).ensure()
    await record_activity(db, ActivityAction.CREATED, municipality, actor=user)
    _ = gettext(request)
    flash(request, _("%(name)s is created, as a draft.") % {"name": municipality.name})
    await db.commit()
    forget_municipality_hosts(request)
    return RedirectResponse(edit_path(municipality.id), status_code=303)


# Editing


@router.get(MUNICIPALITIES_PATH + "/{municipality_id}", response_class=HTMLResponse)
async def edit_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(require_municipality_access)],
) -> HTMLResponse:
    municipality = await _find(db, municipality_id)
    return _page(request, settings, user, MunicipalityForm.of(municipality), municipality)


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
) -> Response:
    municipality = await _find(db, municipality_id)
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
    )
    await check_form(request, db, settings, form, municipality, admin=admin)
    if form.errors:
        return _page(request, settings, user, form, municipality, status_code=400)

    before = snapshot(municipality)
    old_subdomain = municipality.subdomain
    municipality.name = form.name
    municipality.state_or_region = form.state_or_region
    municipality.country = form.country
    municipality.description = form.description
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


# Archiving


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
    municipality = await _find(db, municipality_id)
    if municipality.status is not MunicipalityStatus.ARCHIVED:
        before = snapshot(municipality)
        municipality.status = MunicipalityStatus.ARCHIVED
        municipality.archived_at = utc_now()
        await record_activity(db, ActivityAction.ARCHIVED, municipality, actor=user, before=before)
        _ = gettext(request)
        flash(request, _("%(name)s is archived.") % {"name": municipality.name})
        await db.commit()
    forget_municipality_hosts(request)
    return RedirectResponse(edit_path(municipality.id), status_code=303)


@router.post(MUNICIPALITIES_PATH + "/{municipality_id}/unarchive")
async def unarchive_municipality(
    request: Request,
    municipality_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
) -> Response:
    """Make an archived municipality a draft again. Its `archived_at` stays, as when
    it was last archived."""
    municipality = await _find(db, municipality_id)
    if municipality.status is MunicipalityStatus.ARCHIVED:
        before = snapshot(municipality)
        municipality.status = MunicipalityStatus.DRAFT
        await record_activity(db, ActivityAction.UPDATED, municipality, actor=user, before=before)
        _ = gettext(request)
        flash(
            request,
            _("%(name)s is unarchived. It is a draft until it is published again.")
            % {"name": municipality.name},
        )
        await db.commit()
    forget_municipality_hosts(request)
    return RedirectResponse(edit_path(municipality.id), status_code=303)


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
